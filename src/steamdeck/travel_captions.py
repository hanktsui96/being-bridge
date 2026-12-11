"""兩列一起換句，前一句從完整顯示後開始計算閱讀時間。"""
from collections import OrderedDict
import re
import unicodedata


WORD = re.compile(r"\s*[0-9A-Za-zÀ-ɏ]+(?:['’\-][0-9A-Za-zÀ-ɏ]+)*\s*|\s*\S\s*|\s+")


def reveal(visible, text, final):
    if not text.startswith(visible):
        return text if final else visible
    end = len(visible)
    for _ in range(3 if len(text) - end > 56 else 1):
        match = WORD.match(text, end)
        if not match:
            break
        end = match.end()
        while end < len(text) and unicodedata.category(text[end]).startswith("M"):
            end += 1
    return text[:end]


def reading_seconds(text, language):
    if language in ("en", "es", "fr"):
        count = sum(any(c.isalnum() for c in word) for word in WORD.findall(text))
        estimate = .45 + count * .25
    else:
        estimate = .45 + sum(c.isalnum() for c in text) * .12
    return max(2.2, min(4.5, estimate))


class CaptionFlow:
    def __init__(self):
        self.pending = OrderedDict()
        self.current = self.previous = None
        self.lines = ("", "")
        self.direction = ("", "")
        self.hold_until = None

    def submit(self, key, event):
        entry = (key, event)
        if self.current and self.current[0] == key:
            self.current = entry
        else:
            self.pending[key] = entry

    def discard(self, key):
        self.pending.pop(key, None)
        if self.current and self.current[0] == key:
            self.current, self.lines, self.direction = self.previous or (None, ("", ""), ("", ""))
            self.hold_until = 0

    def abandon_drafts(self):
        for key, (_, item) in list(self.pending.items()):
            if not item.get("final"):
                self.discard(key)
        if self.current and not self.current[1].get("final"):
            self.discard(self.current[0])

    def tick(self, now):
        if self.pending and (self.current is None or self.hold_until is not None and now >= self.hold_until):
            _, event = next(iter(self.pending.values()))
            if self.current is None or event["text"] or event.get("final"):
                _, self.current = self.pending.popitem(last=False)
                self.lines = ("", "")
                self.direction = ("", "")
                self.hold_until = None
        if self.current is None:
            return
        _, event = self.current
        direction = event["source"], event["target"]
        final = bool(event.get("final"))
        original, translated = event["original"], event["text"]
        if any(self.lines) and not final:
            # 暫譯改寫或改判方向時，保留畫面上原本配對的兩列，等定稿再一起換。
            if direction != self.direction or not translated.startswith(self.lines[1]) or not original.startswith(self.lines[0]):
                return
        self.direction = direction
        self.lines = (reveal(self.lines[0], original, final), reveal(self.lines[1], translated, final))
        if final and self.hold_until is None and self.lines == (original, translated):
            self.hold_until = now + reading_seconds(translated, direction[1])
            self.previous = self.current, self.lines, self.direction
