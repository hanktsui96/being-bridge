"""整句字幕。只接收已複核的原文，在翻譯前接合相鄰的未完語句。"""
import re

# 分句器已經等過一次停頓。沒有後續語音時不一直扣住最後半句。
WAIT_S = 1.6
MAX_GAP_S = 1.6
MAX_PARTS = 3
MAX_TEXT = 480
# 只在明確句界後拆出未完成的尾句。保留小數、縮寫、引號與完整句的標點。
_BOUNDARY = re.compile(r'(?<=[。！？])\s*|(?<=[.!?])\s+')
_ABBR = re.compile(r'(?:\b(?:mr|mrs|ms|dr|prof|sr|jr|st|vs|e\.g|i\.e)|\b[A-Z])\.$', re.I)
_CJK = re.compile(r'[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]')
_CONNECTOR = re.compile(
    r"\b(?:and|or|but|because|unless|although|whether|whose|which|whereas|until|"
    r"including|especially|instead of|such as|in order to|for example|"
    r"the|an|a|to|of|with|without|about|during|into|through|"
    r"going to|there is|there are|have been|has been|will be|would be|"
    r"should be|could be|might be|if|then|will|would|should|could|might)$", re.I)
_COPULA = re.compile(r"\b(?:am|is|are|was|were|isn't|aren't|wasn't|weren't)$", re.I)
_COMPLETE_REPLY = re.compile(r"\b(?:it|he|she|you|i|we|they|that|this|mine|yours|there|here|who|what|where|how)$", re.I)
_CHINESE_OPEN = re.compile(
    r'(?:因為|因为|雖然|虽然|如果|除非|所以|但是|而是|換句話說|换句话说|'
    r'即係|就係|意思係|意思是|的是|原因是|問題是|问题是|重點是|重点是|例如|包括)$')


def split_tail(text):
    """回傳完整前文和最後一句。只有尾句可能需要等後文。"""
    last = 0
    for match in _BOUNDARY.finditer(text):
        end = match.end()
        if end == len(text) or _ABBR.search(text[:match.start()]):
            continue
        last = end
    return text[:last].rstrip(), text[last:].strip()


def needs_continuation(tail, language, hard_cut=False):
    if not tail or tail.endswith(('?', '？', '!', '！', '”', '"', '」', '』')):
        return False
    if tail.endswith((',', '，', ':', '：', '、', '—', '…', '...', ';', '；')):
        return True
    stem = tail.rstrip('.。').rstrip()
    if _CHINESE_OPEN.search(stem):
        return True
    if language in ('en', 'auto', '') and re.search(r'[a-zA-Z]', stem):
        words = stem.casefold().replace('’', "'")
        if (_CONNECTOR.search(words) and ' ' in words and not stem.endswith(' A')
                and not re.fullmatch(r"(?:yes,? |no,? )?(?:i|we|you|he|she|it|they|there) (?:will|would|should|could|might|have been|has been|is|are)", words)):
            return True
        copula = _COPULA.search(words)
        if copula and not _COMPLETE_REPLY.search(words[:copula.start()].strip()):
            return True
        if re.search(r"\b(?:said|says|say|think|means?|believe|know|explained|understand) that$", words):
            return True
    # 沒有標點的語言不能僅因缺少句號就無限等待。只對切到發聲中的片段額外等待。
    return hard_cut and not tail.endswith(('。', '.'))


def repair_breaks(text, language):
    """語音模型偶爾在同一段的連接詞後補句號，先把這類誤切合回去。"""
    output = []
    offset = 0
    merge = False
    for match in _BOUNDARY.finditer(text):
        if match.end() == len(text) or _ABBR.search(text[offset:match.start()]):
            continue
        part = text[offset:match.start()]
        if merge:
            output[-1] = join_spoken(output[-1], part)
        else:
            output.append(part)
        merge = part.endswith(('.', '。')) and needs_continuation(part, language)
        if not merge:
            output.append(match.group())
        offset = match.end()
    if merge:
        output[-1] = join_spoken(output[-1], text[offset:])
    else:
        output.append(text[offset:])
    return ''.join(output)


def join_spoken(first, second):
    """去掉自動補在半句末端的句號，保留數字、否定、語序和所有說出的字。"""
    left = first.rstrip().rstrip('。.…').rstrip()
    right = second.lstrip()
    if not left or not right:
        return left or right
    no_space = (_CJK.search(left[-1]) or _CJK.search(right[0]) or
                left[-1] in '，、：' or right[0] in ',.?!，。？！')
    return left + ('' if no_space else ' ') + right


class SentenceBuffer:
    """單一辨識執行緒擁有。等待只發生在未完尾句，已完成前文可先翻譯。"""
    def __init__(self):
        self.pending = None
        self.deadline = None

    def _adjacent(self, number, start_s):
        return (number == self.pending['segment_ids'][-1] + 1 and
                -.25 <= start_s - self.pending['end_s'] <= MAX_GAP_S)

    def heard(self, item, now):
        # 只用後句的時間識別是否仍在說話。草稿文字絕不進入接句或翻譯。
        if self.pending and item.draft:
            if not self._adjacent(item.id, item.start_s):
                return self.flush()
            self.deadline = now + WAIT_S
        return []

    def flush(self):
        if not self.pending:
            return []
        item = self.pending
        self.pending = self.deadline = None
        return [dict(item, source=item['source'].rstrip('.。…，,、；;:：— ').rstrip() + '…')]

    def feed(self, meta, now, hard_cut=False):
        # start_s/end_s 表示所用音訊範圍。拆出的尾句沿用原段時間，不假造詞級時間。
        source = repair_breaks(meta['source'].strip(), meta['language'])
        current = dict(meta, source=source, segment_ids=[meta['id']])
        done = []
        if self.pending:
            prior = self.pending
            if (self._adjacent(meta['id'], meta['start_s']) and
                    prior['language'] == meta['language'] and
                    len(prior['source']) + len(meta['source']) <= MAX_TEXT):
                current.update(source=join_spoken(prior['source'], current['source']),
                               start_s=prior['start_s'],
                               segment_ids=prior['segment_ids'] + current['segment_ids'])
                self.pending = self.deadline = None
            else:
                done.extend(self.flush())
        prefix, tail = split_tail(current['source'])
        if len(tail) <= MAX_TEXT and needs_continuation(tail, current['language'], hard_cut):
            if prefix:
                done.append(dict(current, source=prefix))
                current = dict(current, start_s=meta['start_s'], segment_ids=[meta['id']])
            self.pending = dict(current, source=tail)
            self.deadline = now + WAIT_S
            if len(current['segment_ids']) >= MAX_PARTS:
                done.extend(self.flush())
        else:
            done.append(current)
        return done
