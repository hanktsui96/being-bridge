"""整句優先的分句、複核和翻譯。只用合成幀及自擬文字，不開啟播放或收音。"""
import io
import json
import queue
import sys
import unittest
from array import array
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/m1"))
from live import Pending, Session
from segments import FRAME, Segmenter, Utterance
from sentences import SentenceBuffer, WAIT_S, needs_continuation


def meta(number, source, language="en", gap=0.8):
    start = number * 3
    return dict(id=number, language=language, start_s=start, end_s=start + 3 - gap,
                source=source, recognizer="qwen")


def audio(num, draft=False, near=False):
    return Utterance(num, num * 3, num * 3 + 2, bytes([num, 0]) * FRAME, draft, near_end=near)


class Sentences(unittest.TestCase):
    def test_keep_complete_prefix_and_wait_for_predicate(self):
        buf = SentenceBuffer()
        prior = "We can take it slowly. One step at a time."
        first, = buf.feed(meta(1, prior + " But what I was saying is."), 10)
        self.assertEqual(first["source"], prior)
        self.assertEqual(buf.pending["source"], "But what I was saying is.")
        self.assertEqual(buf.deadline, 10 + WAIT_S)
        second, = buf.feed(meta(2, "we can't start until 3.50."), 13)
        self.assertEqual(second["source"], "But what I was saying is we can't start until 3.50.")
        self.assertEqual(second["segment_ids"], [1, 2])
        self.assertEqual((second["start_s"], second["end_s"]), (3, 8.2))
        self.assertEqual(buf.flush(), [])

    def test_adjacent_speech_extends_wait_without_using_draft_text(self):
        buf = SentenceBuffer()
        self.assertEqual(buf.feed(meta(2, "The important thing is."), 1), [])
        self.assertEqual(buf.heard(audio(3, True), 2), [])
        self.assertEqual(buf.deadline, 2 + WAIT_S)
        finished, = buf.heard(audio(4, True), 3)
        self.assertEqual(finished["source"], "The important thing is…")
        self.assertEqual(buf.flush(), [])

    def test_preserve_numbers_names_negation_and_spoken_correction(self):
        for opening, continuation, expected in [
            ("It costs 3.50 for the.", "red one, not 5.30.", "It costs 3.50 for the red one, not 5.30."),
            ("What I meant was.", "fourteen, sorry, forty.", "What I meant was fourteen, sorry, forty."),
            ("We are going to.", "see Dr. Rao.", "We are going to see Dr. Rao."),
            ("原因是。", "我們還沒有收到。", "原因是我們還沒有收到。"),
            ("如果。", "明天下雨就取消。", "如果明天下雨就取消。"),
        ]:
            with self.subTest(opening):
                language = "en" if opening.isascii() else "zh"
                buf = SentenceBuffer()
                self.assertEqual(buf.feed(meta(1, opening, language), 1), [])
                completed, = buf.feed(meta(2, continuation, language), 2)
                self.assertEqual(completed["source"], expected)
                single, = buf.feed(meta(3, opening + (" " if language == "en" else "") + continuation, language), 3)
                self.assertEqual(single["source"], expected)

    def test_avoid_joining_complete_replies_questions_abbreviations(self):
        for text in ["Here we are.", "Yes, it is.", "Who is?", "Dr. Wu is here.",
                     "Plan A.", "I will.", "Yes, there is.", "Everything in between.", "The fare is 3.50.", "He said “no.”", "I will be there."]:
            with self.subTest(text):
                completed, = SentenceBuffer().feed(meta(1, text), 0)
                self.assertEqual(completed["source"], text)
        self.assertFalse(needs_continuation("no ending mark", "en"))
        self.assertTrue(needs_continuation("no ending mark", "en", hard_cut=True))

    def test_do_not_cross_missing_segments_pause_or_language(self):
        for first, next_item in [
            (meta(1, "The reason is."), meta(3, "a different sentence.")),
            (meta(1, "The reason is.", gap=2.7), meta(2, "a different sentence.")),
            (meta(1, "The reason is."), meta(2, "這是另一句。", "zh")),
        ]:
            buf = SentenceBuffer()
            buf.feed(first, 0)
            prior, current = buf.feed(next_item, 1)
            self.assertEqual(prior["source"], "The reason is…")
            self.assertEqual(current["source"], next_item["source"])

    def test_bound_repeated_open_ends_and_preserve_time(self):
        buf = SentenceBuffer()
        for number, text in enumerate(["He said that.", "we need to.", "look at the."], 1):
            result = buf.feed(meta(number, text), number)
        self.assertEqual(result[0]["segment_ids"], [1, 2, 3])
        self.assertEqual(result[0]["source"], "He said that we need to look at the…")
        self.assertIsNone(buf.pending)

    def test_wait_for_speech_and_respect_ten_second_limit(self):
        voice = array('h', [3000, -3000] * (FRAME // 2)).tobytes()
        quiet = bytes(FRAME * 2)
        for length in (65, 385):
            seg = Segmenter(sentences=True)
            heard = [seg.push(frame) for frame in [voice] * length + [quiet] * 29 + [voice] * 15 + [quiet] * 31]
            completed = [item for item in heard if item and not item.draft]
            self.assertEqual(len(completed), 1)
            self.assertAlmostEqual(completed[0].end_s, (length + 44) / 50)
            self.assertFalse(completed[0].hard_cut)
        seg = Segmenter(sentences=True)
        for _ in range(500):
            item = seg.push(voice)
        self.assertTrue(item.hard_cut)
        self.assertEqual(item.end_s, 10)

    def test_keep_two_independent_utterances_at_regular_pause(self):
        seg = Segmenter(sentences=True)
        voice = array('h', [3000, -3000] * (FRAME // 2)).tobytes()
        frames = ([voice] * 80 + [bytes(FRAME * 2)] * 33) * 2
        done = [u.id for u in (seg.push(frame) for frame in frames) if u and not u.draft]
        self.assertEqual(done, [1, 2])

    def test_only_verified_sentences_enter_translator(self):
        session = Session(SimpleNamespace(json=True, verify=True, sentences=True), io.StringIO())
        session.audioq.get = Mock(side_effect=[audio(1, True), audio(1, True, True), audio(1), audio(2), None])
        session.engines = Mock()
        session.engines.select.return_value = "qwen"
        session.engines.secondary.return_value = (None, "")
        session.engines.decode.side_effect = [("We leave at nine.", "en"), ("seven.", "en")]
        session.verify_source = Mock(side_effect=[("We agree. The time is.", {}), ("seven, not nine.", {})])
        session.recognize()
        self.assertEqual(session.verify_source.call_count, 2)
        session.transq.close()
        session.translator = Mock()
        session.translator.translate.side_effect = [("我們同意。", "我们同意。"), ("七點。", "七点。")]
        session.translations()
        events = [json.loads(row) for row in session.output.getvalue().splitlines()]
        self.assertEqual([e['phase'] for e in events], ["original", "original", "final", "final"])
        self.assertEqual([e["id"] for e in events], [1, 2, 1, 2])
        self.assertEqual([e["source"] for e in events[2:]], ["We agree.", "The time is seven, not nine."])
        self.assertTrue(all(call.kwargs == {"on_partial": None}
                            for call in session.translator.translate.call_args_list))
        self.assertEqual(events[-1]["segment_ids"], [1, 2])

    def test_silence_and_eof_flush_once_manual_stop_cancels(self):
        for ending in (None, queue.Empty, "stop"):
            session = Session(SimpleNamespace(json=True, verify=False, sentences=True), io.StringIO())
            session.sentences.feed(meta(1, "We left because,"), 1)
            if ending == "stop":
                session.stop.set()
            session.audioq.get = Mock(side_effect=[ending, None])
            with patch("live.time.monotonic", return_value=2):
                session.recognize()
            self.assertEqual(session.transq.depth(), int(ending != "stop"))
            if ending != "stop":
                self.assertEqual(session.transq.get()[0]["source"], "We left because…")
        pending = Pending()
        with self.assertRaises(queue.Empty):
            pending.get(timeout=0)
        pending.close()
        self.assertIsNone(pending.get(timeout=0))
