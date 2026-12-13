"""在原句還沒說完時，挑選已有上下文佐證的片語。只保留當前片段的兩次判斷。"""
import re
import unicodedata

from sentences import needs_continuation, split_tail


# 模型常在每個音訊切面自動補句號。不把這個句號視為說話人已說完。
_END = " \t\r\n,.!?;:，。！？；：、…"
# 泰、寮、緬、高棉等文字常連寫，聲調符號也會改變詞義。不可忽略附標或從詞中間截斷。
_CONTINUOUS = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff]")
_UNIT = re.compile(_CONTINUOUS.pattern + r"|[A-Za-zÀ-ÿ]+(?:['’\-][A-Za-zÀ-ÿ]+)*|\d+(?:[.:,]\d+)*|[^\W_]", re.UNICODE)
_BREAK = re.compile(r"[,;:，；：。！？]|[.?!](?=\s)|\s+(?=and |but |because |so |before |after |while |when )", re.I)
_WEAK = re.compile(r"\b(?:a|an|the|by|for|at|from|of|on|to|in|with|as|than|that|and|or|but|"
                   r"if|so|then|when|because|while|before|after|which|who|not|no|don't|"
                   r"didn't|isn't|wasn't|can't|won't|do|does|did|has|have|had|would|could|"
                   r"will|should|can|may|must|we|he|she|they|you|i|my|our|your|their|sorry|said|say|saying|means|meant|new|next|last|more|less|how|why|what|where|when|whose|whether|until)$", re.I)
_OPEN = re.compile(r"(?:是|的|嘅|我哋|你哋|同埋|就|但|跟|和|及|而|也|很|要|先|在|到|把|讓|让|還|还|將|将|不|沒|没|唔|冇|不是|唔係|唔系|個|个|一個|一个|的話|的话|都|才|說|说|之前的|之後的|給|给|為|为|首先|等|接下來|接下来|是不是|識唔識|识唔识|教|就會|就会|於|于|與|与|再|則|则|才會|才会|的時候|的时候)$")
_RISK = re.compile(r"\d|[零一二兩两三四五六七八九十百千萬万億亿]|不|沒|没|唔|冇|別|别|"
                   r"\b(?:no|not|never|none|zero|one|two|three|four|five|six|seven|eight|nine|ten|"
                   r"\w+teen|\w+ty|hundred|thousand|million|sorry|instead|except)\b|n['’]t\b", re.I)


def clean(text):
    return text.rstrip(_END)


def units(text):
    return [m.group().casefold().replace("’", "'") for m in _UNIT.finditer(text)]


def extends(prior, current):
    """字詞順序不可改動。標點不作為已經說完的證據。"""
    first, second = units(prior), units(current)
    return bool(first) and first == second[:len(first)]


def carries_meaning(text, language, boundary=False):
    words = units(text)
    if not words:
        return False
    if language == "en" or text.isascii():
        if len(words) < 3 or _WEAK.search(text):
            return False
    elif len(words) < (5 if boundary else 8) or _OPEN.search(text):
        return False
    elif not boundary and re.search(r"[把被將将][^，。！？]{0,6}$", text):
        return False
    # 混語詞的詞尾、含義或專名常需要後面幾個字才能確定。
    if language in ("yue", "zh", "cmn", "auto") and re.search(r"[\u3400-\u9fff]", text):
        if re.search(r"[a-zA-Z][^a-zA-Z]{0,2}$", text):
            return False
    tail = split_tail(text)[-1]
    return not needs_continuation(tail, language)


def readable_pair(source, trad, simp, previous=None):
    """短語一次呈現。若中文需要倒裝，等完整複核再原位改一次。"""
    if not all((source, trad, simp)):
        return False
    for translation in (trad, simp):
        if len(units(translation)) < 3 or _OPEN.search(translation):
            return False
    if not previous:
        return True
    old, zh, cn = previous
    return (source.startswith(old) and trad.startswith(zh) and simp.startswith(cn)
            and len(trad) >= len(zh) + 2 and len(simp) >= len(cn) + 2)


class StableSpeech:
    def __init__(self):
        self.key = self.last = self.sent = None

    def observe(self, meta, near_end):
        key = (meta["id"], meta["language"])
        text = unicodedata.normalize("NFC", meta["source"]).strip()
        if key != self.key:
            self.key, self.last, self.sent = key, None, None
        previous, self.last = self.last, (text, meta["end_s"])
        if not previous or previous[1] >= meta["end_s"]:
            return None
        # 兩份含有不同長度語音的辨識結果，僅保留共同的詞。不能切在單詞中間。
        last = units(previous[0])
        matches = list(_UNIT.finditer(text))
        end = 0
        for token, match in zip(last, matches):
            if token != match.group().casefold().replace("’", "'"):
                break
            end = match.end()
        if not end:
            return None
        # 有些模型在停頓時多聽見幾個字。數字、否定和混語專名不能只出現一次就上屏。
        common = text[:end]
        whole = clean(text)
        options = []
        def supported(phrase):
            extra = phrase[end:]
            if not extra:
                return True
            if len(units(common)) < 2 or len(units(extra)) > 3 or _RISK.search(extra):
                return False
            # 新增的混語或可能的專名等下次語音再確認。
            foreign = r"[A-Z]" if meta["language"] == "en" else r"[a-zA-Z]"
            return not re.search(foreign, extra)

        continuous = _CONTINUOUS.search(text)
        if continuous:
            # 有後文、且中間有可辨識的界線才預覽。模型自動補上的尾標點不足以確認。
            for gap in reversed(list(re.finditer(r"\s+", whole))):
                if gap.start() <= end:
                    options.append((clean(whole[:gap.start()]), True))
        if not continuous and near_end and supported(whole):
            options.append((whole, True))
        # 優先取語意邊界前完整的部分，不能在半個小數或時間中間拆開。
        for boundary in reversed(list(_BREAK.finditer(whole))):
            k = boundary.start()
            if not supported(whole[:k]) or (k and whole[k-1].isdigit() and whole[k+1:k+2].isdigit()):
                continue
            options.append((clean(whole[:k]), True))
        if not self.sent or len(units(common)) - len(units(self.sent)) >= 6:
            options.append((common, False))
            weak = _WEAK.search(common)
            if weak:
                options.append((clean(common[:weak.start()]), False))
        for piece, boundary in options:
            if continuous and (not boundary or len(piece) > end or len(piece) >= len(whole)):
                continue
            if not carries_meaning(piece, meta["language"], boundary):
                continue
            rest = text[len(piece):].lstrip()
            if re.match(r"^[,.;，。]?\s*(?:sorry|I mean|rather|更正|抱歉)", rest, re.I):
                continue
            if not boundary:
                if re.match(r"^(?:at|of|with|the|a|an)\b", rest, re.I) or _RISK.match(rest):
                    continue
                # 從句、條件和長修飾語常需要中文倒裝，避免直接拼出倒轉的語序。
                if re.search(r"\b(?:before|after|while|because|when)\b", piece, re.I):
                    continue
                parts = list(_BREAK.finditer(piece))
                if parts and len(units(piece[parts[-1].end():])) < 2:
                    continue
            if self.sent:
                if not boundary and _BREAK.search(piece):
                    continue
                if not extends(self.sent, piece):
                    continue
                if len(units(piece)) - len(units(self.sent)) < (4 if piece.isascii() else 6):
                    continue
            self.sent = piece
            return piece
        return None
