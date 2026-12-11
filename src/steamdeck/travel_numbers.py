"""把常見的旅館房號口語讀法換成明確數字，供翻譯使用。"""
import re

EN_DIGITS = {word: value for value, word in enumerate("zero one two three four five six seven eight nine".split())}
EN_DIGITS.update({"o": 0, "oh": 0})
EN_TEENS = {word: value for value, word in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), 10)}
EN_TENS = {word: value * 10 for value, word in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
EN_VALUES = EN_DIGITS | EN_TEENS | EN_TENS
EN_SINGLE = "|".join(EN_DIGITS)
EN_SHORT = rf"(?:{'|'.join(EN_TEENS)}|(?:{'|'.join(EN_TENS)})(?:[ -]+(?:{EN_SINGLE}))?)"
EN_CODE = (rf"(?:[0-9]{{3,4}}|(?:{EN_SINGLE})[ -]+"
           rf"(?:(?:{EN_SINGLE})[ -]+(?:{EN_SINGLE})(?:[ -]+(?:{EN_SINGLE}))?|{EN_SHORT}|"
           rf"hundred(?:[ -]+(?:and[ -]+)?(?:{EN_SHORT}|(?:{EN_SINGLE})))?))")
# 超過支援長度時保留整串原文，不能只換掉前三、四位。
EN_CODE += rf"(?![ -]+(?:{'|'.join(EN_VALUES)}|hundred|thousand|[0-9]+)\b)"
EN_ROOM = re.compile(
    rf"(?P<prefix>\broom(?:\s+(?:number|no\.?))?(?:\s+is)?(?:\s+not)?[ \t:#]+)(?P<number>{EN_CODE})\b"
    rf"(?:(?P<joiner>(?:[ \t]*[,;.]\s*|[ \t]+)not[ \t]+(?:room[ \t]+)?)(?P<other>{EN_CODE})\b)?",
    re.IGNORECASE,
)

KO_DIGITS = {word: value for value, word in enumerate("영일이삼사오육칠팔구")}
KO_DIGITS["공"] = 0
KO_UNITS = {"십": 10, "백": 100, "천": 1000}
KO_ROOM_NUMBER = re.compile(r"(?<![가-힣])([영공일이삼사오육칠팔구십백천]+)(?=\s*호)")


def english_number(text):
    if text.isdigit():
        return text
    first, *tail = re.split(r"[ -]+", text.lower())
    if len(tail) in (2, 3) and all(word in EN_DIGITS for word in tail):
        return "".join(str(EN_DIGITS[word]) for word in (first, *tail))
    if tail[0] == "hundred":
        tail = [word for word in tail[1:] if word != "and"]
    return str(EN_DIGITS[first] * 100 + sum(EN_VALUES[word] for word in tail))


def english_room(match):
    result = match["prefix"] + english_number(match["number"])
    if match["other"]:
        result += match["joiner"] + english_number(match["other"])
    return result


def korean_room(match):
    text = match[1]
    if all(char in KO_DIGITS for char in text):
        return "".join(str(KO_DIGITS[char]) for char in text)
    number, digit = 0, None
    for char in text:
        if char in KO_UNITS:
            number += (digit if digit is not None else 1) * KO_UNITS[char]
            digit = None
        else:
            digit = KO_DIGITS[char]
    return str(number + (digit or 0))


def normalize_room_numbers(text, language):
    if language == "en":
        return EN_ROOM.sub(english_room, text)
    if language == "ko" and ("방" in text or "객실" in text):
        return KO_ROOM_NUMBER.sub(korean_room, text)
    return text
