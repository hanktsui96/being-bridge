"""縮成幾個可控片段的工作階段，不需啟動音訊裝置或模型。"""
import io
import json
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from live import ReviewTimeout, Session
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
    def reviewed(self, primary, alternate, retries, language="en", engine="qwen",
                 *, confirmation=None, selected_language="auto"):
        session = make_session()
        session.args.verify = True
        session.engines.select.return_value = engine
        session.engines.language = selected_language
        if isinstance(confirmation, Exception):
            session.engines.confirm_cantonese.side_effect = confirmation
        else:
            session.engines.confirm_cantonese.return_value = confirmation
        secondary = "whisper" if engine == "qwen" else "qwen"
        session.engines.secondary.return_value = (secondary if alternate is not None else None, "")
        main = iter([primary, *retries])
        heard = []

        def decode(model, wav):
            if model == engine:
                heard.append(wav)
                result = next(main)
            else:
                result = alternate
            if isinstance(result, Exception):
                raise result
            return result if isinstance(result, tuple) else (result, language)

        session.engines.decode.side_effect = decode
        session.audioq.put(segment(1))
        session.audioq.close()
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(session.reviews)
            try:
                session.recognize()
            finally:
                session.reviewq.close()
            worker.result(timeout=2)
        session.transq.close()
        session.translator = Mock()
        session.translator.translate.side_effect = lambda source, on_partial: ("繁 " + source, "简 " + source)
        session.translations()
        original, review, final = caption_events(session, 1)
        self.assertEqual((original["phase"], review["phase"], final["phase"]), ("original", "review", "final"))
        self.assertEqual(original["source"], final["source"])
        self.assertEqual(final["traditional"], "繁 " + original["source"])
        self.assertEqual(final["simplified"], "简 " + original["source"])
        self.assertEqual(session.translator.translate.call_count, 1)
        self.assertEqual(session.count["corrections"], int(review["review"] == "corrected"))
        for wav in heard[1:]:
            self.assertGreater(len(wav), len(heard[0]))
            self.assertTrue(wav.endswith(heard[0][44:]))
        return original["source"], review, session

    def test_mixed_ending_requires_whole_sentence_confirmation_before_translation(self):
        first, retry = "你想要Cards啊？", "你想要card啊？"
        other = ("你想要卡片嗎？", "zh")
        for heard, accepted in [("你想要Card 啊?", True), ("你唔想要card啊？", False),
                                ("你想要card三張啊？", False), ("你想要Cards啊？", False),
                                ("", False), (ReviewTimeout(), False), (RuntimeError(), False)]:
            with self.subTest(heard=heard):
                text, review, session = self.reviewed(first, other, [retry], "yue", confirmation=heard)
                self.assertEqual(text, retry if accepted else first)
                self.assertEqual(review["review"], "corrected" if accepted else "retained")
                self.assertEqual(review["alternate"], heard if accepted else other[0])
                self.assertEqual(session.count["review_errors"], int(isinstance(heard, RuntimeError)))
                session.engines.confirm_cantonese.assert_called_once_with(segment(1).wav())
                self.assertEqual(session.count["finals"], 1)

    def test_no_language_override_when_selection_is_manual_or_language_does_not_match(self):
        for mode, language, secondary in [("yue", "yue", "zh"), ("auto", "zh", "zh"), ("auto", "yue", "en")]:
            first, retry = "你想要Cards啊？", "你想要card啊？"
            text, _, session = self.reviewed(first, ("你想要卡片嗎？", secondary), [retry, retry], language,
                                             confirmation=retry, selected_language=mode)
            self.assertEqual(text, first)
            session.engines.confirm_cantonese.assert_not_called()
            self.assertEqual(session.count["review_errors"], 0)

    def test_extra_review_cannot_extend_deadline_or_replace_newer_audio(self):
        for reason in ("expired", "backlog", "stop"):
            session = make_session()
            session.engines.language = "auto"
            session.engines.secondary.return_value = ("whisper", "")
            original, retry = "要Cards呀？", "要Card呀？"
            item = segment(1)
            pending = session.begin_review(1, "whisper", item.wav())
            pending.future.set_result(("要卡片嗎？", "zh"))
            session.engines.decode.return_value = (retry, "yue")
            with patch("live.time.monotonic", return_value=100) as clock:
                def complete(job):
                    if reason == "expired":
                        clock.return_value += .651
                    elif reason == "backlog":
                        session.audioq.put(segment(2))
                    else:
                        session.stop.set()
                    job.future.set_result(retry)
                session.reviewq.put = Mock(side_effect=complete)
                text, review = session.verify_source(item, item.wav(), "qwen", "yue", original)
                session.reviewq.put.assert_called_once()
                self.assertEqual((text, review["review"]), (original, "retained"))
                self.assertEqual(session.count["review_errors"], 0)

    def test_mixed_name_reuses_independent_review_and_keeps_first_on_error(self):
        first, other, retry = "七點開小meeting。", "七點開Zoom Meeting。", "七點開zoom meeting。"
        for failure in (False, True):
            with self.subTest(failure=failure):
                source, review, session = self.reviewed(
                    first, (other, "zh"), [RuntimeError("重聽失敗") if failure else retry], "yue")
                self.assertEqual(source, first if failure else retry)
                self.assertEqual(review["alternate"], other)
                self.assertEqual(session.engines.decode.call_count, 3)
                self.assertEqual(session.count["review_errors"], int(failure))

    def test_name_can_be_recovered_after_first_alignment_misses(self):
        first = "我哋去小 meeting，唔好遲到。"
        verifier = "我們去Team Meeting，別遲到。"
        corrected = "我哋去Team meeting，唔好遲到。"
        text, review, _ = self.reviewed(first, (verifier, "zh"), [first, first, corrected], "yue")
        self.assertEqual((text, review["review"]), (corrected, "corrected"))

    def test_pause_name_stays_inside_matching_audio_language_and_segment(self):
        for change in ("same", "id", "recording", "engine", "language", "not_paused"):
            with self.subTest(change=change):
                session = make_session()
                session.args.verify = True
                earlier = Utterance(1, 0, .8, b"AB" * 12800, True, near_end=change != "not_paused")
                audio = (b"CD" * 12800 if change == "recording" else earlier.pcm) + b"EF" * 12800
                final = Utterance(2 if change == "id" else 1, 0, 1.6, audio, False)
                session.audioq.get = Mock(side_effect=[earlier, final, None])
                first = "今次開小meeting，唔好遲到。"
                session.engines.select.side_effect = ["whisper" if change == "engine" else "qwen", "qwen"]
                session.engines.secondary.return_value = ("whisper", "")
                session.engines.decode.side_effect = [
                    ("今次開Team meeting。", "zh" if change == "language" else "yue"),
                    (first, "yue"), (first, "yue"), (first, "yue"), (first, "yue"), (first, "yue")]
                session.begin_review = Mock()
                session.begin_review.return_value.future.result.return_value = ("今次開Team Meeting，勿遲到。", "zh")
                session.recognize()
                result = caption_events(session, final.id)[-1]
                self.assertEqual(result["source"], "今次開Team meeting，唔好遲到。" if change == "same" else first)
                self.assertEqual(result["review"], "corrected" if change == "same" else "retained")
                self.assertEqual(session.count["review_errors"], 0)

    def test_repeated_pause_draft_is_emitted_once_then_promoted(self):
        session = make_session()
        draft = segment(1, True)
        draft.near_end = True
        session.engines.decode.return_value = ("words", "en")
        session.audioq.get = Mock(side_effect=[draft, draft, segment(1), None])
        session.recognize()
        self.assertEqual(session.engines.decode.call_count, 1)
        self.assertEqual([r["phase"] for r in caption_events(session, 1)], ["draft", "original"])

    def test_verified_replay_changes_source_and_both_translations_before_final(self):
        for first, other, retry, lang in [
                ("Meet at nine.", "Meet at 7.", "Meet at seven!", "en"),
                ("Drive away.", "Do not drive away.", "Do not drive away.", "en"),
                ("明天去開會", "明天不去开会", "明天不去開會。", "zh"),
                ("They lost the key.", "They found the key.", "They found the key!", "en")]:
            with self.subTest(source=first):
                source, review, session = self.reviewed(first, other, [retry], lang)
                self.assertEqual((source, review["review"]), (retry, "corrected"))
                self.assertEqual(session.count["finals"], 1)
                self.assertEqual(session.count["review_errors"], 0)

    def test_whisper_as_primary_and_retry_disagreement(self):
        source, review, _ = self.reviewed("Room 11", "Room seven", ["Room 12", "Room 7"], engine="whisper")
        self.assertEqual((source, review["review"], review["verifier"]), ("Room 7", "corrected", "qwen"))
        for retries in [["Room 11"], ["Room 10", "Room 8"], [("Room seven", "fr")]]:
            source, review, session = self.reviewed("Room 11", "Room seven", retries)
            self.assertEqual((source, review["review"]), ("Room 11", "retained"))
            self.assertEqual(session.count["review_errors"], 0)

    def test_equal_unavailable_and_unsupported_do_not_guess(self):
        for other, state in [("At 7!", "agree"), (None, "skipped"), (RuntimeError(), "unavailable"), ("", "retained")]:
            source, review, session = self.reviewed("At seven.", other, [])
            self.assertEqual((source, review["review"]), ("At seven.", state))
            self.assertEqual(session.count["review_errors"], int(state == "unavailable"))
            self.assertNotIn("請核對", session.output.getvalue())

    def test_early_review_cannot_correct_a_different_recording(self):
        session = make_session()
        session.engines.secondary.return_value = ("whisper", "")
        tentative = session.begin_review(1, "whisper", b"abc")
        self.assertIs(session.begin_review(1, "whisper", b"abc"), tentative)
        # 尚在處理較短的停頓稿，此時不可把它當作句尾。
        self.assertIsNone(session.begin_review(1, "whisper", b"def"))
        tentative.future.set_result(("Not seven", "en"))
        next_job = session.begin_review(1, "whisper", b"def")
        self.assertIsNot(next_job, tentative)
        next_job.future.set_result(("Seven", "en"))
        self.assertIsNot(session.begin_review(2, "whisper", b"def"), next_job)

    def test_replay_avoids_backlog_and_shutdown(self):
        for reason in ("backlog", "stopping"):
            session = make_session()
            session.engines.secondary.return_value = ("whisper", "")
            job = session.begin_review(1, "whisper", b"abc")
            job.future.set_result(("Room 9", "en"))
            if reason == "backlog":
                session.audioq.put(segment(2))
            else:
                session.stop.set()
            source, review = session.verify_source(segment(1), b"abc", "qwen", "en", "Room 7")
            self.assertEqual((source, review["review"]), ("Room 7", "retained"))
            session.engines.decode.assert_not_called()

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
