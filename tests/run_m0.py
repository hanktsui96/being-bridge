"""在 Mac 預設輸出量測同一個測試播放器，保留技術數字與系統設定回讀。"""
import argparse
import datetime
import fcntl
import json
from pathlib import Path
import signal
import subprocess
import sys
import time

from m0_envelope import match_reference, reference_scores
from work_dir import prepared_work_dir


ROOT = Path(__file__).resolve().parents[1]
PROBE = Path("Being Bridge M0.app/Contents/MacOS/BeingBridgeM0Probe")
CLIP = Path("reference.wav")


def osa(*lines):
    args = ["/usr/bin/osascript"]
    for line in lines:
        args.extend(["-e", line])
    return subprocess.check_output(args, text=True, timeout=10).strip()


def volume():
    settings = osa("set s to get volume settings",
                   'return ((output volume of s) as text) & " " & ((output muted of s) as text)')
    level, muted = settings.split()
    if muted not in ("true", "false"):
        raise ValueError(f"系統靜音狀態無法讀取：{settings}")
    return int(level), muted == "true"


def set_volume(level, muted):
    lines = [f"set volume output volume {level}"]
    # None 保留系統在音量歸零時自動採用的靜音狀態。
    if muted is not None:
        lines.append("set volume " + ("with" if muted else "without") + " output muted")
    osa(*lines)


def output_device():
    raw = subprocess.check_output(["/usr/sbin/system_profiler", "-json", "SPAudioDataType"], timeout=30)
    for group in json.loads(raw)["SPAudioDataType"]:
        for item in group.get("_items", []):
            if item.get("coreaudio_default_audio_output_device") == "spaudio_yes":
                return item["_name"], item.get("coreaudio_device_transport"), item.get("coreaudio_device_srate")
    raise RuntimeError("無法辨認預設輸出裝置")


def stop_player(player):
    if player.poll() is None:
        try:
            player.communicate("quit\n", timeout=3)
        except subprocess.TimeoutExpired:
            player.kill()
            player.communicate()


def play_state(player, command):
    player.stdin.write(command + "\n")
    player.stdin.flush()
    reply = player.stdout.readline().strip()
    if not reply.startswith("STATE " + command + " "):
        raise RuntimeError(f"播放器切換失敗：{reply}")
    return reply


def measure(work, pid, mute_tap, record):
    args = [work / PROBE, str(pid), "4", "--reference-checkpoint"]
    if mute_tap:
        args.append("--mute-while-tapped")
    fields = {}
    # 探針自帶系統呼叫逾時。即時顯示啟動階段，有號樣本只在記憶體傳遞。
    with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as probe:
        for line in probe.stdout:
            if not line.startswith("checkpoint_"):
                record(line.rstrip())
            fields.update(token.split("=", 1) for token in line.split() if "=" in token)
        status = fields.get("status")
        if probe.wait() or status not in ("signal", "silence"):
            raise RuntimeError(f"探針退出 {probe.returncode}，狀態 {status}")
    return fields


def continuous_capture(work, player, normal, low, route, record):
    """保持同一個 tap，從正常音量切換至低音量與系統靜音，再讓來源結束。"""
    record("case=continuous")
    record(play_state(player, "play"))
    intervals = []
    with subprocess.Popen([work / PROBE, str(player.pid), "30"], text=True, stdout=subprocess.PIPE) as probe:
        for line in probe.stdout:
            record(line.rstrip())
            if line.strip() == "phase=measuring":
                break
        else:
            raise RuntimeError("持續擷取未進入量測")
        start = time.monotonic()
        for name, level, muted in [("normal", normal, False), ("low", low, False),
                                    ("system_mute", normal, True)]:
            if output_device() != route:
                raise RuntimeError("持續擷取測試期間預設輸出已改變")
            set_volume(level, muted)
            observed = volume()
            if observed != (level, muted):
                raise RuntimeError(f"{name} 切換後實際音量 {observed}")
            begin = time.monotonic() - start
            time.sleep(3.8)
            end = time.monotonic() - start
            intervals.append((name, begin, end))
            record(f"interval={name} actual={observed} begin_s={begin:.3f} end_s={end:.3f}")
        stop_player(player)
        tail, _ = probe.communicate(timeout=12)
        for line in tail.splitlines():
            record(line)
        if probe.returncode != 3 or "status=source_gone" not in tail.splitlines():
            raise RuntimeError("來源結束時未收到 source_gone")
    levels = next(line.split("=", 1)[1] for line in tail.splitlines() if line.startswith("envelope_"))
    levels = [float(v) for v in levels.split(",") if v]
    issues = []
    for name, begin, end in intervals:
        # 探針從第一個回呼開始分窗，去除邊界各約 0.2 秒以容納啟動與操作時間差。
        stable = levels[int(begin * 20) + 5:int(end * 20) - 4]
        score = match_reference(work / CLIP, stable) if len(stable) >= 64 else 0
        record(f"continuous={name} windows={len(stable)} reference_correlation={score:.5f}")
        if score < 0.90:
            issues.append(f"{name} 連續切換後無法匹配原音")
    return issues


