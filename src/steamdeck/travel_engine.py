"""掌機麥克風、語音辨識與本機翻譯。只在使用者開始後執行。"""
import argparse
from collections import deque
from contextlib import ExitStack, contextmanager
import http.client
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
import time

from deck import pulse
from segments import FRAME, Segmenter
from travel_numbers import normalize_room_numbers
from travel_languages import LANGUAGES, MANDARIN, direction, written
from travel_models import ATOMIC, MODEL_NAMES, PORTS, SMALL, translation_command
from travel_recognizer import QwenRecognizer
from travel_speech import SpokenTranslations, echo_route

MODEL = SMALL
OUTPUT_LOCK = threading.Lock()


def emit(kind, text="", **data):
    with OUTPUT_LOCK:
        print(json.dumps({"event": kind, "text": text, **data}, ensure_ascii=False), flush=True)


def model_ready(model=SMALL):
    conn = http.client.HTTPConnection("127.0.0.1", PORTS[model], timeout=1.5)
    try:
        conn.request("GET", "/v1/models")
        response = conn.getresponse()
        if response.status == 503:
            return False
        if response.status != 200 or not any(x.get("id") == model for x in json.load(response).get("data", [])):
            raise RuntimeError("掌機本機服務沒有提供所選的翻譯模型。")
        return True
    except ConnectionRefusedError:
        return None
    except (TimeoutError, ConnectionResetError):
        return False
    finally:
        conn.close()


