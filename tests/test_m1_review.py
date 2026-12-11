import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from review import compare_sources, confirms_name, mixed_word
from asr import vocabulary
from run_m1 import review_cues


class SourceComparison(unittest.TestCase):
    def test_numerals(self):
        for a, b in [
            ("7, not 11.", "Seven, not eleven!"),
            ("会議は七時です。", "会議は7時です"),
            ("일곱 시에 만나요.", "7시에 만나요"),
            ("เจ็ดโมง ไม่ใช่เก้าโมง", "๗ โมงไม่ใช่ ๙ โมง"),
        ]:
            with self.subTest(a=a):
                self.assertEqual(compare_sources(a, b)[0], "agree")

    def test_keep_numeric_separators(self):
        for a, b in [("1.25", "125"), (".5", "5"), ("1,234", "1.234"), ("-3", "3"), ("7:11", "711")]:
            self.assertIn("數字", compare_sources(a, b)[1])

    def test_names_and_chinese_disagreements(self):
        self.assertIn("數字", compare_sources("房號三百零五", "房號三百五十")[1])
        self.assertIn("否定", compare_sources("明天不去機場", "明天去機場")[1])
        self.assertIn("否定", compare_sources("请别开门", "请开门")[1])
        self.assertIn("專名", compare_sources("七點開小meeting", "七點開Zoom Meeting")[1])
        self.assertEqual(vocabulary(" Zoom，Zoom、ACME Labs, <|test|>"), ["Zoom", "ACME Labs"])

    def test_mixed_name_requires_independent_agreement(self):
        first = mixed_word("七點開小 meeting，唔好遲到。")
        second = mixed_word("七點開ZoomMeeting，請勿遲到")
        self.assertTrue(confirms_name(first, second, "七點開 Zoom meeting，唔好遲到。"))
        for phrase in ("九點開Zoom meeting，唔好遲到。", "七點開Zoom meeting，好遲到。",
                       "七點開Teams meeting，唔好遲到。", "七點開Zoom meeting，唔好早到。"):
            self.assertFalse(confirms_name(first, second, phrase))
        for word in ("唔", "九", "兩", "不", "冇"):
            self.assertFalse(confirms_name(mixed_word("七點開" + word + "meeting"), second, "七點開Zoom meeting"))
        self.assertFalse(confirms_name(first, mixed_word("七點開NotMeeting"), "七點開Not Meeting，唔好遲到。"))

    def test_fixture_direction(self):
        def flags(text):
            return review_cues("english", [dict(traditional=text)])
        self.assertEqual(flags("火車七點開，不是十一點。"), [])
        self.assertEqual(flags("不是十一點，而是七點。"), [])
        self.assertIn("number_polarity", flags("十一點開，不是七點。"))
        self.assertIn("number_polarity", flags("不是七點，是十一點。"))

    def test_negation(self):
        for a, b in [("not seven", "7"), ("行きません", "行きます"),
                     ("아홉 시가 아닙니다", "아홉 시입니다"), ("ไม่ใช่เก้าโมง", "เก้าโมง")]:
            self.assertIn("否定", compare_sources(a, b)[1])

    @unittest.skipUnless(sys.platform == "darwin", "macOS 字形轉換")
    def test_script_variants(self):
        self.assertEqual(compare_sources("明天七點開會。", "明天7点开会")[0], "agree")
        self.assertEqual(compare_sources("乾", "幹")[0], "different")


if __name__ == "__main__":
    unittest.main()
