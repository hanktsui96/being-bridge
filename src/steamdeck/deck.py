"""Steam Deck 端。擷取目前輸出或選定的播放串流，顯示區網送來的字幕。"""
import argparse
import json
import os
import select
import signal
import subprocess
import sys


def pulse(kind):
    data = subprocess.check_output(["pactl", "-f", "json", "list", kind], timeout=4)
    return json.loads(data)


def streams():
    result = {}
    for item in pulse("sink-inputs"):
        props = item["properties"]
        serial = props.get("object.serial")
        if serial and str(serial).isdecimal():
            name = props.get("application.name") or props.get("node.name") or "播放來源"
            result[int(serial)] = (name, item)
    return result


def default_output():
    return subprocess.check_output(["pactl", "get-default-sink"], text=True, timeout=4).strip()


def playback_source(serial):
    if serial is None:
        return default_output(), []
    selected = streams().get(serial)
    if selected is None:
        return None, []
    item = selected[1]
    sink = next((s["name"] for s in pulse("sinks") if s["index"] == item["sink"]), None)
    return sink, ["--monitor-stream=" + str(item["index"])]


def capture(serial):
    started = False
    output = select.poll()
    output.register(sys.stdout, select.POLLERR | select.POLLHUP)
    while True:
        sink, stream = playback_source(serial)
        if not sink:
            print("status=source_gone", file=sys.stderr, flush=True)
            return 0 if started else 1
        cmd = ["parec", "--raw", "--device=" + sink + ".monitor", *stream, "--rate=16000",
               "--channels=1", "--format=float32le", "--latency-msec=40", "--client-name=Being Bridge"]
        with subprocess.Popen(cmd) as reader:
            try:
                if not started:
                    print("sample_rate=16000\nphase=streaming", file=sys.stderr, flush=True)
                    started = True
                while True:
                    try:
                        result = reader.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        if output.poll(0):
                            return 0
                        if playback_source(serial)[0] == sink:
                            continue
                        break
                    if output.poll(0):
                        return 0
                    if playback_source(serial)[0] != sink:
                        break
                    if result:
                        print("status=Deck 播放來源擷取已中斷", file=sys.stderr, flush=True)
                    return result
            finally:
                reader.terminate()


def display_environment():
    if not os.environ.get("DISPLAY"):
        env = subprocess.check_output(["systemctl", "--user", "show-environment"], text=True, timeout=4)
        for line in env.splitlines():
            key, _, val = line.partition("=")
            if key in ("DISPLAY", "XAUTHORITY") and val:
                os.environ[key] = val
    os.environ["GDK_BACKEND"] = "x11"


def overlay():
    display_environment()
    from deck_overlay import show
    return show()


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--list-sources", action="store_true")
    commands.add_argument("--stream", type=int)
    commands.add_argument("--all-playback", action="store_true")
    commands.add_argument("--overlay", action="store_true")
    commands.add_argument("--settings", action="store_true")
    commands.add_argument("--travel", action="store_true")
    parser.add_argument("--compact", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.compact and not args.travel:
        parser.error("--compact 需要搭配 --travel")
    if args.list_sources:
        # 沿用 Studio 探針的控制協定。此處的數字是 PipeWire 串流序號。
        print(json.dumps([{"pid": s, "name": v[0]} for s, v in streams().items()], ensure_ascii=False))
    elif args.stream is not None or args.all_playback:
        return capture(args.stream)
    elif args.settings or args.travel:
        display_environment()
        if args.travel:
            from travel_ui import run
            return run()
        from deck_settings import settings_dialog
        settings_dialog()
        return 0
    else:
        return overlay()


if __name__ == "__main__":
    def stop(*_):
        raise SystemExit(0)
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError, ImportError) as exc:
        print("status=" + str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
