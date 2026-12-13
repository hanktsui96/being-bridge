import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from review import compare_sources, confirms_name, mixed_ending, mixed_word, paused_name, resolve_source
from asr import vocabulary
from run_m1 import review_cues
from score_m1 import score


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

    def test_only_one_foreign_ending_without_other_edits_can_be_checked(self):
        missing = "想要最新的資料嗎？"
        for a, b in [("你想要Update啊？", "你想要updates啊？"), ("試吓Cards啦。", "試吓card啦。")]:
            with self.subTest(text=a):
                self.assertTrue(mixed_ending(a, missing, b))
                self.assertTrue(mixed_ending(b, missing, a))
                self.assertFalse(mixed_ending(a, "讀下update先", b))
                self.assertFalse(mixed_ending(a, "資料Ａ", b))
                self.assertFalse(mixed_ending(a, "...", b))

    def test_mixed_endings_reject_extra_words_numbers_and_negation(self):
        for a, b in [
            ("要card？", "要cars？"), ("讀cat", "讀cats"), ("要card", "要cardio"),
            ("唔要cards", "要card"), ("要cards十一張", "要card一張"),
            ("要card2", "要cards2"), ("要card-2", "要cards-2"), ("要card 先", "要cards先"),
            ("讀red card", "讀red cards"), ("讀four", "讀fours"), ("讀sixty", "讀sixtys"),
            ("讀never", "讀nevers"), ("讀cannot", "讀cannots"), ("讀million", "讀millions"),
            ("Cards", "Card"), ("改card！", "改cards。"), ("要card唔要卡", "要cards要卡"),
        ]:
            with self.subTest(text=a):
                self.assertFalse(mixed_ending(a, "需要這張卡嗎", b))

    def test_compound_at_pause_requires_exact_context_and_full_replay(self):
        first = "七點開小meeting，唔好遲到。"
        other = "七點開TeamMeeting，請勿遲到。"
        phrase = "七點開Team meeting。"
        heard = paused_name(phrase)
        self.assertEqual(resolve_source(first, other, lambda ms: first, heard),
                         ("七點開Team meeting，唔好遲到。", "corrected"))
        for earlier in [None, paused_name("九點開Team meeting。"), paused_name("七點開Team meet。"),
                        paused_name("七點開Teams meeting。"), paused_name("七點開TeamMeeting。")]:
            self.assertEqual(resolve_source(first, other, lambda ms: first, earlier), (first, "retained"))
        for retry in [None, "", "九點開小meeting，唔好遲到。", "七點開小meeting，好遲到。"]:
            self.assertEqual(resolve_source(first, other, lambda ms: retry, heard), (first, "retained"))
        for word in ("唔", "冇", "九", "十", "未", "沒"):
            changed = first.replace("小", word)
            self.assertEqual(resolve_source(changed, other, lambda ms: changed, heard), (changed, "retained"))
        for word in ("Not", "Nine", "Never"):
            phrase = paused_name("七點開" + word + " meeting。")
            self.assertEqual(resolve_source(first, other.replace("Team", word), lambda ms: first, phrase),
                             (first, "retained"))

    def test_original_errors_include_unpaired_sentences_and_ignore_drafts(self):
        records = [
            dict(kind="conditions", data=dict(fixtures=[
                dict(name="a", reference="A seven."), dict(name="b", reference="ABC")])),
            dict(kind="pipeline", data=dict(event="caption", phase="draft", id=1, source="D", time_s=1.5)),
            dict(kind="pipeline", data=dict(event="caption", phase="original", id=1, source="a 7 AC", time_s=3.2)),
            dict(kind="fixture", data=dict(case="a", start_s=1, segments=[])),
            dict(kind="fixture", data=dict(case="b", start_s=2, segments=[])),
            dict(kind="result", data=dict(expected=2)),
        ]
        result = score(records)
        self.assertEqual((result["edits"], result["reference_chars"]), (1, 5))
        self.assertIsNone(result["first_source_median_s"])
        with self.assertRaises(ValueError):
            score(records[:-1])

    def test_stable_prefix_requires_four_correct_characters_through_confirmation(self):
        records = [dict(kind="conditions", data=dict(fixtures=[dict(name="a", reference="ABcde")]))]
        for idx, text in enumerate(["Ab", "ABCD", "ABdc", "A b cd", "ABCDE"]):
            records.append(dict(kind="pipeline", data=dict(
                event="caption", phase="original" if idx == 4 else "draft", id=1,
                source=text, time_s=idx + 1.5)))
        records += [dict(kind="fixture", data=dict(case="a", start_s=1, segments=[dict(id=1)])),
                    dict(kind="result", data=dict(expected=1))]
        result = score(records)
        self.assertEqual((result["first_source_median_s"], result["stable_prefix4_median_s"]), (.5, 3.5))
        records[-3]["data"]["source"] = "ABCx"
        result = score(records)
        self.assertEqual(result["stable_prefix4_count"], 0)
        self.assertIsNone(result["stable_prefix4_median_s"])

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
