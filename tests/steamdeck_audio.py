"""在獨立 PipeWire 工作階段測試 Deck 的兩種播放擷取範圍與輸出切換。"""
import argparse
import array
from collections import deque
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import threading
import time


def check(helper, work):
    with tempfile.TemporaryDirectory(dir=work) as tmp, ExitStack() as stack:
        env = os.environ.copy()
        env.update(XDG_RUNTIME_DIR=tmp, PIPEWIRE_RUNTIME_DIR=tmp,
                   PULSE_RUNTIME_PATH=tmp + "/pulse", PULSE_SERVER="unix:" + tmp + "/pulse/native",
                   DBUS_SESSION_BUS_ADDRESS="unix:path=" + tmp + "/bus", TMPDIR=tmp,
                   XDG_CONFIG_HOME=tmp + "/config", XDG_STATE_HOME=tmp + "/state",
                   XDG_CACHE_HOME=tmp + "/cache")
        env.pop("PIPEWIRE_REMOTE", None)

        def run(*args):
            return sp.check_output(args, env=env, text=True, timeout=5).strip()

        def launch(args, **kwargs):
            proc = sp.Popen(args, env=env, **kwargs)
            def stop():
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            stack.callback(stop)
            return proc

        logs = stack.enter_context(open(Path(tmp) / "services.log", "wb"))
        def wait_for(fn):
            end = time.monotonic() + 6
            while time.monotonic() < end:
                if value := fn():
                    return value
                time.sleep(.05)
            raise RuntimeError("等待測試服務或音源逾時")

        launch(["dbus-daemon", "--session", "--nofork", "--address=" + env["DBUS_SESSION_BUS_ADDRESS"]], stderr=logs)
        wait_for(lambda: (Path(tmp) / "bus").is_socket())
        launch(["pipewire"], stderr=logs)
        wait_for(lambda: (Path(tmp) / "pipewire-0").is_socket())
        # policy 設定只管理路由，不載入實體音效卡或藍牙裝置。
        launch(["wireplumber", "-p", "policy"], stderr=logs)
        launch(["pipewire-pulse"], stderr=logs)
        wait_for(lambda: (Path(tmp) / "pulse/native").is_socket())
        for sink in ("bb_one", "bb_two"):
            run("pactl", "load-module", "module-null-sink", "sink_name=" + sink)
        run("pactl", "set-default-sink", "bb_one")

        def player(hz, sink):
            name = "bb-test-" + str(hz)
            p = launch(["pacat", "--playback", "--raw", "--device=" + sink, "--rate=16000",
                        "--channels=1", "--format=s16le", "--latency-msec=40", "--client-name=" + name],
                       stdin=sp.PIPE, stderr=logs, bufsize=0)
            block = array.array("h", (int(5000 * math.sin(2 * math.pi * hz * i / 16000))
                                      for i in range(1600))).tobytes()
            def play():
                try:
                    while True:
                        p.stdin.write(block)
                except (OSError, ValueError):
                    pass
            threading.Thread(target=play, daemon=True).start()
            return p

        source = player(400, "bb_one")
        player(1000, "bb_one")
        player(600, "bb_two")
        entry = [sys.executable, "-B", str(helper)]
        def source_id():
            items = json.loads(run(*entry, "--list-sources"))
            return next((s["pid"] for s in items if s["name"] == "bb-test-400"), None)
        serial = wait_for(source_id)

        def capture(args):
            p = launch(entry + args, stdout=sp.PIPE, stderr=logs)
            return p, deque(maxlen=8)

        def collect(proc, ring):
            def read():
                while chunk := proc.stdout.read(8000):
                    ring.append(chunk)
            threading.Thread(target=read, daemon=True).start()

        def expect(label, ring, present, absent):
            def measure():
                block = b"".join(list(ring))
                if len(block) < 32000:
                    return None
                samples = array.array("f", block[-32000:])
                def amplitude(hz):
                    # 8,000 samples at 16 kHz give exactly half a second.
                    w = 2 * math.pi * hz / 16000
                    return 2 * abs(sum(v * complex(math.cos(w*i), math.sin(w*i))
                                       for i, v in enumerate(samples))) / len(samples)
                levels = {hz: round(amplitude(hz), 4) for hz in present + absent}
                if all(levels[h] > .08 for h in present) and all(levels[h] < .003 for h in absent):
                    return levels
            print(label, wait_for(measure), flush=True)

        group, mixed = capture(["--all-playback"])
        only, selected = capture(["--stream", str(serial)])
        collect(group, mixed)
        collect(only, selected)
        expect("global", mixed, [400, 1000], [600])
        expect("single", selected, [400], [600, 1000])
        run("pactl", "set-default-sink", "bb_two")
        # SteamOS 會把原預設輸出的播放器一同移過去。把兩個測試音還原到舊輸出，
        # 才能用互斥的頻率確認擷取端已經改聽新輸出。
        wait_for(lambda: run("pactl", "get-default-sink") == "bb_two")
        for item in json.loads(run("pactl", "-f", "json", "list", "sink-inputs")):
            if item["properties"].get("application.name") in ("bb-test-400", "bb-test-1000"):
                run("pactl", "move-sink-input", str(item["index"]), "bb_one")
        expect("new-default", mixed, [600], [400, 1000])
        expect("single-after-switch", selected, [400], [600, 1000])
        source.terminate()
        if only.wait(timeout=5) != 0:
            raise RuntimeError("所選播放來源結束後，擷取未正常收尾")
        print("source-gone ok")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--helper", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    check(args.helper.resolve(), args.work.resolve())
