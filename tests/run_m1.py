"""本機字幕驗收。預設按原速直接讀檔，只有 --playback 會啟動播放器與系統音訊擷取。"""
import argparse
from array import array
from collections import Counter
from datetime import datetime
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import select
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave

from work_dir import prepared_work_dir


ROOT = Path(__file__).resolve().parents[1]
RATE, SLOT, LEAD = 16000, 12, 2
CASES = [
    ["english", "Daniel", "The train leaves at seven, not eleven."],
    ["cantonese", "Sinji", "阿明話聽日七點開會，唔係九點。"],
    ["mixed", "Sinji", "我哋七點開 Zoom meeting，唔好遲到。"],
    ["mandarin", "Meijia", "明天七點開會，不是九點。"],
    ["japanese", "Kyoko", "会議は七時です。九時ではありません。"],
    ["korean", "Yuna", "회의는 일곱 시에 시작합니다. 아홉 시가 아닙니다."],
    ["thai", "Kanya", "ประชุมตอนเจ็ดโมง ไม่ใช่เก้าโมง"],
]


def add_music(pcm, sample_rate, music_db=20):
    """固定旋律，整段均方根比含停頓的測句低 music_db 分貝。測試不依賴外部音源。"""
    notes = (261.63, 329.63, 392., 523.25, 493.88, 392., 329.63, 293.66)
    phases = [0., 0., 0.]
    harmonies = [(2 * math.pi * 2 ** (n / 12) / sample_rate, gain)
                 for n, gain in ((0, .4), (4, .2), (7, .12))]
    bed = array("d")
    for i in range(len(pcm)):
        seconds = i / sample_rate
        frequency = notes[int(seconds / .45) % len(notes)]
        value = 0.
        for k, (step, gain) in enumerate(harmonies):
            phases[k] += step * frequency
            value += gain * (math.sin(phases[k]) + .15 * math.sin(2 * phases[k]))
        bed.append(value * (.7 + .3 * math.cos(2 * math.pi * seconds / .45)))
    scale = 10 ** (-music_db / 20) * math.sqrt(sum(x*x for x in pcm) / sum(x*x for x in bed))
    return array("h", (max(-32768, min(32767, round(a + scale*b))) for a, b in zip(pcm, bed)))


def timeline(work, soak, regenerate, dense, music=False, gap=.9, music_db=20):
    fixtures = work / "fixtures"
    fixtures.mkdir(exist_ok=True)
    reference_list = fixtures / "references.json"
    if reference_list.exists() and json.loads(reference_list.read_text()) != CASES:
        raise ValueError("現有 references.json 與本測試的七句參考不符")
    if not reference_list.exists():
        reference_list.write_text(json.dumps(CASES, ensure_ascii=False, indent=2))
    clip = work / "tmp" / ("m1-soak-cycle.wav" if soak else "m1-quick.wav")
    plan = []
    with wave.open(str(clip), "wb") as target:
        target.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        for name, voice, reference in CASES:
            path = fixtures / (name + ".wav")
            if regenerate or not path.is_file():
                with tempfile.TemporaryDirectory(dir=work / "tmp") as staging:
                    new_wav = Path(staging) / path.name
                    subprocess.run(["/usr/bin/say", "-v", voice, "-r", "158", "--file-format=WAVE",
                                    "--data-format=LEI16@16000", "-o", new_wav, reference], check=True, timeout=60)
                    new_wav.replace(path)
            with wave.open(str(path), "rb") as src:
                if (src.getnchannels(), src.getsampwidth(), src.getframerate()) != (1, 2, RATE):
                    raise ValueError(f"{name} WAV 須為 16 kHz 單聲道 PCM16")
                pcm = src.readframes(src.getnframes())
            samples = array("h", pcm)
            audible = [i for i, sample in enumerate(samples) if abs(sample) >= 64]
            if not audible or len(samples) >= (SLOT - LEAD - 1) * RATE:
                raise ValueError(f"{name} 無可量測訊號或太長")
            first_frame = target.getnframes()
            lead_frames = LEAD * RATE
            if dense and plan:
                # 計入原 WAV 的起訖靜音，由上一句可聞尾端算到下一句可聞開端。
                desired = round((plan[-1]["end"] + gap) * RATE)
                lead_frames = desired - first_frame - audible[0]
                if lead_frames < 0:
                    raise ValueError(f"{name} 原有的頭尾靜音已超過指定句距")
            start_frame = first_frame + lead_frames
            plan.append(dict(name=name, voice=voice, reference=reference,
                             pcm_sha256=hashlib.sha256(pcm).hexdigest(),
                             onset=(start_frame + audible[0]) / RATE, end=(start_frame + audible[-1] + 1) / RATE))
            target.writeframes(bytes(lead_frames * 2) + pcm)
            if not dense:
                target.writeframes(bytes((SLOT - LEAD) * RATE * 2 - len(pcm)))
        if not soak:
            target.writeframes(bytes(40 * RATE * 2))  # 即使辨識結束較慢，也不重播首句。
    if music:
        with wave.open(str(clip), "rb") as src:
            samples = array("h", src.readframes(math.ceil((plan[-1]["end"] + 2) * RATE)))
            mixed = add_music(samples, RATE, music_db)
        clip = work / "tmp" / "m1-quick-music.wav"
        with wave.open(str(clip), "wb") as output:
            output.setparams((1, 2, RATE, 0, "NONE", "NONE"))
            output.writeframes(mixed.tobytes() + bytes(40 * RATE * 2))
    return clip, plan


