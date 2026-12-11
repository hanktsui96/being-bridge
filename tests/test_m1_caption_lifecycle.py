"""縮成幾個可控片段的工作階段，不需啟動音訊裝置或模型。"""
import io
import json
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from live import Session
from segments import Utterance


def segment(number, draft=False, end=1.0):
    return Utterance(number, 0, end, b"\0\0", draft)


def make_session():
    session = Session(SimpleNamespace(json=True, verify=False), io.StringIO())
    session.engines = Mock()
    session.engines.select.return_value = "qwen"
    return session


def caption_events(session, number):
    rows = map(json.loads, session.output.getvalue().splitlines())
    return [row for row in rows if row["event"] == "caption" and row["id"] == number]


class DelayedTranslator:
    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()

    def translate(self, source, on_partial):
        self.entered.set()
        if not self.release.wait(4):
            raise RuntimeError("測試翻譯沒有解除等待")
        on_partial("暫譯", "暂译")
        return "完成", "完成"


class CaptionLifecycle(unittest.TestCase):
    def test_mixed_name_reuses_independent_review_and_keeps_first_on_error(self):
        first, other, retry = "七點開小meeting。", "七點開Zoom Meeting。", "七點開zoom meeting。"
        for failure in (False, True):
            with self.subTest(failure=failure):
                session = make_session()
                session.args.verify = True
                session.engines.models = {"whisper": SimpleNamespace(resident=True)}
                session.engines.secondary.return_value = ("whisper", "")
                session.engines.decode.side_effect = [
                    (first, "yue"), (other, "zh"),
                    RuntimeError("重聽失敗") if failure else (retry, "yue"),
                ]
                session.audioq.put(segment(1))
                session.audioq.close()
                session.recognize()
                session.reviewq.close()
                session.reviews()
                original, review = caption_events(session, 1)
                self.assertEqual(original["source"], first if failure else retry)
                self.assertEqual(review["alternate"], other)
                self.assertEqual(session.engines.decode.call_count, 3)
                self.assertEqual(session.count["review_errors"], 0)

    def test_same_text_promotes_inflight_translation_and_revised_text_cancels_it(self):
        for same in (False, True):
            with self.subTest(same=same):
                session = make_session()
                draft = dict(id=1, source="nine", start_s=0, end_s=.6)
                confirmed = dict(id=1, source="nine" if same else "not nine", start_s=0, end_s=1.4)
                session.draft_meta = draft
                session.transq.get = Mock(side_effect=[(draft, True), (confirmed, False), None])
                session.translator = Mock()
                calls, completed_streams = [], []

                def stream(text, on_partial):
                    calls.append(text)
                    session.closed_draft_through, session.confirmed_meta = 1, confirmed
                    on_partial("九" if text == "nine" else "不", "九" if text == "nine" else "不")
                    completed_streams.append(text)
                    return ("九", "九") if text == "nine" else ("不是九", "不是九")

                session.translator.translate.side_effect = stream
                session.translations()
                self.assertEqual(calls, ["nine"] if same else ["nine", "not nine"])
                self.assertEqual(completed_streams, [confirmed["source"]])
                partial, final = caption_events(session, 1)
                self.assertEqual((partial["phase"], partial["end_s"]), ("translating", 1.4))
                self.assertEqual((final["phase"], final["traditional"]), ("final", "九" if same else "不是九"))
                self.assertEqual(session.count["translation_errors"], 0)

    def test_empty_or_failed_final_retracts_inflight_draft(self):
        for failure in (False, True):
            with self.subTest(asr_error=failure):
                session = make_session()
                translator = session.translator = DelayedTranslator()
                session.audioq.get = Mock(side_effect=[segment(1, True, .5), segment(1), None])

                def decode(engine, wav):
                    if session.engines.decode.call_count == 1:
                        return "draft", "en"
                    self.assertTrue(translator.entered.wait(3))
                    if failure:
                        raise ValueError("測試的辨識錯誤")
                    return "", "en"

                session.engines.decode.side_effect = decode
                with ThreadPoolExecutor(max_workers=1) as pool:
                    translation = pool.submit(session.translations)
                    try:
                        session.recognize()
                    finally:
                        session.transq.close()
                        translator.release.set()
                    translation.result(timeout=3)
                self.assertEqual(session.count["asr_errors"], int(failure))
                self.assertEqual([r["phase"] for r in caption_events(session, 1)], ["draft", "retracted"])

    def test_audio_eviction_cancels_both_late_recognition_and_late_translation(self):
        session = make_session()
        translator = session.translator = DelayedTranslator()
        running, finish = threading.Event(), threading.Event()

        def decode(engine, wav):
            if session.engines.decode.call_count == 2:
                running.set()
                self.assertTrue(finish.wait(4))
            return "words", "en"

        session.engines.decode.side_effect = decode
        with ThreadPoolExecutor(max_workers=2) as pool:
            recognition = pool.submit(session.recognize)
            translation = pool.submit(session.translations)
            try:
                session.queue_audio(segment(1, True, .4))
                self.assertTrue(translator.entered.wait(3))
                session.queue_audio(segment(1, True, .8))
                self.assertTrue(running.wait(3))
                for number in range(1, 5):
                    session.queue_audio(segment(number))
            finally:
                session.audioq.close()
                translator.release.set()
                finish.set()
                try:
                    recognition.result(timeout=3)
                finally:
                    session.transq.close()
            translation.result(timeout=3)
        self.assertEqual(session.count["dropped"], 1)
        self.assertEqual([r["phase"] for r in caption_events(session, 1)], ["draft", "retracted"])
        for number in range(2, 5):
            self.assertEqual(caption_events(session, number)[-1]["phase"], "final")

    def test_translation_eviction_retains_confirmed_source(self):
        session = make_session()
        session.engines.decode.side_effect = [(f"confirmed {n}", "en") for n in range(1, 5)]
        session.audioq.get = Mock(side_effect=[*(segment(n) for n in range(1, 5)), None])
        session.recognize()
        dropped = caption_events(session, 1)
        self.assertEqual([row["phase"] for row in dropped], ["original", "translation_skipped"])
        self.assertEqual(dropped[-1]["source"], "confirmed 1")
        self.assertNotIn("traditional", dropped[-1])
        session.translator = Mock()
        session.translator.translate.return_value = ("完成", "完成")
        session.transq.close()
        session.translations()
        self.assertEqual(session.count["dropped"], 1)
        self.assertEqual(session.count["finals"], 3)


if __name__ == "__main__":
    unittest.main()
