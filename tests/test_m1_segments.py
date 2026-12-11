import sys
import unittest
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from segments import FIRST_DRAFT_FRAMES, FRAME, MAX_FRAMES, Segmenter


def frame(amplitude):
    return array("h", [amplitude, -amplitude] * (FRAME // 2)).tobytes()


class LongUtteranceBoundaries(unittest.TestCase):
    def split_and_check_pcm(self, levels):
        # 每幀有可區別內容，因此串接相等同時檢查遺失、重複與順序。
        frames = [frame(level + i % 13) for i, level in enumerate(levels)]
        splitter = Segmenter()
        finals = []
        for data in frames:
            chunk = splitter.push(data)
            if chunk and not chunk.draft:
                finals.append(chunk)
        tail = splitter.finish()
        if tail:
            finals.append(tail)
        self.assertEqual(b"".join(item.pcm for item in finals), b"".join(frames))
        self.assertEqual([item.id for item in finals], list(range(1, len(finals) + 1)))
        return [len(item.pcm) // (2 * FRAME) for item in finals]

    def test_long_pause_over_background_noise(self):
        for loud, quiet in [(5000, 350), (1000, 70)]:
            with self.subTest(loud=loud):
                lengths = self.split_and_check_pcm([loud] * 390 + [quiet] * 15 + [loud] * 90)
                self.assertEqual(len(lengths), 2)
                self.assertTrue(390 < lengths[0] < 405)

    def test_music_does_not_bridge_short_phrases(self):
        splitter = Segmenter()
        levels = ([65, 80, 98, 75, 47] * 15 + [1000] * 55 + [65, 80, 98, 75, 47] * 9
                  + [600] * 60 + [65, 80, 98, 75, 47] * 12)
        finals = []
        for level in levels:
            item = splitter.push(frame(level))
            if item and not item.draft:
                finals.append(item)
        self.assertEqual(len(finals), 2)
        self.assertAlmostEqual(finals[0].end_s, 2.60)
        self.assertAlmostEqual(finals[1].end_s, 4.70)
        self.assertIsNone(splitter.finish())

    def test_short_lull_before_limit(self):
        lengths = self.split_and_check_pcm([2500] * 450 + [115] * 5 + [2500] * 95)
        self.assertTrue(450 < lengths[0] < 455)

    def test_uniform_signal_remains_bounded(self):
        self.assertEqual(self.split_and_check_pcm([2400] * 580), [MAX_FRAMES, 80])

    def test_short_sentence_still_drafts_and_waits_800ms(self):
        splitter = Segmenter()
        for _ in range(FIRST_DRAFT_FRAMES - 1):
            self.assertIsNone(splitter.push(frame(1400)))
        self.assertTrue(splitter.push(frame(1400)).draft)
        for i in range(39):
            chunk = splitter.push(frame(0))
            self.assertTrue(chunk is None or chunk.draft)
        self.assertFalse(splitter.push(frame(0)).draft)

    def test_player_stops_sending_samples_before_end_of_sentence(self):
        splitter = Segmenter()
        for _ in range(25):
            splitter.push(frame(1400))
        self.assertIsNone(splitter.finish_after_gap(.79))
        final = splitter.finish_after_gap(.81)
        self.assertEqual((final.id, len(final.pcm), final.draft), (1, 25 * FRAME * 2, False))
        self.assertIsNone(splitter.finish_after_gap(12))
        for _ in range(25):
            splitter.push(frame(1200))
        self.assertEqual(splitter.finish().id, 2)


if __name__ == "__main__":
    unittest.main()
