"""測掌機分句、離線朗讀、字幕設定與翻譯通訊。使用測試回應，不載入模型。"""
import argparse
from array import array
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import math
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading


def run(app_dir, work):
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("請在獨立網路命名空間執行此測試。")
    sys.path.insert(0, str(app_dir))
    import travel_engine as t
    from travel_languages import direction, ui_text, written
    from travel_models import SystemLoad
    from travel_speech import synthesize, taiwan_speech

    for mandarin in ("zh-CN", "zh"):
        assert direction("zh", ("en", mandarin)) == (mandarin, "en")
        assert direction("en", ("en", mandarin)) == ("en", mandarin)
    for pair in (("zh-CN", "zh"), ("zh", "zh-CN")):
        assert direction("zh", pair) == pair and direction("yue", pair) is None
    assert written("車票7塊，不是11塊", "zh-CN") == "车票7块，不是11块"
    assert written("车票7块，不是11块", "zh") == "車票7塊，不是11塊"
    assert "le4 se4 tong3" in taiwan_speech("垃圾桶")
    assert "&lt;" in taiwan_speech("<垃圾桶>") and "&amp;" in taiwan_speech("A&B")
    assert SystemLoad(None, None, None, None).label().count("—") == 3

    tone = array("h", (int(2500 * math.sin(i * math.tau * 330 / 16000)) for i in range(11200))).tobytes()
    def count(pcm):
        out = t.Phrases()
        t.capture(io.BytesIO(pcm), out, threading.Event(), lambda: None)
        return sum(1 for part in out if not part.draft)
    assert count(bytes(32000)) == 0 and count(tone + bytes(32000) + tone) == 2
    for lang, phrase in (("zh-CN", "车站在左边"), ("zh", "車站在左邊"),
                         ("yue", "車站喺左邊"), ("en", "The station is on the left.")):
        rate, pcm = synthesize(phrase, lang)
        samples = array("h", pcm)
        assert rate > 0 and max(samples) > 100 and min(samples) < -100

    class TestReply(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == "/v1/models"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": self.server.model_id}]}).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert self.path == "/v1/chat/completions" and body["model"] == self.server.model_id
            messages = body["messages"]
            assert [msg["role"] for msg in messages] == ["user"]
            assert "英語原文翻成繁體中文" in messages[0]["content"]
            assert messages[0]["content"].endswith("\n\nseven, not eleven")
            self.send_response(200)
            self.end_headers()
            for token, reason in (("七", None), ("，不是十一", None), ("", "stop")):
                part = {"choices": [{"delta": {"content": token}, "finish_reason": reason}]}
                self.wfile.write(b"data: " + json.dumps(part).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

    with HTTPServer(("127.0.0.1", 11439), TestReply) as server:
        server.model_id = t.MODEL
        threading.Thread(target=server.serve_forever, daemon=True).start()
        seen = []
        try:
            with t.translator():
                assert t.translate("seven, not eleven", "en", "zh", seen.append) == "七，不是十一"
            assert seen == ["七", "七，不是十一"]
        finally:
            server.shutdown()

    # With a local test worker, assert PCM never needs a file or a network service.
    import travel_recognizer as r
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        root = Path(tmp)
        exe = root / "runtime/speech-cpu/speech"
        exe.parent.mkdir(parents=True)
        exe.write_text("""#!/usr/bin/python3
import base64, json, sys
def send(event):
    print(json.dumps(event), flush=True)
send(dict(type="ready", protocol=4, model={"name": "Qwen3-ASR-0.6B"}))
for line in sys.stdin:
    chunk = json.loads(line)
    request = json.loads(next(sys.stdin))
    assert chunk["type"] == "chunk" and chunk["seq"] == 0 and base64.b64decode(chunk["pcm"]) == b"\\x01\\x02"
    assert request["type"] == "transcribe" and request["sample_rate"] == 16000 and request["language"] == "auto"
    send(dict(type="progress", id=request["id"]))
    send(dict(type="end", id=request["id"], text="七點，唔係十一點", languages=["yue"], stop="complete"))
""")
        exe.chmod(0o700)
        original = (r.COMPACT, r.ASR_WEIGHTS)
        r.COMPACT, r.ASR_WEIGHTS = root, root / "fixture-model"
        r.ASR_WEIGHTS.touch()
        try:
            asr = r.QwenRecognizer(device="cpu")
            try:
                assert asr.name == "Qwen3-ASR 0.6B"
                assert asr.transcribe(b"\x01\x02") == ("七點，唔係十一點", ("yue",))
            finally:
                asr.close()
            assert asr.worker.returncode == 0
        finally:
            r.COMPACT, r.ASR_WEIGHTS = original

    # 同一個工作程序切換兩個方向。測試麥克風只在收到停止指令時送 EOF。
    harness = """
import subprocess, sys
from contextlib import contextmanager
sys.path.insert(0, sys.argv[1])
import travel_engine as t
class CountingRecognizer:
    name = "測試辨識器"
    worker = type("Worker", (), {"poll": lambda self: None})()
    def __init__(self):
        print("LOAD_ASR", flush=True)
    def close(self):
        pass
@contextmanager
def counting_translator(**kwargs):
    print("LOAD_MT", flush=True)
    try:
        yield
    finally:
        print("RELEASE_MT", flush=True)
t.QwenRecognizer = CountingRecognizer
t.translator = counting_translator
t.microphone = lambda: subprocess.Popen([sys.executable, "-c",
    "import os,time; os.write(1, bytes(640)); time.sleep(10)"], stdout=subprocess.PIPE)
t.run("zh", "en", keep_warm=True)
"""
    messages, seen = queue.Queue(), []
    with subprocess.Popen([sys.executable, "-Bu", "-c", harness, str(app_dir)], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
        def read_events():
            for line in worker.stdout:
                messages.put(line.strip())
        threading.Thread(target=read_events, daemon=True).start()
        def wait_event(expected):
            while True:
                line = messages.get(timeout=5)
                seen.append(line)
                if line.startswith("{") and json.loads(line)["event"] == expected:
                    return
        try:
            for command in (None, "start en zh\n"):
                if command:
                    worker.stdin.write(command)
                    worker.stdin.flush()
                wait_event("listening")
                worker.stdin.write("stop\n")
                worker.stdin.flush()
                wait_event("idle")
            worker.stdin.close()
            assert worker.wait(timeout=5) == 0 and messages.get(timeout=2) == "RELEASE_MT"
        finally:
            worker.terminate()
    assert seen.count("LOAD_ASR") == seen.count("LOAD_MT") == 1

    import cairo
    from deck_layout import DEFAULTS, load_layout
    from deck_settings import settings_dialog
    from deck_overlay import draw_lines, watch_layout
    from gi.repository import Gdk, GLib, Gtk

    def bounds(layout):
        surface = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        draw_lines(cairo.Context(surface), 1280, 800, {"current": ["Deck 字幕測試"]}, layout)
        return surface.ink_extents()

    def children(widget):
        yield widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from children(child)

    with tempfile.TemporaryDirectory(dir=work) as tmp:
        os.environ["XDG_CONFIG_HOME"] = tmp
        changes, checked, errors = [], [], []
        monitor = watch_layout(changes.append)
        def inspect(reopen=False):
            dialog = next(w for w in Gtk.Window.list_toplevels() if w.get_title() == ui_text("Being Bridge · 字幕設定"))
            try:
                nodes = list(children(dialog))
                scales = {s.get_accessible().get_name(): s for s in nodes if isinstance(s, Gtk.Scale)}
                if reopen:
                    assert [round(scales[ui_text(n)].get_value()) for n in ("字體大小", "水平位置", "垂直位置")] == [150, 85, 10]
                else:
                    scales[ui_text("字體大小")].set_value(150)
                    preview = next(w for w in nodes if isinstance(w, Gtk.DrawingArea))
                    event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
                    event.button.x = preview.get_allocated_width() * .85
                    event.button.y = preview.get_allocated_height() * .1
                    preview.emit("button-press-event", event)
                checked.append(True)
            except Exception as exc:
                errors.append(exc)
            finally:
                GLib.timeout_add(220, lambda: dialog.response(Gtk.ResponseType.CLOSE))
            return False
        for reopen in (False, True):
            GLib.timeout_add(100, inspect, reopen)
            settings_dialog()
        monitor.cancel()
        if errors:
            raise errors[0]
        current = load_layout()
        assert len(checked) == 2 and current == {"scale": 150, "x": 85, "y": 10} and current in changes
        left, bottom, w1, h1 = bounds(DEFAULTS)
        right, top, w2, h2 = bounds(current)
        assert right > left + 400 and top < bottom - 300 and w2 > w1 * 1.3 and h2 > h1 * 1.3
    print("離線分句、四種譯音、本機翻譯端點與自動語種辨識管線、雙向模型共用、字幕設定通過。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    run(args.app_dir.resolve(), args.work.resolve())
