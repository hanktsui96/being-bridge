import sys
import unittest
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from segments import END_QUIET_FRAMES, FIRST_DRAFT_FRAMES, FRAME, MAX_FRAMES, Segmenter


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

    def test_first_draft_and_regular_updates(self):
        splitter = Segmenter()
        drafts = []
        for i in range(210):
            part = splitter.push(frame(1400))
            if part:
                self.assertTrue(part.draft)
                drafts.append(i + 1)
        self.assertLessEqual(drafts[0], 35)
        self.assertGreaterEqual(len(drafts), 4)
        self.assertEqual(drafts[1] - drafts[0], 20)
        self.assertTrue(all(45 <= y - x <= 60 for x, y in zip(drafts[1:], drafts[2:])))

    def test_early_update_adds_context_before_periodic_cadence(self):
        splitter = Segmenter()
        for _ in range(2):
            frames = []
            for level in [0] * 15 + [1200] * 130 + [0] * 40:
                item = splitter.push(frame(level))
                if item and item.draft:
                    frames.append(item)
            first, second, third = frames[:3]
            self.assertEqual(first.id, second.id)
            self.assertTrue(second.pcm.startswith(first.pcm))
            self.assertAlmostEqual(second.end_s - first.end_s, .40)
            self.assertAlmostEqual(third.end_s - second.end_s, 1.1)
            self.assertTrue(frames[-1].near_end)

    def test_quiet_sentence_can_finish_in_540ms(self):
        self.assertEqual(END_QUIET_FRAMES, 27)
        splitter = Segmenter()
        for _ in range(FIRST_DRAFT_FRAMES - 1):
            self.assertIsNone(splitter.push(frame(1400)))
        self.assertTrue(splitter.push(frame(1400)).draft)
        for i in range(END_QUIET_FRAMES - 1):
            chunk = splitter.push(frame(0))
            self.assertTrue(chunk is None or chunk.draft)
        self.assertFalse(splitter.push(frame(0)).draft)

    def test_complete_tail_can_be_checked_before_confirmation(self):
        splitter = Segmenter()
        for _ in range(53):
            splitter.push(frame(1400))
        early = None
        for _ in range(END_QUIET_FRAMES - 1):
            item = splitter.push(frame(0))
            if item and item.near_end:
                early = item
        self.assertIsNotNone(early)
        self.assertTrue(early.draft)
        final = splitter.push(frame(0))
        self.assertFalse(final.draft)
        self.assertEqual((early.id, early.wav()), (final.id, final.wav()))

    @staticmethod
    def pieces(levels):
        splitter = Segmenter()
        results = []
        for level in levels:
            item = splitter.push(frame(level))
            if item and not item.draft:
                results.append(item)
        return results

    def test_close_phrases_keep_next_onset_without_repeating_tail(self):
        # 句距 620 ms，緊接第二句的 6 幀輕聲低於門檻，仍須留在第二段開頭。
        parts = self.pieces([1900] * 50 + [0] * 25 + [22] * 6 + [1100] * 40 + [0] * 45)
        self.assertEqual(len(parts), 2)
        self.assertAlmostEqual(parts[0].end_s, 1)
        self.assertAlmostEqual(parts[1].end_s, 2.42)
        self.assertLessEqual(parts[0].start_s + len(parts[0].pcm) / 32000, parts[1].start_s)
        self.assertIn(frame(22) * 6 + frame(1100), parts[1].pcm)
        self.assertNotIn(frame(1900), parts[1].pcm)

    def test_breath_and_short_opening_remain_in_context(self):
        for length, gap in [(50, 24), (9, 33)]:
            parts = self.pieces([1300] * length + [0] * gap + [1200] * 60 + [0] * 40)
            self.assertEqual(len(parts), 1)
            self.assertIn(frame(1300) + frame(0) * gap + frame(1200), parts[0].pcm)

    def test_music_above_old_ceiling_before_or_during_playback(self):
        bed = [380, 410, 430, 410, 390]
        for offset in range(5):
            # 啟動時靜音長度不固定，或已說完一句之後才出現配樂。
            for intro in ([0] * (10 + offset) + bed * 12, [0] * offset):
                levels = intro + [1800] * 60 + bed * 7 + [1400] * 60 + bed * 10
                parts = self.pieces(levels)
                self.assertEqual(len(parts), 2)
                self.assertAlmostEqual(parts[0].end_s, (len(intro) + 60) * .02)
                self.assertAlmostEqual(parts[1].end_s, (len(intro) + 155) * .02)

    def test_a_single_weak_beat_does_not_merge_phrases_but_continuing_speech_does(self):
        # 穩定底音 300，略超過判定門檻的弱聲既可能是瞬間節拍，也可能是下一個音節。
        for weak, count in [(1, 2), (5, 1)]:
            levels = [300] * 60 + [1800] * 60 + [300] * 14 + [350] * weak
            levels += [300] * 16 + [1300] * 40 + [300] * 45
            parts = self.pieces(levels)
            self.assertEqual(len(parts), count)
            if count == 1:
                self.assertIn(frame(350) * weak, parts[0].pcm)

    def test_isolated_beat_over_music_does_not_create_a_caption(self):
        splitter = Segmenter()
        bed = [350] * 12 + [415] + [350] * 80
        for level in bed:
            self.assertIsNone(splitter.push(frame(level)))
        self.assertIsNone(splitter.finish())

    def test_steady_soft_syllable_cannot_erase_a_quieter_second_half(self):
        first = [1800] * 35
        second = [290, 600, 405, 665] * 12 + [600] * 35
        parts = self.pieces([180] * 50 + first + second + [180] * 55)
        self.assertEqual(len(parts), 1)
        self.assertIn(b"".join(frame(x) for x in first + second), parts[0].pcm)

    def test_soft_speech_and_loud_syllables_are_not_learned_as_music(self):
        for levels in ([39, 82, 41, 119, 175] * 16, [600, 1200, 800, 1450] * 20):
            parts = self.pieces([0] * 12 + levels + [0] * 40)
            self.assertEqual(len(parts), 1)
            self.assertIn(b"".join(frame(x) for x in levels), parts[0].pcm)

    def test_hold_short_burst_when_samples_pause(self):
        splitter = Segmenter()
        for _ in range(9):
            splitter.push(frame(1100))
        self.assertIsNone(splitter.finish_after_gap(.65))
        self.assertIsNotNone(splitter.finish_after_gap(.73))

    def test_resumed_caption_never_inherits_audio_before_a_clock_gap(self):
        for quiet in (18, 40):  # 透過缺樣本收尾，或已在靜音時定稿。
            splitter = Segmenter()
            for level in [1300] * 60 + [0] * quiet:
                splitter.push(frame(level))
            splitter.finish_after_gap(.6)
            restart = splitter.clock * .02
            for _ in range(60):
                splitter.push(frame(1200))
            second = splitter.finish()
            self.assertAlmostEqual(second.start_s, restart)
            self.assertEqual(second.pcm, frame(1200) * 60)

    def test_player_stops_sending_samples_before_end_of_sentence(self):
        splitter = Segmenter()
        for _ in range(25):
            splitter.push(frame(1400))
        self.assertIsNone(splitter.finish_after_gap(.53))
        final = splitter.finish_after_gap(.55)
        self.assertEqual((final.id, len(final.pcm), final.draft), (1, 25 * FRAME * 2, False))
        self.assertIsNone(splitter.finish_after_gap(12))
        for _ in range(25):
            splitter.push(frame(1200))
        self.assertEqual(splitter.finish().id, 2)


if __name__ == "__main__":
    unittest.main()