def player_command(player, command=None):
    if command:
        player.stdin.write(command + "\n")
        player.stdin.flush()
    if not select.select([player.stdout], [], [], 6)[0]:
        raise RuntimeError(f"播放器未回應 {command or '啟動'}")
    line = player.stdout.readline()
    if not line.startswith("STATE " + command + " " if command else "READY "):
        raise RuntimeError(f"播放器回應異常 {line.strip()}")


def read_events(pipe, channel, events):
    try:
        for line in pipe:
            events.put((time.monotonic(), channel, line.rstrip()))
    finally:
        events.put((time.monotonic(), channel, None))


def process_tree_rss(pid):
    # 只保存此次字幕程序及其子程序合計；共用 Ollama 服務和 GPU 常駐量未包含。
    rows = subprocess.check_output(["/bin/ps", "-axo", "pid=,ppid=,rss="], text=True, timeout=5)
    procs = [tuple(map(int, row.split())) for row in rows.splitlines() if row.strip()]
    members = {pid}
    while True:
        children = {p for p, parent, _ in procs if parent in members}
        if children <= members:
            return sum(kib for p, _, kib in procs if p in members) / 1024
        members.update(children)


def assign(segments, windows):
    """用擷取流時間配對，保留分段、漏句、重複與未能配對的結果。"""
    unmatched = []
    for seg in sorted(segments.values(), key=lambda s: s["start_s"]):
        hits = [w for w in windows if seg["start_s"] < w["end_s"] + 0.25
                and seg["end_s"] > w["start_s"] - 0.25]
        if len(hits) == 1:
            hits[0]["segments"].append(seg)
        else:
            unmatched.append(seg["id"])
    return unmatched


def brief_stats(values):
    if not values:
        return None
    v = sorted(values)
    return dict(count=len(v), median=round(statistics.median(v), 3),
                p95=round(v[math.ceil(0.95 * len(v)) - 1], 3), max=round(v[-1], 3))


def review_cues(case, segments):
    """只標記本組參考句中的數字、否定與專名線索，供人工核對語意。"""
    translated = unicodedata.normalize("NFKC", " ".join(s.get("traditional") or "" for s in segments))
    def numeral(forms):
        digits = "0-9〇零一二兩三四五六七八九十百千萬億"
        return f"(?<![{digits}])(?:{forms})(?![{digits}])"
    cues = {"seven": numeral("七|0*7"), "negation": r"不|非|別|勿|唔|莫"}
    if case == "english":
        cues["eleven"] = numeral("十一|0*11")
    elif case == "mixed":
        cues["Zoom"] = r"(?<![a-z])zoom(?![a-z])"
    else:
        cues["nine"] = numeral("九|0*9")
    if case == "cantonese":
        cues["阿明"] = "阿明"
    missing = [label for label, pattern in cues.items() if not re.search(pattern, translated, re.IGNORECASE)]
    if not missing and case != "mixed":
        # 只驗這批已知例句，允許先否定再更正的說法。
        positive = cues["seven"]
        negative = cues["eleven" if case == "english" else "nine"]
        negation = "(?:" + cues["negation"] + ")"
        if not (re.search(positive + ".*?" + negation + ".*?" + negative, translated) or
                re.search(negation + ".*?" + negative + ".*?" + positive, translated)):
            missing.append("number_polarity")
    return missing


