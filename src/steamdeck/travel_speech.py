"""在掌機合成譯音，麥克風與播放參考訊號成對通過 PipeWire 的回音消除。"""
from collections import deque
from contextlib import contextmanager
from functools import lru_cache
import gzip
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import wave
from xml.sax.saxutils import escape

from deck import default_output, pulse
from travel_languages import LANGUAGES


@lru_cache(maxsize=1)
def taiwan_lexicon():
    path = Path(__file__).with_name("voices") / "tw-pinyin.tsv.gz"
    with gzip.open(path, "rt", encoding="utf-8") as f:
        words = dict(row.rstrip("\n").split("\t") for row in f)
    return words, max(map(len, words))


def taiwan_speech(text):
    words, longest = taiwan_lexicon()
    pieces, reading = [], []

    def flush():
        if reading:
            pieces.append('<voice name="cmn-latn-pinyin">' + " ".join(reading) + "</voice>")
            reading.clear()

    i = 0
    while i < len(text):
        if ord(text[i]) >= 0x3400:
            for end in range(min(len(text), i + longest), i, -1):
                value = words.get(text[i:end])
                if value is not None:
                    reading.append(value)
                    i = end
                    break
            else:
                flush()
                pieces.append(escape(text[i]))
                i += 1
        else:
            flush()
            pieces.append(escape(text[i]))
            i += 1
    flush()
    return "<speak>" + "".join(pieces) + "</speak>"


def synthesize(text, lang):
    voice = LANGUAGES[lang][2]
    args = ["espeak-ng", "--stdout", "-v", voice, "-s", "168", "--stdin"]
    if lang == "zh":
        args.append("-m")
        text = taiwan_speech(text)
    result = subprocess.run(args, input=(text + "\n").encode(), capture_output=True, check=True, timeout=12)
    with wave.open(io.BytesIO(result.stdout)) as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise RuntimeError("掌機語音格式不相容。")
        return wav.getframerate(), wav.readframes(wav.getnframes())


def playback(rate, device):
    args = ["pacat", "--playback", "--raw", "--format=s16le", "--channels=1", f"--rate={rate}",
            "--latency-msec=40", "--client-name=Being Bridge Voice"]
    if device:
        args.append("--device=" + device)
    return subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@contextmanager
def echo_route(source):
    suffix = str(os.getpid())
    mic, output = "bb_voice_mic_" + suffix, "bb_voice_out_" + suffix
    sink = os.environ.get("PULSE_SINK") or default_output()
    props = {"library.name": "aec/libspa-aec-webrtc", "audio.channels": 1, "audio.position": ["MONO"],
             "capture.props": {"target.object": source, "node.dont-fallback": True},
             "playback.props": {"target.object": sink, "node.dont-fallback": True},
             "source.props": {"node.name": mic, "priority.session": 1, "node.virtual": True},
             "sink.props": {"node.name": output, "priority.session": 1, "node.virtual": True}}
    with subprocess.Popen(["pw-cli", "-m", "load-module", "libpipewire-module-echo-cancel", json.dumps(props)],
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as owner:
        try:
            until = time.monotonic() + 4
            while not (any(d["name"] == mic for d in pulse("sources")) and
                       any(d["name"] == output for d in pulse("sinks"))):
                if owner.poll() is not None or time.monotonic() > until:
                    raise RuntimeError("無法開啟回音消除，已切回文字字幕。")
                time.sleep(.05)
            yield mic, output
        finally:
            owner.terminate()


class SpokenTranslations:
    def __init__(self, device, notify):
        self.device, self.notify = device, notify
        self.condition = threading.Condition()
        self.pending = deque()
        self.closed = False
        self.player = None
        self.thread = threading.Thread(target=self.speak, daemon=True)
        self.thread.start()

    def submit(self, text, lang):
        with self.condition:
            if self.closed:
                return
            if len(self.pending) >= 3:
                self.pending.popleft()
                self.notify("voice_notice", "語音播放落後，已略過較早的待播句。")
            self.pending.append((text, lang))
            self.condition.notify()

    def silence(self):
        with self.condition:
            self.closed = True
            self.pending.clear()
            if self.player is not None:
                self.player.terminate()
            self.condition.notify()

    def close(self):
        self.silence()
        self.thread.join()

    def speak(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.pending)
                if self.closed:
                    return
                text, lang = self.pending.popleft()
            try:
                rate, pcm = synthesize(text, lang)
                with self.condition:
                    if self.closed:
                        return
                    self.player = player = playback(rate, self.device)
                try:
                    self.notify("speaking", "", language=lang)
                    player.communicate(pcm, timeout=12 + len(pcm) / (rate * 2))
                    if player.returncode and not self.closed:
                        raise RuntimeError("掌機譯音播放中斷。")
                finally:
                    if player.poll() is None:
                        player.kill()
                        player.wait()
                    with self.condition:
                        self.player = None
                    self.notify("spoken", "", language=lang)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, wave.Error):
                if not self.closed:
                    self.notify("voice_notice", "這句譯音未能播放，可繼續閱讀字幕。")


if __name__ == "__main__":
    # 暫停時的手動重播與自動譯音共用相同字音，收音由上層關閉。
    rate, audio = synthesize(sys.stdin.read(), sys.argv[1])
    with playback(rate, None) as player:
        player.communicate(audio)
        sys.exit(player.returncode)
