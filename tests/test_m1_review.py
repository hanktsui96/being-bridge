import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from review import compare_sources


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
