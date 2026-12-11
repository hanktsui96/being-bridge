import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/steamdeck"))
from travel_numbers import normalize_room_numbers


class RoomNumberTests(unittest.TestCase):
    def test_english_room_and_negation(self):
        for original, expected in (
            ("My room is three o five, not three fifty.", "My room is 305, not 350."),
            ("I'm in room four oh two, not four twenty.", "I'm in room 402, not 420."),
            ("Room seven zero one, not seven ten.", "Room 701, not 710."),
            ("Room number three hundred and five, not room 350.", "Room number 305, not room 350."),
            ("Room No. four oh two. Not four twenty.", "Room No. 402. Not 420."),
            ("My room is not three fifty.", "My room is not 350."),
            ("Room one two three four, not room one two four three.", "Room 1234, not room 1243."),
            ("Room zero three oh five.", "Room 0305."),
            ("Room one two three four five.", "Room one two three four five."),
        ):
            with self.subTest(original=original):
                self.assertEqual(normalize_room_numbers(original, "en"), expected)

    def test_korean_room_and_negation(self):
        original = "방 번호는 삼백오 호예요 삼백오십 호가 아니에요"
        self.assertEqual(normalize_room_numbers(original, "ko"), "방 번호는 305 호예요 350 호가 아니에요")
        self.assertEqual(normalize_room_numbers("객실 공공칠호예요", "ko"), "객실 007호예요")

    def test_other_phrases_pass_through(self):
        for lang, text in (
            ("en", "The train leaves at three thirty, not three fifteen."),
            ("en", "Room two is upstairs."),
            ("ko", "열차는 삼십 분에 출발합니다."),
            ("zh", "地址是松江路一百二十號，不是二十號。"),
        ):
            with self.subTest(lang=lang, text=text):
                self.assertEqual(normalize_room_numbers(text, lang), text)


if __name__ == "__main__":
    unittest.main()
