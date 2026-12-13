"""讀取 run_m1.py --report 的本機測試報告。全段計分，不排除未配對的原文。"""
import argparse
import json
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m1"))
from review import _prepare, _tokens
from chinese import script_variants


def normalize(text):
    text = _prepare(text)
    if re.search(r"[\u3400-\u9fff]", text) and not re.search(r"[ぁ-ヿ]", text):
        text = script_variants(text)[1]
    return "".join(_tokens(text)[0])


def edit_distance(reference, source):
    previous = list(range(len(source) + 1))
    for i, a in enumerate(reference, 1):
        row = [i]
        for j, b in enumerate(source, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (a != b)))
        previous = row
    return previous[-1]


def score(records):
    refs, windows, originals, versions = {}, [], [], {}
    complete = False
    for record in records:
        kind, data = record["kind"], record["data"]
        if kind == "conditions":
            refs = {item["name"]: item["reference"] for item in data["fixtures"]}
        elif kind == "fixture":
            windows.append(data)
        elif kind == "pipeline" and data.get("event") == "caption":
            if data["phase"] in ("draft", "original") and data.get("source"):
                history = versions.setdefault(data["id"], [])
                if not history or history[-1][1] != data["source"]:
                    history.append((data["time_s"], data["source"]))
            if data["phase"] == "original":
                originals.append(data["source"])
        elif kind == "result":
            complete = data["expected"] == len(windows)
    if not complete or not windows:
        raise ValueError("測試紀錄尚未完成或缺少參考時間窗")
    reference = "".join(normalize(refs[w["case"]]) for w in windows)
    if not reference:
        raise ValueError("參考文字不可為空")
    errors = edit_distance(reference, "".join(normalize(s) for s in originals))
    # 舊報告沒有首份原文時間，直接按事件重算。跨句無法配對時不拿其他句的速度代替。
    onset, stable = [], []
    for window in windows:
        ids = [s["id"] for s in window["segments"]]
        times = [versions[i][0][0] for i in ids if i in versions]
        if times:
            onset.append(min(times) - window["start_s"])
        # 首個字出現很早，讀者仍可能要等很久才看到後文。另計開頭四字與參考一致且不再改寫的時間。
        prefix = normalize(refs[window["case"]])[:4]
        if len(ids) != 1 or len(prefix) < 4:
            continue
        since = None
        for at, text in reversed(versions.get(ids[0], [])):
            if not normalize(text).startswith(prefix):
                break
            since = at
        if since is not None:
            stable.append(since - window["start_s"])
    return dict(expected=len(windows), originals=len(originals), reference_chars=len(reference),
                edits=errors, error_percent=round(100 * errors / len(reference), 2),
                first_source_count=len(onset),
                first_source_median_s=round(statistics.median(onset), 3) if onset else None,
                stable_prefix4_count=len(stable),
                stable_prefix4_median_s=round(statistics.median(stable), 3) if stable else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    for path in parser.parse_args().reports:
        with path.open() as report:
            print(json.dumps(dict(report=path.name, **score(map(json.loads, report))), ensure_ascii=False))