def experiment(work, log):
    def record(line):
        print(line, file=log, flush=True)
        if not line.startswith("envelope_"):
            print(line, flush=True)

    route = output_device()
    record(f"output={route}")
    original = volume()
    record(f"original={original}")
    # 優先沿用原設定，避免開到過大音量。
    normal = min(56, original[0]) if original[0] > 1 else 20
    low = min(8, normal // 2)
    player = subprocess.Popen([work / "m0_player", work / CLIP], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    changed = False
    issues = []
    try:
        ready = player.stdout.readline().strip()
        record(ready)
        if not ready.startswith("READY "):
            raise RuntimeError("測試播放器沒有啟動")
        cases = [
            ("normal", normal, False, "play", False),
            ("low", low, False, "play", False),
            ("zero", 0, None, "play", False),
            ("zero_unmuted", 0, False, "play", False),
            ("system_mute", normal, True, "play", False),
            ("pause", normal, False, "pause", False),
            ("resume", normal, False, "play", False),
            ("player_mute", normal, False, "mute", False),
            ("translate_only", normal, False, "play", True),
        ]
        for name, level, muted, command, mute_tap in cases:
            if output_device() != route:
                raise RuntimeError("預設輸出已改變，音量實驗中止")
            changed = True
            set_volume(level, muted)
            observed = volume()
            record(f"case={name} requested={level},{muted} actual={observed}")
            if observed[0] != level or (muted is not None and observed[1] != muted):
                issues.append(f"{name} 系統音量或靜音回讀與要求不同")
            record(play_state(player, command))
            time.sleep(0.25)
            fields = measure(work, player.pid, mute_tap, record)
            status = fields["status"]
            after = volume()
            if after != observed:
                issues.append(f"{name} 量測期間系統狀態改變為 {after}")
            if command in ("mute", "pause"):
                if status != "silence":
                    issues.append(f"{name} 仍有非零取樣")
            else:
                envelope = [float(v) for v in fields["envelope_50ms_rms"].split(",") if v]
                checkpoints = [float(v) for v in fields["checkpoint_50ms_first_sample"].split(",") if v]
                score, waveform = 0, 0
                if status == "signal" and len(envelope) >= 64 and float(fields["sample_rate"]) == 48000:
                    score, waveform = reference_scores(work / CLIP, envelope, checkpoints)
                record(f"reference_correlation={score:.5f} waveform_correlation={waveform:.5f}")
                if min(score, waveform) < 0.90:
                    issues.append(f"{name} 無法匹配參考語音")
                    if name == "normal":
                        break
        else:
            issues.extend(continuous_capture(work, player, normal, low, route, record))
    finally:
        try:
            stop_player(player)
        finally:
            if changed:
                final_route = output_device()
                record(f"final_output={final_route}")
                if final_route != route:
                    raise RuntimeError(f"預設輸出已改變；原裝置 {route[0]} 的音量待還原至 {original}")
                set_volume(*original)
                restored = volume()
                record(f"restored={restored}")
                if restored != original:
                    raise RuntimeError(f"原音量 {original}，還原回讀 {restored}")
    for issue in issues:
        record("check=" + issue)
    return int(bool(issues))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--playback", action="store_true", help="執行會播放聲音並切換系統音量的真機測試")
    if not parser.parse_args().playback:
        parser.error("這項測試會播放聲音及切換系統音量，需要明確指定 --playback。"
                     "無聲辨識測試請使用 tests/run_m1.py --quick --dense --asr auto。")
    try:
        work = prepared_work_dir(ROOT, "m0")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if not (work / PROBE).is_file() or not (work / "m0_player").is_file():
        raise SystemExit("請先執行 bash scripts/build_m0.sh。")
    with (work / "matrix.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        subprocess.run(["/usr/bin/say", "-v", "Daniel", "-r", "152", "--file-format=WAVE",
                        "--data-format=LEI16@48000", "-o", work / CLIP, "Bridge test. Seven, not eleven."],
                       check=True, timeout=30)
        reports = ROOT / "reports"
        reports.mkdir(exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = reports / f"m0-volume-{stamp}.txt"
        print(f"report={path}", flush=True)
        with path.open("x") as log:
            return experiment(work, log)


if __name__ == "__main__":
    def stop(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    sys.exit(main())
