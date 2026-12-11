"""從已核對的 McBopomofo 字詞資料產生台灣國語讀音表。"""
import argparse
from collections import defaultdict
import gzip
import hashlib
from pathlib import Path
import re
import shutil

DIGESTS = {
    "BPMFBase.txt": "0acea11158afb2d4bf6e81729b427c3807c377c9656f6438221ac510ccae29bd",
    "BPMFMappings.txt": "0972cc95cce2fe50fb933a304305203def87e09361f0f7b9b23195cda7801a78",
    "LICENSE.txt": "72ed32193b0c629def66df63791b2fb125946b593a3251380e6b949488f47b72",
}


def build(source, output):
    for name, digest in DIGESTS.items():
        if hashlib.sha256((source / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} 與指定版本不符")
    syllables, words = {}, defaultdict(set)
    for line in (source / "BPMFBase.txt").read_text().splitlines():
        char, bpmf, roman, *_ = line.split()
        roman = roman.lower().replace("ü", "v")
        if not re.fullmatch(r"[a-z]+[2-5]?", roman):
            continue
        if not roman[-1].isdigit():
            roman += "1"
        syllables[bpmf] = roman
        if char.isalpha() and ord(char[0]) >= 0x3400:
            words[char].add(roman)
    for line in (source / "BPMFMappings.txt").read_text().splitlines():
        word, *reading = line.split()
        if len(word) == len(reading) and reading and all(s in syllables for s in reading):
            words[word].add(" ".join(syllables[s] for s in reading))
    # 多音字詞留給句中更長的詞條或系統語音辭典判讀。
    entries = [word + "\t" + next(iter(readings)) for word, readings in sorted(words.items())
               if len(readings) == 1]
    output.mkdir(parents=True, exist_ok=True)
    (output / "tw-pinyin.tsv.gz").write_bytes(gzip.compress(("\n".join(entries) + "\n").encode(), mtime=0))
    shutil.copyfile(source / "LICENSE.txt", output / "McBopomofo-LICENSE.txt")
    print(len(entries), "entries")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.source, args.output)