def experiment(work, soak, asr, seconds, clip, plan, record, verify, cue_check=review_cues, *, playback=False):
    """量測已知時間軸。直接讀檔與真機播放共用字幕流程、配對和計分。"""
    player = pipeline = None
    try:
        # 檔案探針按樣本數自行結束，額外 5 秒只用於防止輸入異常時久候。
        limit = seconds if playback else seconds + 5
        cmd = ["bash", ROOT / "scripts/run_m1.sh", "--json", "--asr", asr, "--seconds", str(limit)]
        if playback:
            player = subprocess.Popen([work / "m0_player", clip], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, text=True)
            player_command(player)
            player_command(player, "pause")
            cmd.extend(["--pid", str(player.pid), "--mute-source"])
        else:
            # 以檔案探針取代系統擷取。只把本測試程序的編號傳給它，從不搜尋其他程序。
            probe = Path(__file__).resolve().with_name("fixture_probe.py")
            if not probe.is_file() or not os.access(probe, os.X_OK):
                raise RuntimeError("測試檔案探針不可執行，未啟動播放或音訊擷取")
            cmd.extend(["--probe", str(probe), "--pid", str(os.getpid())])
        if verify:
            cmd.append("--verify")
        launched = time.monotonic()
        pipeline = subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.DEVNULL if playback else subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    start_new_session=True, text=True, errors="replace")
        events = queue.Queue()
        for pipe, channel in [(pipeline.stdout, "stdout"), (pipeline.stderr, "stderr")]:
            threading.Thread(target=read_events, args=(pipe, channel, events), daemon=True).start()
        ready = None
        paused = False
        closed = set()
        windows, rss, metrics = [], [], []
        segments, final_counts = {}, Counter()
        summary = None
        next_sample = 0
        while len(closed) < 2:
            now = time.monotonic()
            if now > (ready + seconds + 180 if ready is not None else launched + 180):
                raise TimeoutError("字幕流程未在等待期限內就緒或結束")
            if ready is not None:
                elapsed = now - ready
                if player is not None and elapsed >= seconds - 1 and not paused:
                    player_command(player, "pause")
                    paused = True
                if elapsed >= next_sample and pipeline.poll() is None:
                    rss_value = process_tree_rss(pipeline.pid)
                    if rss_value:
                        rss.append(rss_value)
                        record("memory", dict(time_s=round(elapsed, 3), tree_rss_mib=round(rss_value, 1)))
                    if int(next_sample) % 60 == 0:
                        print(f"real_seconds={elapsed:.1f} finals={sum(final_counts.values())} rss_mib={rss_value:.0f}",
                              flush=True)
                    next_sample += 10
            try:
                received, channel, line = events.get(timeout=0.25)
            except queue.Empty:
                continue
            if line is None:
                closed.add(channel)
                continue
            if channel == "stderr":
                record("diagnostic", dict(text=line))
                continue
            event = json.loads(line)
            kind = event["event"]
            record("pipeline", event)
            if kind == "ready":
                if ready is not None:
                    raise RuntimeError("同一測試工作階段重複收到 ready")
                ready = received - event.get("time_s", 0)
                if player is not None:
                    player_command(player, "restart")
                else:
                    pipeline.stdin.write(json.dumps(dict(path=str(clip), seconds=seconds)) + "\n")
                    pipeline.stdin.close()
                offset = time.monotonic() - ready
                record("playback_start" if playback else "file_start",
                       dict(offset_s=offset, model_load_s=received - launched))
                cycle_s = SLOT * len(plan)
                for cycle in range(math.ceil(seconds / cycle_s) if soak else 1):
                    for item in plan:
                        start = offset + cycle * cycle_s + item["onset"]
                        end = offset + cycle * cycle_s + item["end"]
                        if end < seconds - 1:
                            windows.append(dict(index=len(windows), case=item["name"], start_s=start,
                                                end_s=end, segments=[]))
            elif kind == "caption":
                phase, key = event["phase"], event["id"]
                seg = segments.setdefault(key, dict(id=key))
                seg.update({k: event[k] for k in ("start_s", "end_s", "source", "language", "recognizer")
                            if k in event})
                if phase in ("draft", "original"):
                    seg.setdefault(phase + "_at_s", event["time_s"])
                    if event.get("source") and "first_source_at_s" not in seg:
                        seg.update(first_source_at_s=event["time_s"], first_source=event["source"])
                trad = event.get("traditional") or ""
                if re.search(r"[\u3400-\u9fff\U00020000-\U0002fa1f]", trad) and "first_chinese_at_s" not in seg:
                    seg.update(first_chinese_at_s=event["time_s"], first_chinese_phase=phase,
                               first_chinese=trad)
                if phase == "final":
                    seg.update({k: event.get(k) for k in ("traditional", "simplified", "lag_s", "time_s")})
                    final_counts[key] += 1
                elif phase == "review":
                    seg["alternate"] = event.get("alternate")
                    seg["review"] = event.get("review")
                    seg["verifier"] = event.get("verifier")
            elif kind == "metrics":
                metrics.append(event)
            elif kind == "summary":
                summary = event
        code = pipeline.wait(timeout=10)
        wall = time.monotonic() - ready if ready is not None else 0
        if not windows or not summary:
            raise RuntimeError(f"未取得測試起點或總結，字幕程序退出 {code}")
        unassigned = assign(segments, windows)
        latencies = []
        missing = []
        cue_misses = Counter()
        timing_values = {}
        for w in windows:
            finals = [seg for seg in w["segments"] if final_counts[seg["id"]]]
            if not finals:
                missing.append(w["index"])
            else:
                lag = max(seg["time_s"] for seg in finals) - w["end_s"]
                latencies.append(lag)
                w["last_final_after_reference_end_s"] = round(lag, 3)
                w["missing_reference_cues"] = cue_check(w["case"], finals)
                if w["missing_reference_cues"]:
                    cue_misses[w["case"]] += 1
            # 每個場景可含數段。原文與中文分別量首次出字和最後定稿。
            marks = [("first_source", "first_source_at_s", min), ("first_chinese", "first_chinese_at_s", min),
                     ("last_confirmed_source", "original_at_s", max), ("last_final", "time_s", max)]
            for name, field, choose in marks:
                times = [seg[field] for seg in w["segments"] if field in seg]
                if times:
                    event_time = choose(times)
                    for point, base in (("onset", w["start_s"]), ("end", w["end_s"])):
                        key = f"{name}_from_{point}_s"
                        value = event_time - base
                        w[key] = round(value, 3)
                        timing_values.setdefault(key, []).append(value)
            record("fixture", w)
            if not soak:
                print(json.dumps({"case": w["case"], "segments": w["segments"]}, ensure_ascii=False), flush=True)
        duplicate = [key for key, count in final_counts.items() if count > 1]
        peaks = {k: max((m.get(k, 0) for m in metrics), default=None)
                 for k in ("asr_queue", "translation_queue", "review_queue", "dropped", "max_queue_lag_s")}
        third = max(1, len(latencies) // 3)
        result = dict(code=code, ready_to_exit_wall_s=round(wall, 2), expected=len(windows),
                      missing=missing, unmatched_ids=unassigned, repeated_final_ids=duplicate,
                      utterances_with_missing_reference_cues=dict(cue_misses),
                      reference_timing_s={key: brief_stats(values) for key, values in timing_values.items()},
                      final_latency_s=brief_stats(latencies), first_third_latency_s=brief_stats(latencies[:third]),
                      last_third_latency_s=brief_stats(latencies[-third:]), observed_metric_peaks=peaks,
                      tree_rss_mib=dict(first=rss[0], last=rss[-1], peak=max(rss)) if rss else None,
                      pipeline_summary=summary)
        record("result", result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        errors = sum(summary.get(k, 0) for k in ("dropped", "asr_errors", "translation_errors", "review_errors"))
        return int(bool(code or missing or unassigned or duplicate or errors or cue_misses or wall < seconds - 1))
    finally:
        if player is not None and player.poll() is None:
            try:
                player.communicate("quit\n", timeout=3)
            except subprocess.TimeoutExpired:
                player.kill()
                player.communicate()
        if pipeline is not None and pipeline.stdin is not None and not pipeline.stdin.closed:
            pipeline.stdin.close()
        if pipeline is not None and pipeline.poll() is None:
            os.killpg(pipeline.pid, signal.SIGTERM)
            try:
                pipeline.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(pipeline.pid, signal.SIGKILL)
                pipeline.wait()


def main():
    # 避免輸入縮寫時意外開啟播放器。
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = ap.add_mutually_exclusive_group(required=True)
    for mode in ("prepare", "quick", "soak"):
        modes.add_argument("--" + mode, action="store_true")
    ap.add_argument("--regenerate", action="store_true", help="使用已安裝的 say 聲音重建七句 WAV")
    ap.add_argument("--asr", choices=("auto", "qwen", "whisper"), default="qwen", help="主辨識後端")
    ap.add_argument("--playback", action="store_true",
                    help="啟動指定的測試播放器與 macOS 擷取，可能聽到測句。預設完全不播放")
    ap.add_argument("--dense", action="store_true", help="只用於 --quick；句間可聞靜音約 0.9 秒")
    ap.add_argument("--music", action="store_true", help="短測在語音下混入低 20 分貝的合成配樂")
    ap.add_argument("--gap", type=float, help="密集短測的可聞句距，預設 0.9 秒")
    ap.add_argument("--music-db", type=float, help="合成配樂比測句低多少分貝，預設 20")
    verify_mode = ap.add_mutually_exclusive_group()
    verify_mode.add_argument("--verify", action="store_true", help="啟用第二模型複核，含長測")
    verify_mode.add_argument("--no-verify", action="store_true", help="關閉第二模型複核，長測預設關閉")
    ap.add_argument("--report", action="store_true", help="在被 Git 忽略的 reports/ 保存本輪合成音字幕及量測事件")
    args = ap.parse_args()
    if args.playback and args.prepare:
        ap.error("--prepare 只建音檔，不能搭配 --playback")
    if args.regenerate and not args.prepare:
        ap.error("--regenerate 請搭配 --prepare")
    if args.music and not (args.quick and args.dense):
        ap.error("--music 請搭配 --quick --dense")
    if args.dense and not args.quick:
        ap.error("--dense 請搭配 --quick")
    if args.gap is not None and not (args.dense and 0 < args.gap < SLOT):
        ap.error("--gap 請搭配 --dense，且句距必須介於 0 和 12 秒之間")
    if args.music_db is not None and not (args.music and 0 <= args.music_db <= 100):
        ap.error("--music-db 請搭配 --music，且差值為 0 至 100 分貝")
    gap = .9 if args.gap is None else args.gap
    music_db = 20 if args.music_db is None else args.music_db
    try:
        work = prepared_work_dir(ROOT, "m1")
    except ValueError as exc:
        ap.error(str(exc))
    mode = "soak" if args.soak else "quick"
    # 延續長測的既有鎖名，短測使用不同來源與時間軸，可獨立啟動。
    mode_lock = "m1-validation.lock" if args.soak else "m1-quick-validation.lock"
    with (work / "tmp" / mode_lock).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (work / "tmp" / "m1-fixture-build.lock").open("a") as fixture_lock:
            fcntl.flock(fixture_lock, fcntl.LOCK_EX)
            clip, plan = timeline(work, args.soak, args.regenerate, args.dense, args.music, gap, music_db)
        if args.prepare:
            print(f"fixtures={len(plan)} timeline={clip}")
            return 0
        if not (ROOT / "scripts/run_m1.sh").is_file():
            ap.error("尚缺 scripts/run_m1.sh")
        path = None
        if args.report:
            folder = ROOT / "reports"
            folder.mkdir(exist_ok=True)
            path = folder / f"m1-{mode}-{datetime.now():%Y%m%d-%H%M%S-%f}.jsonl"
            print(f"report={path}", flush=True)
        with (path.open("x") if path else open(os.devnull, "w")) as log:
            def record(kind, data):
                print(json.dumps(dict(kind=kind, data=data), ensure_ascii=False), file=log, flush=True)
            seconds = 1800 if args.soak else SLOT * len(plan) + 2
            if args.dense:
                seconds = math.ceil(plan[-1]["end"]) + 8
            verify = args.verify or (args.quick and not args.no_verify)
            record("conditions", dict(mode=mode, asr=args.asr, dense=args.dense, music=args.music, seconds=seconds,
                                      input="playback" if args.playback else "file",
                                      gap_s=gap if args.dense else None, music_db=music_db if args.music else None,
                                      slot_s=None if args.dense else SLOT, source_gain=0.2,
                                      verified=verify, fixtures=plan, start=datetime.now().astimezone().isoformat()))
            try:
                return experiment(work, args.soak, args.asr, seconds, clip, plan, record, verify,
                                  playback=args.playback)
            except Exception as exc:
                record("error", dict(message=str(exc)))
                raise


if __name__ == "__main__":
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    sys.exit(main())
