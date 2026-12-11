"""在 Deck 獨立顯示與音訊服務實測旅行視窗，以授權測句自動往返兩個方向。"""
import argparse
from array import array
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess as sp
import sys
import tempfile
import time
import threading
import wave

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--app-dir", type=Path, required=True)
parser.add_argument("--work", type=Path, required=True)
parser.add_argument("--fixtures", type=Path, required=True)
parser.add_argument("--screenshot", type=Path)
parser.add_argument("--check", choices=("conversation", "models", "voice"), default="conversation")
args = parser.parse_args()
root = args.app_dir.resolve()
sys.path.insert(0, str(root))
assert socket.if_nameindex() == [(1, "lo")]
assert os.environ.get("GAMESCOPE_WAYLAND_DISPLAY") and os.environ.get("DISPLAY") not in (None, ":0", ":0.0")
from deck import main
from travel_ui import TravelWindow
from travel_languages import ui_text
from gi.repository import Gdk, GLib, Gtk
from segments import FRAME, RATE, VOICE_POWER, Segmenter

def wait_for(check, limit=6):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(.05)
    raise RuntimeError("Timed out waiting for a private test service")

with tempfile.TemporaryDirectory(prefix="travel-gtk-",dir=args.work.resolve()) as tmp, ExitStack() as stack:
    p = Path(tmp)
    os.environ.update(XDG_RUNTIME_DIR=tmp, PIPEWIRE_RUNTIME_DIR=tmp,
                      PULSE_SERVER=f"unix:{p}/pulse/native", PULSE_RUNTIME_PATH=str(p/"pulse"),
                      DBUS_SESSION_BUS_ADDRESS=f"unix:path={p}/bus", TMPDIR=tmp,
                      XDG_CONFIG_HOME=str(p/"config"), XDG_STATE_HOME=str(p/"state"),
                      XDG_CACHE_HOME=str(p/"cache"), NO_AT_BRIDGE="1", GDK_BACKEND="x11")
    os.environ.pop("PIPEWIRE_REMOTE", None)
    def launch(commands):
        proc = sp.Popen(commands, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        def close():
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        stack.callback(close)
        return proc

    def pulse(*args):
        return sp.check_output(["pactl", *args], text=True, timeout=4).strip()

    launch(["dbus-daemon","--session","--nofork","--address="+os.environ["DBUS_SESSION_BUS_ADDRESS"]])
    wait_for(lambda: (p/"bus").is_socket())
    launch(["pipewire"])
    wait_for(lambda: (p/"pipewire-0").is_socket())
    launch(["wireplumber","-p","policy"])
    launch(["pipewire-pulse"])
    wait_for(lambda: (p/"pulse/native").is_socket())
    pulse("load-module","module-null-sink","sink_name=bb_travel_signal")
    wait_for(lambda: "bb_travel_signal.monitor" in pulse("list","short","sources"))
    pulse("load-module","module-remap-source","source_name=bb_travel_mic","master=bb_travel_signal.monitor")
    wait_for(lambda: "bb_travel_mic" in pulse("list","short","sources"))
    os.environ["PULSE_SOURCE"] = "bb_travel_mic"

    audio_levels = []
    if args.check == "voice":
        pulse("load-module", "module-null-sink", "sink_name=bb_test_speakers")
        wait_for(lambda: "bb_test_speakers.monitor" in pulse("list", "short", "sources"))
        pulse("set-default-source", "bb_travel_mic")
        pulse("set-default-sink", "bb_test_speakers")
        os.environ["PULSE_SINK"] = "bb_test_speakers"
        # 把實際播出的譯音延遲送回測試麥克風，另外從播放器送入下一位說話人的聲音。
        pulse("load-module", "module-loopback", "source=bb_test_speakers.monitor",
              "sink=bb_travel_signal", "latency_msec=45")
        mic_mix = next(s["index"] for s in json.loads(pulse("-f", "json", "list", "sinks"))
                       if s["name"] == "bb_travel_signal")
        def echo_inputs():
            return [s["index"] for s in json.loads(pulse("-f", "json", "list", "sink-inputs"))
                    if s["sink"] == mic_mix]
        wait_for(echo_inputs)
        echo_input, = echo_inputs()
        pulse("set-sink-input-volume", str(echo_input), "-12dB")
        speaker_ref = sp.Popen(["parec", "--device=bb_test_speakers.monitor", "--format=s16le",
                                "--channels=1", "--rate=16000", "--latency-msec=40"], stdout=sp.PIPE)
        stack.callback(speaker_ref.wait, 4)
        stack.callback(speaker_ref.terminate)
        def monitor_speakers():
            while len(frame := speaker_ref.stdout.read(FRAME * 2)) == FRAME * 2:
                samples = array("h", frame)
                if sum(x*x for x in samples) / FRAME > VOICE_POWER:
                    audio_levels.append(time.monotonic())
        threading.Thread(target=monitor_speakers, daemon=True).start()

    def mix(*names):
        filename = p / "conversation.wav"
        with wave.open(str(filename), "wb") as out:
            out.setparams((1, 2, RATE, 0, "NONE", ""))
            for name in names:
                with wave.open(str(args.fixtures / (name + ".wav"))) as wav:
                    assert wav.getparams()[:3] == (1, 2, RATE)
                    out.writeframes(wav.readframes(wav.getnframes()))
                out.writeframes(bytes(RATE * 2))
        return launch(["paplay", "--device=bb_travel_signal", str(filename)])

    def mic_ids():
        outputs = json.loads(pulse("-f", "json", "list", "source-outputs"))
        sources = json.loads(pulse("-f", "json", "list", "sources"))
        index = next(s["index"] for s in sources if s["name"] == "bb_travel_mic")
        return [item["index"] for item in outputs if item["source"] == index]

    reference = sp.Popen(["parec", "--device=bb_travel_signal.monitor", "--format=s16le", "--raw",
                          "--channels=1", "--rate=16000", "--latency-msec=40"], stdout=sp.PIPE)
    stack.callback(reference.wait, 4)
    stack.callback(reference.terminate)
    voice_times = []

    def listen_reference():
        segmenter = Segmenter()
        while len(frame := reference.stdout.read(FRAME * 2)) == FRAME * 2:
            part = segmenter.push(frame)
            if part and not part.draft:
                now = time.monotonic() - segmenter.clock * FRAME / RATE
                samples = array("h", part.pcm)
                offset = next(i for i in range(0, len(samples), FRAME)
                              if sum(x*x for x in samples[i:i + FRAME]) > VOICE_POWER * FRAME)
                voice_times.append((now + part.start_s + offset / RATE, now + part.end_s))
    threading.Thread(target=listen_reference, daemon=True).start()

    original_update, original_init = TravelWindow.update, TravelWindow.__init__
    finals, discarded, first_ink, complete_ink, errors = [], [], {}, {}, []
    seen = {}
    speaking, spoken = [], []

    def observe(window, worker, event):
        original_update(window, worker, event)
        key = window.generation, event.get("id")
        if event["event"] in ("listening", "idle", "status", "error", "warning"):
            print("STATE", event, flush=True)
        if event["event"] == "discard":
            discarded.append(key)
        if event.get("final"):
            finals.append((key, event))
            if args.check == "voice":
                print("VOICE_CAPTION", key, event["source"], event["target"], event["original"], event["text"], flush=True)
        if event["event"] in ("speaking", "spoken"):
            (speaking if event["event"] == "speaking" else spoken).append((event["language"], time.monotonic()))
        if event["event"] in ("voice_unavailable", "voice_notice"):
            errors.append(RuntimeError(event["text"]))
        if event["event"] == "error" and not seen.get("model_loss"):
            errors.append(RuntimeError(event["text"]))
        if args.check == "models" and event["event"] == "untranslated":
            errors.append(RuntimeError("模型未完成測試句：" + event["text"]))

    def until(predicate, timeout=22):
        end = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > end:
                raise RuntimeError("等候實測條件逾時")
            yield

    def voice_exercise(window):
        def later(seconds):
            deadline = time.monotonic() + seconds
            yield from until(lambda: time.monotonic() >= deadline)

        def select(first, second):
            window.selectors[0].set_active_id(first)
            window.selectors[1].set_active_id(second)
            yield from until(lambda: window.phase == "listening" and window.session_pair == (first, second))

        def voices_at_rest():
            return len(speaking) == len(spoken) and not window.speaking

        def check_last(source, target):
            _, evt = finals[-1]
            assert (evt["source"], evt["target"]) == (source, target), evt
            pattern = r"(seven|7).*not.*(eleven|11)" if target == "en" else r"(七|7).*(不|非|唔).*(十一|11)"
            assert re.search(pattern, evt["text"], re.I), evt
            return evt

        yield from until(lambda: window.phase == "listening", 60)
        seen["pid"] = window.worker.pid
        assert not window.voice_switch.get_active()
        yield from select("zh-CN", "en")
        mix("english")
        yield from until(lambda: len(finals) == 1)
        assert "车" in check_last("en", "zh-CN")["text"]
        yield from later(.5)
        assert not audio_levels and not spoken
        window.voice_switch.set_active(True)
        yield from until(lambda: window.phase == "listening")
        assert pulse("get-default-sink") == "bb_test_speakers" and pulse("get-default-source") == "bb_travel_mic"
        assert "bb_voice_mic_" in pulse("list", "short", "sources")
        next_utterance = len(voice_times)
        mix("english")
        yield from until(lambda: audio_levels and len(speaking) == 1 and len(voice_times) > next_utterance)
        check_last("en", "zh-CN")
        print("SPEECH_LATENCY", "en_zh-CN", "end_to_first_audio_s",
              round(audio_levels[0] - voice_times[next_utterance][1], 3), flush=True)
        yield from later(.35)
        assert not spoken
        overlap = time.monotonic()
        mix("voice-mainland")
        yield from until(lambda: len(spoken) >= 2 and voices_at_rest(), 35)
        assert speaking[0][1] <= overlap <= spoken[0][1]
        yield from later(2.8)
        assert len(finals) == 3 and [e[0] for e in spoken] == ["zh-CN", "en"], (finals, spoken)
        check_last("zh-CN", "en")
        print("OVERLAP_ECHO_OK", "physical-output-active-at-next-input",
              round(overlap - audio_levels[0], 3), "s", flush=True)

        for first, wav, source, target in (("zh", "english", "en", "zh"),
                ("zh", "travel-zh-meijia", "zh", "en"), ("yue", "english", "en", "yue"),
                ("yue", "new-travel-yue", "yue", "en")):
            yield from select(first, "en")
            n, voices, samples = len(finals), len(spoken), len(audio_levels)
            mix(wav)
            yield from until(lambda: len(spoken) > voices)
            yield from later(2.25)
            assert len(finals) == n + 1 and len(spoken) == voices + 1, (finals[n:], spoken[voices:])
            text = check_last(source, target)["text"]
            assert spoken[-1][0] == target and len(audio_levels) > samples + 10
            if target == "zh":
                assert "車" in text
        yield from select("zh-CN", "zh")
        n = len(spoken)
        mix("voice-mainland")
        yield from until(lambda: len(spoken) > n)
        evt = finals[-1][1]
        assert "车票" in evt["original"] and "車票" in evt["text"] and spoken[-1][0] == "zh"

        # 在譯音播放中關閉開關。其後新句只產生字幕。
        yield from select("zh-CN", "en")
        samples = len(audio_levels)
        mix("english")
        yield from until(lambda: len(audio_levels) > samples + 4 and window.speaking)
        window.voice_switch.set_active(False)
        yield from until(lambda: window.phase == "listening" and "bb_voice_mic_" not in pulse("list", "short", "sources"))
        yield from later(.35)
        samples, n, voices = len(audio_levels), len(finals), len(speaking)
        mix("english")
        yield from until(lambda: len(finals) > n)
        yield from later(.6)
        assert len(audio_levels) == samples and len(speaking) == voices
        assert window.worker.pid == seen["pid"]
        print("VOICE_MODE_OK four spoken targets, both Mandarin inputs, acoustic reference, default silence, "
              "interrupt, script conversion and released echo route", flush=True)

    def model_exercise(window):
        from travel_engine import model_ready
        from travel_models import SMALL, ATOMIC, MODEL_NAMES
        from travel_ui import load_model

        def choose(code):
            def select():
                dialog = next(w for w in Gtk.Window.list_toplevels() if w.get_title() == ui_text("口譯模型"))
                menu = next(w for w in dialog.get_content_area().get_children() if isinstance(w, Gtk.ComboBoxText))
                assert menu.set_active_id(code)
                dialog.response(Gtk.ResponseType.OK)
                return False
            GLib.idle_add(select)
            window.model_button.clicked()

        yield from until(lambda: window.phase == "listening" and window.loaded_mt == SMALL, 60)
        yield from until(lambda: "—" not in window.metrics.get_text())
        assert "Qwen3-ASR" in window.model_button.get_label() and model_ready(SMALL)
        for code in (ATOMIC, SMALL):
            start = time.monotonic()
            previous = len(finals)
            choose(code)
            assert window.phase == "switching"
            yield from until(lambda: window.loaded_mt == code and window.phase == "listening", 200)
            other = SMALL if code == ATOMIC else ATOMIC
            assert model_ready(code) and model_ready(other) is None
            assert load_model() == code
            assert MODEL_NAMES[code] in window.model_button.get_label()
            ready = time.monotonic()
            mix("english")
            yield from until(lambda: len(finals) > previous, 155)
            event = finals[-1][1]
            assert re.search(r"(7|七).*(不|非).*(11|十一)", event["text"]), event
            print("LIVE_MODEL", code, "load_s", round(ready-start, 2), "fixture_to_final_s",
                  round(time.monotonic()-ready, 2), event["text"], window.metrics.get_text(), flush=True)
        # 只結束隔離測試視窗自己啟動的小模型，核對畫面會撤下舊名稱並能恢復。
        parent = window.worker.pid
        children = Path(f"/proc/{parent}/task/{parent}/children").read_text().split()
        server_pid, = [int(pid) for pid in children if Path(f"/proc/{pid}/exe").resolve().name == "llama-server"]
        assert os.readlink(f"/proc/{server_pid}/ns/net") == os.readlink("/proc/self/ns/net")
        seen["model_loss"] = True
        os.kill(server_pid, signal.SIGTERM)
        yield from until(lambda: window.phase == "error" and window.worker is None)
        assert window.loaded_mt is None and window.loaded_asr is None
        seen["model_loss"] = False
        window.toggle.clicked()
        yield from until(lambda: window.loaded_mt == SMALL and window.phase == "listening", 60)
        print("MODEL_RECOVERY_OK", flush=True)
        seen["pid"] = window.worker.pid
        print("MODEL_SWITCH_OK", flush=True)

    def exercise(window):
        if args.check == "models":
            yield from model_exercise(window)
            return
        if args.check == "voice":
            yield from voice_exercise(window)
            return
        yield from until(lambda: window.phase == "listening", timeout=50)
        yield from until(mic_ids)
        pid = window.worker.pid
        seen["pid"] = pid
        first_mic = mic_ids()
        assert window.pair == ("zh", "en") and len(first_mic) == 1
        mix("english", "travel-zh-meijia", "new-travel-ja")
        yield from until(lambda: len(complete_ink) == 2 and discarded)
        assert window.worker.pid == pid and mic_ids() == first_mic
        saved = tuple(label.get_text() for label in window.lines)
        window.toggle.clicked()
        yield from until(lambda: window.phase == "paused" and not mic_ids())
        assert window.replay.get_sensitive() and tuple(label.get_text() for label in window.lines) == saved
        window.toggle.clicked()
        yield from until(lambda: window.phase == "listening")
        window.selectors[0].set_active_id("yue")
        yield from until(lambda: window.phase == "listening" and window.session_pair == ("yue", "en"))
        second_mic = mic_ids()
        mix("new-travel-yue", "english")
        yield from until(lambda: len(complete_ink) == 4)
        assert len(second_mic) == 1 and mic_ids() == second_mic
        window.selectors[0].set_active_id("zh")
        window.selectors[1].set_active_id("ja")
        yield from until(lambda: window.phase == "listening" and window.session_pair == ("zh", "ja"))
        mix("new-travel-ja")
        yield from until(lambda: len(complete_ink) == 5 and len(voice_times) >= 6)
        assert window.worker.pid == pid and len(finals) == 5
        from travel_ui import load_pair
        assert load_pair() == ("zh", "ja")
        window.selectors[0].set_active_id("ja")
        yield from until(lambda: window.phase == "listening" and window.session_pair == ("ja", "zh"))
        assert load_pair() == ("ja", "zh")
        for (key, event), expected, (start, end) in zip(finals, ("en-zh", "zh-en", "yue-en", "en-yue", "ja-zh"),
                                                       voice_times[:2] + voice_times[3:6]):
            pair = event["source"] + "-" + event["target"]
            assert pair == expected
            pattern = r"(7|七).*(不|非|唔).*(11|十一)" if pair.endswith(("zh", "yue")) else r"(seven|\b7\b).*\bnot\b.*(eleven|\b11\b)"
            assert re.search(pattern, event["text"], re.I), event
            assert key in first_ink and key in complete_ink
            print(json.dumps({"pair": pair, "original": event["original"], "translation": event["text"],
                              "first_ink_from_start_s": round(first_ink[key] - start, 3),
                              "first_ink_from_end_s": round(first_ink[key] - end, 3),
                              "complete_ink_from_end_s": round(complete_ink[key] - end, 3)},
                             ensure_ascii=False), flush=True)
        assert first_ink[finals[0][0]] < voice_times[0][1], "未看到英文句尾前的暫譯"
        print("AUTO_PAIR_OK: same microphone for alternating speakers, out-of-pair dropped, pause/resume, "
              "live language changes, distinct saved pair, two mapped caption rows", flush=True)

    def attach(window, app):
        original_init(window, app)
        steps = exercise(window)
        snapshot_at = None
        def step():
            nonlocal snapshot_at
            try:
                if errors:
                    window.destroy()
                    return False
                if window.flow.current and all(label.get_mapped() for label in window.lines):
                    key, _ = window.flow.current
                    if window.flow.lines[1] and window.lines[1].get_text() == window.flow.lines[1]:
                        first_ink.setdefault(key, time.monotonic())
                    if window.flow.hold_until is not None and key not in complete_ink:
                        complete_ink[key] = time.monotonic()
                        print("MAPPED", key, window.flow.direction, window.flow.lines, flush=True)
                        if len(complete_ink) == (2 if args.check == "voice" else 1) and args.screenshot:
                            snapshot_at = time.monotonic() + .2
                if snapshot_at is not None and time.monotonic() >= snapshot_at:
                    width, height = window.get_allocated_width(), window.get_allocated_height()
                    assert (width, height) == (1280, 800), (width, height)
                    pixbuf = Gdk.pixbuf_get_from_window(window.get_window(), 0, 0, width, height)
                    pixbuf.savev(str(args.screenshot), "png", [], [])
                    snapshot_at = None
                next(steps)
            except StopIteration:
                window.destroy()
                return False
            except Exception as exc:
                errors.append(exc)
                window.destroy()
                return False
            return True
        GLib.timeout_add(22, step)

    TravelWindow.__init__, TravelWindow.update = attach, observe
    sys.argv = [str(root / "deck.py"), "--travel"]
    assert main() == 0
    if errors:
        raise errors[0]

    def closed():
        with socket.socket() as sock:
            sock.settimeout(.5)
            return sock.connect_ex(("127.0.0.1", 11439)) != 0 and not Path(f"/proc/{seen['pid']}").exists()
    wait_for(closed)
    print("RELEASE_OK", flush=True)