@contextmanager
def translator(device="gpu", model=SMALL):
    owned = None
    try:
        ready = model_ready(model)
        if not ready:
            if ready is None:
                command, env = translation_command(model, device)
                owned = subprocess.Popen(command, env=env, cwd=Path(command[0]).parent, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            end = time.monotonic() + (180 if model == ATOMIC else 30)
            while not model_ready(model):
                if (owned is not None and owned.poll() is not None) or time.monotonic() >= end:
                    raise RuntimeError("掌機翻譯模型未能啟動，請確認模型已安裝並完成校驗。")
                time.sleep(.5)
        yield owned
    finally:
        if owned is not None:
            try:
                os.killpg(owned.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                owned.wait(timeout=4)
            except subprocess.TimeoutExpired:
                os.killpg(owned.pid, signal.SIGKILL)
                owned.wait()


def translate(text, source, target, on_text, model=SMALL):
    if source in MANDARIN and target in MANDARIN:
        result = written(text, target)
        on_text(result)
        return result
    original = "中文" if source in MANDARIN else LANGUAGES[source][0]
    destination = "香港粵語口語（繁體字）" if target == "yue" else LANGUAGES[target][0]
    text = normalize_room_numbers(text, source)
    prompt = (f"請把以下{original}原文翻成{destination}，只輸出譯文。"
              f"準確保留數字、否定和專有名詞，金額、時間和號碼用阿拉伯數字。\n\n{text}")
    messages = [{"role": "user", "content": prompt}]
    if model == ATOMIC:
        messages = [{"role": "system", "content": f"Translate the quoted speech from {original} into {destination}. "
                     "Return only the translation. Preserve numbers and negation."},
                    {"role": "user", "content": json.dumps(text, ensure_ascii=False)}]
    body = json.dumps({"model": model, "stream": True, "temperature": 0, "max_tokens": 384,
                       "chat_template_kwargs": {"enable_thinking": False}, "messages": messages})
    conn = http.client.HTTPConnection("127.0.0.1", PORTS[model], timeout=120)
    output, published, reason = "", "", None
    next_render = 0
    try:
        conn.request("POST", "/v1/chat/completions", body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("掌機翻譯服務未接受這一句。")
        for line in response:
            if not line.startswith(b"data:"):
                continue
            record = line[5:].strip()
            if record == b"[DONE]":
                break
            for choice in json.loads(record).get("choices", []):
                reason = choice.get("finish_reason") or reason
                part = choice.get("delta", {}).get("content")
                if part:
                    output += part
                    if time.monotonic() >= next_render:
                        published = written(output, target)
                        on_text(published)
                        next_render = time.monotonic() + .06
        if reason != "stop" or not output.strip():
            raise RuntimeError("這句譯文未完整產生，請參考原文或再說一次。")
        result = written(output.strip(), target)
        if result != published:
            on_text(result)
        return result
    finally:
        conn.close()


def input_source():
    source = os.environ.get("PULSE_SOURCE") or subprocess.check_output(
        ["pactl", "get-default-source"], text=True, timeout=4).strip()
    device = next((s for s in pulse("sources") if s.get("name") == source), None)
    if not device or source.endswith(".monitor") or device.get("properties", {}).get("device.class") == "monitor":
        raise RuntimeError("請在 Deck 的音效設定選取麥克風作為輸入。")
    return source


def microphone(source=None):
    return subprocess.Popen(["parec", "--device=" + (source or input_source()), "--raw", "--format=s16le", "--rate=16000",
                             "--channels=1", "--latency-msec=40", "--client-name=Being Bridge Travel"],
                            stdout=subprocess.PIPE)


class Phrases:
    """定稿依序送出。掌機忙碌時只保留最新草稿，以免暫譯佔住定稿的位子。"""
    def __init__(self):
        self.changed = threading.Condition()
        self.finals = deque()
        self.draft = None
        self.closed = False

    def put(self, part):
        with self.changed:
            if part.draft:
                self.draft = part
            else:
                self.draft = None
                self.finals.append(part)
            self.changed.notify()
            return len(self.finals) < 4

    def close(self):
        with self.changed:
            self.draft = None
            self.closed = True
            self.changed.notify()

    def __iter__(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.finals or self.draft or self.closed)
                if self.finals:
                    part = self.finals.popleft()
                elif self.draft:
                    part, self.draft = self.draft, None
                else:
                    return
            yield part


def capture(reader, pending, stop, close_input, on_ready=None):
    segmenter = Segmenter()
    try:
        while not stop.is_set():
            frame = reader.read(FRAME * 2)
            if len(frame) != FRAME * 2:
                break
            if on_ready:
                on_ready()
                on_ready = None
            part = segmenter.push(frame)
            if part and not pending.put(part):
                emit("warning", "字幕正在追趕，已暫停收音。")
                break
        tail = segmenter.finish()
        if tail:
            pending.put(tail)
    finally:
        stop.set()
        close_input()
        pending.close()


def interpret(asr, phrases, pair, model=SMALL, voice=None):
    previous = None
    for part in phrases:
        original, languages = asr.transcribe(part.pcm)
        heard = set(languages)
        route = direction(languages[0], pair) if len(heard) == 1 else None
        if not original or not route:
            if not part.draft:
                emit("discard", "這句的語言未能對應到所選組合。", id=part.id)
                previous = None
            continue
        source, target = route
        original = written(original, source)
        metadata = dict(id=part.id, source=source, target=target, original=original)
        key = (part.id, source, original)
        if previous and previous[0] == key:
            result = previous[1]
        else:
            emit("caption", **metadata)
            if model == ATOMIC and part.draft:
                continue
            try:
                result = translate(original, source, target, lambda t: emit("caption", t, **metadata), model)
            except (OSError, RuntimeError, http.client.HTTPException) as exc:
                if not model_ready(model):
                    raise RuntimeError("翻譯模型已中斷，可按繼續收音重試或切換模型。") from exc
                if not part.draft:
                    emit("untranslated", str(exc), **metadata)
                previous = None
                continue
        if part.draft:
            previous = key, result
        else:
            emit("caption", result, final=True, **metadata)
            if voice:
                voice.submit(result, target)
            previous = None


def run(first, second, keep_warm=False, model=SMALL, speak=False):
    if first not in LANGUAGES or second not in LANGUAGES or first == second:
        raise ValueError("請選擇兩種不同的語言。")
    emit("status", "正在載入離線模型")
    turns = queue.Queue()
    closed = threading.Event()
    stop_requested = threading.Event()
    lock = threading.Lock()
    active_mic = active_voice = None

    def stop_mic():
        with lock:
            stop_requested.set()
            if active_voice is not None:
                active_voice.silence()
            if active_mic is not None:
                active_mic.terminate()

    def commands():
        with os.fdopen(os.dup(0), "rb", buffering=0) as control:
            for line in control:
                fields = line.split()
                if fields == [b"stop"]:
                    stop_mic()
                elif len(fields) in (3, 4) and fields[0] == b"start":
                    pair = tuple(s.decode("ascii") for s in fields[1:3])
                    if all(lang in LANGUAGES for lang in pair) and pair[0] != pair[1]:
                        stop_requested.clear()
                        turns.put((pair, fields[3:] == [b"voice"]))
        closed.set()
        stop_mic()
        turns.put(None)

    def watch_models(recognizer, server):
        while not closed.wait(1):
            if recognizer.poll() is not None or (server is not None and server.poll() is not None):
                emit("error", "模型已中斷，可重試或切換翻譯模型。")
                closed.set()
                stop_mic()
                turns.put(None)
                return

    turns.put(((first, second), speak))
    threading.Thread(target=commands, daemon=True).start()
    with ExitStack() as resources:
        asr = QwenRecognizer()
        resources.callback(asr.close)
        emit("models", asr=asr.name, mt=None)
        server = resources.enter_context(translator(model=model))
        emit("models", asr=asr.name, mt=model)
        threading.Thread(target=watch_models, args=(asr.worker, server), daemon=True).start()
        resources.callback(closed.set)
        while (turn := turns.get()) is not None and not closed.is_set():
            pair, speak = turn
            if not stop_requested.is_set():
                with ExitStack() as turn_resources:
                    voice = source = None
                    if speak:
                        try:
                            source, output = turn_resources.enter_context(echo_route(input_source()))
                            voice = SpokenTranslations(output, emit)
                            turn_resources.callback(voice.close)
                        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                            emit("voice_unavailable", str(exc))
                    mic = turn_resources.enter_context(microphone(source) if source else microphone())
                    pending = Phrases()
                    stop = threading.Event()
                    with lock:
                        active_mic, active_voice = mic, voice
                        if stop_requested.is_set():
                            mic.terminate()
                            if voice:
                                voice.silence()
                    reader = threading.Thread(target=capture, args=(mic.stdout, pending, stop, mic.terminate,
                                              lambda: emit("listening", "收音中")),
                                              daemon=True)
                    reader.start()
                    try:
                        interpret(asr, pending, pair, model, voice)
                        if mic.poll() not in (None, 0, -signal.SIGTERM):
                            raise RuntimeError("掌機麥克風已中斷。")
                    finally:
                        with lock:
                            active_mic = active_voice = None
                        stop.set()
                        mic.terminate()
                        reader.join()
            if not keep_warm or closed.is_set():
                return
            emit("idle", "已暫停收音")


if __name__ == "__main__":
    def shutdown(*_):
        raise SystemExit()
    signal.signal(signal.SIGTERM, shutdown)
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("first", choices=LANGUAGES)
        parser.add_argument("second", choices=LANGUAGES)
        parser.add_argument("--session", action="store_true")
        parser.add_argument("--model", choices=MODEL_NAMES, default=SMALL)
        parser.add_argument("--voice", action="store_true")
        args = parser.parse_args()
        run(args.first, args.second, keep_warm=args.session, model=args.model, speak=args.voice)
    except (ImportError, OSError, ValueError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        emit("error", str(exc))
        sys.exit(1)
