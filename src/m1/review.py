"""比對兩份原語轉錄。來源保留不變，差異提示供使用者覆核。"""

import re
import unicodedata

if __package__:
    from .chinese import script_variants
else:
    from chinese import script_variants


EN_NUMBERS = {word: str(i) for i, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split()
)}
TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
HAN_DIGITS = {word: i for i, word in enumerate("零一二三四五六七八九")}
HAN_DIGITS.update({"〇": 0, "兩": 2, "两": 2})
HAN_NUMBER = re.compile(r"[零〇一二兩两三四五六七八九十百千萬万億亿]+(?=[点點時时分秒人個个年日月円元])")
OTHER_NUMBERS = {
    **dict(zip("한 두 세 네 다섯 여섯 일곱 여덟 아홉 열".split(), range(1, 11))),
    **dict(zip("หนึ่ง สอง สาม สี่ ห้า หก เจ็ด แปด เก้า สิบ".split(), range(1, 11))),
}
COUNTED = re.compile("(" + "|".join(OTHER_NUMBERS) + r")\s*(?=시|명|개|โมง|คน|บาท)")
NUMBER = r"[+−-]?(?:\d+(?:[.,:/]\d+)*|[.,]\d+)"
TOKEN = re.compile(NUMBER + r"|[a-z]+(?:'[a-z]+)*|.", re.DOTALL)
NEGATION = re.compile(r"\b(?:no|not|never|cannot|[a-z]+n't)\b|唔|冇|不[是会會要可得]|没[有法]|沒[有法]|"
                      r"ありません|ません|ない|않|아니|아닙|없|ไม่")


def _han_number(match):
    value = match[0]
    if len(value) == 1 and value in HAN_DIGITS:
        return str(HAN_DIGITS[value])
    if re.fullmatch(r"[一二三四五六七八九]?十[一二三四五六七八九]?", value):
        tens, ones = value.split("十")
        return str(HAN_DIGITS.get(tens, 1) * 10 + HAN_DIGITS.get(ones, 0))
    return value


def _tokens(text):
    text = HAN_NUMBER.sub(_han_number, text)
    text = COUNTED.sub(lambda m: str(OTHER_NUMBERS[m[1]]), text)
    text = re.sub(r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
                  r"(?:[ -](one|two|three|four|five|six|seven|eight|nine))?\b",
                  lambda m: str(TENS[m[1]] + int(EN_NUMBERS.get(m[2], "0"))), text)
    values, numbers = [], []
    for match in TOKEN.finditer(text):
        token = EN_NUMBERS.get(match[0], match[0])
        if re.fullmatch(NUMBER, token):
            numbers.append(token)
            values.append(token)
            continue
        # 保留數字內的分隔符號、正負、百分比、單位及文字邊界。
        if unicodedata.category(token[0])[0] in "LMNS" or token in ("%", "/", "-", "−"):
            values.append(token)
    return values, numbers


def _prepare(text):
    text = unicodedata.normalize("NFKC", text).casefold().translate(
        str.maketrans({"’": "'", "٫": ".", "٬": ",", "−": "-"})
    )
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in text)


def compare_sources(a: str, b: str) -> tuple[str, str]:
    """僅回報明確表記一致或需要覆核，不為其中任一份判定正誤。"""
    a, b = _prepare(a), _prepare(b)
    left, nums_a = _tokens(a)
    right, nums_b = _tokens(b)
    if left and left == right:
        return "agree", ""
    # 不含假名的中文轉錄才比較繁簡。一次轉換兩份，避免字形差異成為字幕警示。
    if re.search("[\u3400-\u9fff]", a) and re.search("[\u3400-\u9fff]", b) and not re.search("[ぁ-ヿ]", a + b):
        pair = " ".join(a.split()) + "\n" + " ".join(b.split())
        try:
            _, simplified = script_variants(pair)
            original_left, original_right = left, right
            a, b = simplified.split("\n")
            left, nums_a = _tokens(a)
            right, nums_b = _tokens(b)
            # 兩種繁體字可能簡化為同一字（如乾、幹）。至少一方原文須已是簡化結果。
            if left and left == right and (left == original_left or right == original_right):
                return "agree", ""
        except (RuntimeError, ValueError):
            pass  # 字形轉換失敗時保留兩份原文的分歧。
    differences = []
    if nums_a != nums_b:
        differences.append("數字表記")
    if len(NEGATION.findall(a)) != len(NEGATION.findall(b)):
        differences.append("否定用語")
    return "different", "請核對" + ("、".join(differences) if differences else "兩份原文")
