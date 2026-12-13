"""同傳必須在說話途中有可讀譯文，不能靠重新打字或竄改已確認的原文達成。"""
import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/m1"))
from live import Session
from segments import Utterance
from simultaneous import StableSpeech, extends, readable_pair


def meta(text, at, number=1, language="en"):
    return dict(id=number, start_s=0, end_s=at, source=text, language=language, recognizer="qwen")


def session():
    s = Session(SimpleNamespace(json=True, verify=False, simultaneous=True), io.StringIO())
    s.translator = Mock()
    return s


def events(s):
    return [json.loads(line) for line in s.output.getvalue().splitlines()]


def drive(s, actions):
    # 排程事件時模擬語音持續到達。只用本機的測試文字。
    def take():
        if not actions:
            return None
        actions.pop(0)()
        return s.transq.finals.popleft() if s.transq.finals else s.transq.draft
    s.transq.get = take
    s.translations()


class Simultaneous(unittest.TestCase):
    def test_first_visible_pair_precedes_sentence_end_and_final_is_independent(self):
        s = session()
        s.translator.translate.side_effect = [
            ("我們有充裕的時間。", "我们有充裕的时间。"),
            ("我們有充裕的時間，可以稍後再決定。", "我们有充裕的时间，可以稍后再决定。")]
        s.preview_sentence(meta("We have enough time.", 1.1), False)
        self.assertIsNone(s.transq.draft)

        def finalize():
            self.assertEqual([e["phase"] for e in events(s)], ["progress"])
            s.publish_sentences([meta("We have enough time, so we can decide later.", 5.8)])
        drive(s, [lambda: s.preview_sentence(meta("We have enough time, so we", 1.8), False), finalize])
        p, original, f = events(s)
        self.assertEqual(p["traditional"], "我們有充裕的時間")
        self.assertEqual(p["id"], f["id"])
        self.assertLess(p["end_s"], f["end_s"])
        self.assertEqual(original["source"], f["source"])
        self.assertEqual(f["phase"], "final")
        s.translator.translate.assert_called_with(f["source"], on_partial=None)

    def test_no_mid_word_guess_in_continuous_scripts(self):
        b = StableSpeech()
        b.observe(meta("ประชุมตอนเจ็ดโมงไม่ใช", 2.5, language="th"), False)
        self.assertIsNone(b.observe(meta("ประชุมตอนเจ็ดโมงไม่ใช่เก้าโมง", 3.2, language="th"), True))
        self.assertFalse(extends("ไม่ใช่", "ไมใช่"))
        b = StableSpeech()
        b.observe(meta("วันนี้อากาศดี", 1.6, language="th"), False)
        self.assertEqual(b.observe(meta("วันนี้อากาศดี เราเลยไปเดินเล่น", 2.5, language="th"), False),
                         "วันนี้อากาศดี")

    def test_new_number_needs_more_than_one_observation(self):
        for number in ("9", "nine", "9.35"):
            b = StableSpeech()
            b.observe(meta("The total is", 1.1), False)
            self.assertIsNone(b.observe(meta("The total is " + number, 1.4), True))
        self.assertFalse(extends("Meet at 7", "Meet at 70"))
        self.assertFalse(extends("Meet at 3.5", "Meet at 3.50"))
        self.assertFalse(extends("We can join", "We cannot join"))
        self.assertTrue(extends("We CAN join.", "We can join, after lunch."))

    def test_same_audio_cannot_confirm_itself_or_cross_languages(self):
        b = StableSpeech()
        self.assertIsNone(b.observe(meta("We have enough time.", 1), False))
        self.assertIsNone(b.observe(meta("We have enough time.", 1), True))
        self.assertIsNone(b.observe(meta("We have enough time.", 2, 2), False))
        self.assertIsNone(b.observe(meta("我哋有充足時間。", 3, 2, "yue"), True))

    def test_dangling_link_and_single_foreign_name_do_not_go_on_screen(self):
        b = StableSpeech()
        b.observe(meta("What I meant was.", 1), False)
        self.assertIsNone(b.observe(meta("What I meant was that", 1.7), False))
        b.observe(meta("你幾時去", 1.1, 2, "yue"), False)
        self.assertIsNone(b.observe(meta("你幾時去Exhibition呀？", 1.6, 2, "yue"), True))

    def test_wait_for_context_after_an_embedded_foreign_term(self):
        b = StableSpeech()
        b.observe(meta("你話嗰個英文charge幾", 1.3, 1, "yue"), False)
        self.assertIsNone(b.observe(meta("你話嗰個英文charge幾", 1.7, 1, "yue"), True))
        b.observe(meta("你話嗰個英文charge幾時收", 2.2, 1, "yue"), False)
        self.assertIsNotNone(b.observe(meta("你話嗰個英文charge幾時收，我聽唔清楚", 3, 1, "yue"), False))

    def test_no_tail_ending_in_preposition_or_adverb(self):
        for end in ("這件事取決於", "我們明天再", "會議的時候"):
            self.assertFalse(readable_pair("An incomplete clause", end, end))

    def test_early_complete_clause_without_spilling_unfinished_tail(self):
        b = StableSpeech()
        first = "The window is open."
        b.observe(meta(first, 1.3), False)
        self.assertEqual(b.observe(meta(first+" But the reason is.", 2.2), False), first[:-1])

    def test_previous_words_only_extend_until_confirmation(self):
        old = ("We should leave", "我們該走", "我们该走")
        self.assertTrue(readable_pair("We should leave early", "我們該走早一點", "我们该走早一点", old))
        self.assertFalse(readable_pair("We should leave early", "早點走", "早点走", old))
        self.assertFalse(readable_pair("We should", "我們該", "我们该", old))
        self.assertFalse(readable_pair("We should leave", "我們該走", "", old))

    def test_stale_inflight_translation_cannot_overwrite_verified_correction(self):
        s = session()
        s.preview_sentence(meta("We have enough time.", 1.1), False)
        s.preview_sentence(meta("We have enough time, so", 1.8), False)
        final = meta("We do not have enough time.", 3)
        def answer(text, on_partial):
            if on_partial:
                s.publish_sentences([final])
                on_partial("舊", "旧")
                self.fail("superseded request must be cancelled")
            return "時間不夠。", "时间不够。"
        s.translator.translate.side_effect = answer
        initial = s.transq.draft
        s.transq.get = Mock(side_effect=[initial, (final, False), None])
        s.translations()
        self.assertEqual([e["phase"] for e in events(s)], ["original","final"])
        self.assertEqual(events(s)[-1]["traditional"], "時間不夠。")

    def test_dropped_input_does_not_reuse_preview_id(self):
        s = session()
        s.preview_sentence(meta("We have enough time.", 1), False)
        s.preview_sentence(meta("We have enough time, so", 2), False)
        s.retract_draft(Utterance(1, 0, 2, b"", False), "dropped")
        s.publish_sentences([meta("Next statement.", 4, number=2)])
        self.assertEqual([(e["phase"],e["id"]) for e in events(s)], [("retracted",1),("original",2)])

    def test_asr_stays_active_before_quiet_and_review_still_runs(self):
        s = session()
        s.args.verify = True
        s.engines = Mock()
        s.engines.select.return_value = "qwen"
        s.engines.secondary.return_value = (None, "")
        s.engines.decode.side_effect = [("We have enough time.", "en"), ("We have enough time, so", "en"),
                                        ("We have enough time, so we can decide later.", "en")]
        s.verify_source = Mock(return_value=("We have enough time, so we can decide later.", {}))
        s.audioq.get = Mock(side_effect=[Utterance(1, 0, k, bytes(k*2), k < 3) for k in (1, 2, 3)]+[None])
        s.queue_translation = Mock()
        s.recognize()
        self.assertEqual([call.args[1] for call in s.queue_translation.call_args_list], [True,False])
        s.verify_source.assert_called_once()
