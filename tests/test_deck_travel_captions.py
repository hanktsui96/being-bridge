"""同一麥克風的連續字幕、重判及最短閱讀時間。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/steamdeck"))
from travel_captions import CaptionFlow, reading_seconds


def event(source, target, original, text, final=False):
    return dict(source=source, target=target, original=original, text=text, final=final)


class CaptionTests(unittest.TestCase):
    def test_latin_reading_time_uses_words(self):
        self.assertEqual(reading_seconds("好。", "zh"), 2.2)
        self.assertLess(reading_seconds("The train starts at seven o'clock, not eleven o'clock.", "en"), 3)
        self.assertEqual(reading_seconds("很長的一段對話" * 10, "zh"), 4.5)

    def test_two_turns_stay_paired_and_last_sentence_remains(self):
        flow = CaptionFlow()
        flow.submit(1, event("en", "zh", "Seven, not eleven.", "七，不是十一。", True))
        for i in range(20):
            flow.tick(i / 25)
        self.assertEqual(flow.lines, ("Seven, not eleven.", "七，不是十一。"))
        flow.submit(2, event("zh", "en", "車站在哪？", "Where is the station?", True))
        flow.tick(flow.hold_until - .01)
        self.assertEqual(flow.direction, ("en", "zh"))
        for i in range(30):
            flow.tick(5 + i / 25)
        flow.tick(999)
        self.assertEqual(flow.lines, ("車站在哪？", "Where is the station?"))
        self.assertEqual(flow.direction, ("zh", "en"))

    def test_unconfirmed_direction_and_unrelated_audio(self):
        flow = CaptionFlow()
        flow.submit(1, event("en", "zh", "seven", "七"))
        flow.tick(0)
        flow.submit(1, event("zh", "en", "車站", "station"))
        flow.tick(.5)
        self.assertEqual(flow.lines, ("seven", "七"))
        flow.submit(1, event("zh", "en", "車站", "station", True))
        flow.tick(1)
        self.assertEqual(flow.lines, ("車站", "station"))
        flow.submit(2, event("en", "zh", "OK", "好"))
        flow.tick(8)
        flow.discard(2)
        flow.tick(9)
        self.assertEqual(flow.lines, ("車站", "station"))

    def test_interrupted_draft_does_not_block_new_session(self):
        flow = CaptionFlow()
        flow.submit((1, 1), event("en", "zh", "nine", "九"))
        flow.tick(0)
        flow.submit((1, 2), event("en", "zh", "eleven", "十一"))
        flow.abandon_drafts()
        flow.submit((2, 1), event("en", "zh", "seven, not nine", "七，不是九", True))
        for i in range(40):
            flow.tick(1 + i / 25)
        self.assertEqual(flow.lines, ("seven, not nine", "七，不是九"))
        self.assertFalse(flow.pending)

    def test_missing_translation_preserves_original(self):
        flow = CaptionFlow()
        flow.submit(1, event("ja", "zh", "いいえ", "", True))
        for i in range(12):
            flow.tick(i)
        self.assertEqual(flow.lines, ("いいえ", ""))


if __name__ == "__main__":
    unittest.main()
