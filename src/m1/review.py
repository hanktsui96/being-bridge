"""本機自動校對。重聽與第二個模型須互相印證，外文詞也可核對同句停頓時的讀法。"""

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
NEGATION = re.compile(r"\b(?:no|not|never|cannot|[a-z]+n't)\b|唔|冇|不|没|沒|勿|莫|(?<!分)[別别](?!人|的|名|處|处)|"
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


def mixed_word(text):
    """限單一外文片段，兩側是漢字、數字或標點，忽略大小寫與詞內空白。"""
    folded = "".join(_prepare(text).split())
    if not re.search(r"[\u3400-\u9fff]", folded):
        return None
    return re.fullmatch(r"([^a-z]*)([a-z]{2,})([^a-z]*)", folded)


def confirms_name(first, other, candidate):
    """重聽與複核須獨立辨識到同一外文，且只允許緊鄰它的單個誤聽字消失。"""
    result = mixed_word(candidate)
    if not result or result[2] != other[2] or result[3] != first[3]:
        return False
    if not other[2].endswith(first[2]) or len(other[2]) < len(first[2]) + 2:
        return False
    # 不得刪除中文數字或否定。英文新增內容也不能引入否定或數量詞。
    removed = first[1][len(result[1]):]
    if not first[1].startswith(result[1]) or not re.fullmatch(r"[\u3400-\u9fff]?", removed):
        return False
    if removed and (removed in "零〇一二兩两三四五六七八九十百千萬万億亿無无未非否" or NEGATION.search(removed)):
        return False
    prefix = other[2][:-len(first[2])]
    blocked = set(EN_NUMBERS) | set(TENS) | {"no", "not", "never", "cannot", "hundred", "thousand", "million"}
    return not any(word in prefix for word in blocked)


def paused_name(text):
    """只記同一句停頓前，已有清楚詞界的兩個外文詞。"""
    return re.fullmatch(r"([^A-Za-z]*[\u3400-\u9fff])( *[A-Za-z]{2,} +)([A-Za-z]{2,})[。！？.!?…]*", text.strip())


def restore_name(text, earlier, other):
    """主模型停頓前已聽完整，續句後卻少了詞首。所有其他文字須通過原來的逐字檢查。"""
    tail = re.fullmatch(r"([^A-Za-z]*)([A-Za-z]{2,})([，。！？,;；!?][^A-Za-z]+)", text)
    if not tail or not tail[1].startswith(earlier[1]) or tail[2].casefold() != earlier[3].casefold():
        return None
    # 只恢復停頓時聽到的詞首。保留後半句，第二模型的文字不會寫回原文。
    candidate = earlier[1] + earlier[2] + tail[2] + tail[3]
    first = mixed_word(text)
    if first and confirms_name(first, other, candidate):
        return candidate
    return None


def compare_sources(a: str, b: str) -> tuple[str, str]:
    """分辨等值表記與實質分歧，分類只用於決定重聽及測試。"""
    a, b = _prepare(a), _prepare(b)
    left, nums_a = _tokens(a)
    right, nums_b = _tokens(b)
    if left and left == right:
        return "agree", ""
    # 不含假名的中文轉錄才比較繁簡。一次轉換兩份，避免因字形不同而重聽。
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
    # 獨立讀出的房號和金額未必帶量詞。保留分歧，不猜測數值。
    han = r"[零〇一二兩两三四五六七八九十百千萬万億亿]{2,}|[零〇一二兩两三四五六七八九十](?=[號号樓楼歲岁塊块])"
    if nums_a != nums_b or re.findall(han, a) != re.findall(han, b):
        differences.append("數字表記")
    if len(NEGATION.findall(a)) != len(NEGATION.findall(b)):
        differences.append("否定用語")
    # 混語中常有英文字母的產品名。不能單憑其中一份改寫定稿。
    if re.search(r"[\u3400-\u9fff]", a + b):
        names = r"[a-z][a-z0-9-]{1,}"
        if "".join(re.findall(names, a)) != "".join(re.findall(names, b)):
            differences.append("外文專名")
    return "different", "、".join(differences) or "原文"


def single_foreign_word(text):
    """僅限中英混語中的一個外文單字。保留其他文字、數字與標點的原貌。"""
    match = re.fullmatch(r"([^A-Za-z]*)([A-Za-z]{4,})([^A-Za-z]*)", text)
    if not match or not re.search(r"[\u3400-\u9fff]", text):
        return None
    word = match[2].casefold()
    if (word in EN_NUMBERS or word in TENS or NEGATION.search(word)
            or word in {"none", "nothing", "minus", "hundred", "thousand", "million", "billion"}):
        return None
    if re.search(r"[\d'’\-]$", match[1]) or re.match(r"[\d'’\-]", match[3]):
        return None
    return match[1], word, match[3]


def possible_ending(text, alternate):
    """這一組分歧是否有必要準備獨立粵語複核。"""
    return (not re.search("[a-z]", _prepare(alternate)) and re.search(r"[\u3400-\u9fff]", alternate)
            and single_foreign_word(text) is not None)


def mixed_ending(text, alternate, retry):
    """首次複核漏掉外文，主模型完整重聽只改了一個詞尾字母。"""
    if not possible_ending(text, alternate):
        return False
    a, b = single_foreign_word(text), single_foreign_word(retry)
    if not a or not b or a[0] != b[0] or a[2] != b[2]:
        return False
    shorter, longer = sorted((a[1], b[1]), key=len)
    return longer[:-1] == shorter


def resolve_source(text, alternate, replay, earlier=None, confirm_ending=None):
    """兩份結果相符即定稿。分歧時只接納整句印證或局部專名印證。"""
    if compare_sources(text, alternate)[0] == "agree":
        return text, "agree"
    first, second = mixed_word(text), mixed_word(alternate)
    missing_name = (first and second and second[2].endswith(first[2])
                    and len(second[2]) >= len(first[2]) + 2)
    restored = restore_name(text, earlier, second) if missing_name and earlier else None
    # 一般分歧先重聽一次。數字或單字的落差也必須由重聽支持整句。
    # 漏掉外文詞首時保留額外幾次短偏移，讓中英切換的音節跨過分析窗邊緣。
    # 混語先試相距較遠的對齊方式，避免有限的重聽時間都花在相鄰位置。
    for ms in ((50, 20, 65, 30) if missing_name else (20, 40)):
        candidate = replay(ms)
        if candidate is None:
            break
        # 完整重聽也須能核出完全相同的修正，避免前半句的結果改寫後來的數字或否定。
        if restored and restore_name(candidate, earlier, second) == restored:
            return restored, "corrected"
        if not candidate.strip() or compare_sources(text, candidate)[0] == "agree":
            if missing_name:
                continue
            break
        if missing_name and confirms_name(first, second, candidate):
            return candidate, "corrected"
        if compare_sources(candidate, alternate)[0] == "agree":
            return candidate, "corrected"
        if confirm_ending and mixed_ending(text, alternate, candidate):
            if confirm_ending(candidate):
                return candidate, "corrected"
            # 粵語模型不支持這個修正時，保留原稿，不為同一分歧再次要求複核。
            break
    return text, "retained"
