"""用可控制的本機模型回應檢查語種與重用範圍。"""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from recognition import Recognizers
from segments import Utterance


class Routing(unittest.TestCase):
    def setup_models(self, language="auto", mode="auto"):
        models = {key: Mock(last_language=None) for key in ("qwen", "whisper")}
        with patch("recognition.ASR", side_effect=lambda backend: models[backend]):
            self.engines = Recognizers(mode, language, True, self.fail)
        self.whisper = models["whisper"]
        self.qwen = models["qwen"]
        self.draft = Utterance(1, 0, .7, b"ab" * 11200, True)

    def select(self, item):
        return self.engines.select(item, item.wav())

    def test_only_reuse_whispers_own_confident_prediction_on_identical_audio(self):
        self.setup_models()
        first = self.draft
        self.whisper.detect_language.return_value = "zh", .96
        self.assertEqual(self.select(first), "qwen")
        self.engines.decode("qwen", first.wav())
        self.qwen.transcribe.assert_called_once_with(first.wav(), "auto")
        self.engines.decode("whisper", first.wav())
        self.whisper.transcribe.assert_called_once_with(first.wav(), "zh")
        for pcm in (b"cd" * 11200, bytes(640) + first.pcm):
            wav = replace(first, pcm=pcm).wav()
            self.engines.decode("whisper", wav)
            self.whisper.transcribe.assert_called_with(wav, "auto")

    def test_short_tail_reroutes_and_final_does_not_redetect_same_wav(self):
        self.setup_models()
        self.whisper.detect_language.side_effect = [("en", .65), ("uk", .97), ("fr", .9)]
        first = self.draft
        self.assertEqual(self.select(first), "qwen")
        longer = replace(first, pcm=first.pcm + bytes(3200), end_s=.8)
        self.assertEqual(self.select(longer), "qwen")
        self.assertEqual(self.select(replace(longer, near_end=True)), "whisper")
        final = replace(longer, draft=False)
        self.assertEqual(self.select(final), "whisper")
        self.assertEqual(self.whisper.detect_language.call_count, 2)
        self.assertEqual(self.select(replace(final, id=2)), "qwen")

    def test_low_confidence_does_not_lock_whisper(self):
        self.setup_models()
        self.whisper.detect_language.return_value = "th", .54
        self.select(self.draft)
        wav = self.draft.wav()
        self.engines.decode("whisper", wav)
        self.whisper.transcribe.assert_called_once_with(wav, "auto")

    def test_cantonese_confirmation_uses_only_audio_without_changing_the_selected_language(self):
        self.setup_models()
        wav = self.draft.wav()
        self.whisper.transcribe.return_value = "粵語"
        self.assertEqual(self.engines.confirm_cantonese(wav), "粵語")
        self.whisper.transcribe.assert_called_once_with(wav, "yue")
        self.engines.decode("whisper", wav)
        self.whisper.transcribe.assert_called_with(wav, "auto")
        self.setup_models(language="zh")
        with self.assertRaises(ValueError):
            self.engines.confirm_cantonese(wav)
        self.whisper.transcribe.assert_not_called()

    def test_manual_language_and_fixed_model_bypass_detection(self):
        for language, mode, primary in (("yue", "auto", "qwen"), ("he", "auto", "whisper"),
                                        ("auto", "whisper", "whisper"), ("auto", "qwen", "qwen")):
            self.setup_models(language, mode)
            self.assertEqual(self.select(self.draft), primary)
            self.whisper.detect_language.assert_not_called()
            wav = self.draft.wav()
            self.engines.decode(primary, wav)
            self.engines.models[primary].transcribe.assert_called_once_with(wav, language)


if __name__ == "__main__":
    unittest.main()
