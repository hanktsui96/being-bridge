"""常駐的 Qwen3-ASR 子程序。語音只經程序間的管線傳送。"""
import base64
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import threading

from segments import RATE

COMPACT = Path(__file__).resolve().parent / "travel/compact"
ASR_WEIGHTS = COMPACT / "models/Qwen3-ASR-0.6B-Q6_K.gguf"
ASR_GPU = COMPACT / "runtime/speech-vulkan/speech"


def inference_environment():
    cache = COMPACT / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    # 兩個 Vulkan 工作者只做運算。Gamescope 的顯示圖層會攔截這些計算佇列。
    return dict(os.environ, XDG_CACHE_HOME=str(cache), TMPDIR=str(cache), DISABLE_GAMESCOPE_WSI="1")


class QwenRecognizer:
    def __init__(self, language="auto", device="gpu"):
        executable = COMPACT / "runtime/speech-cpu/speech" if device == "cpu" else ASR_GPU
        if not ASR_WEIGHTS.is_file() or not executable.is_file():
            raise RuntimeError("掌機 Qwen 語音模型或執行器尚未安裝。")
        self.language = language
        self.events = Queue()
        self.worker = subprocess.Popen([str(executable), "worker", str(ASR_WEIGHTS),
                                        "--device", device, "--threads", "4"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       text=True, encoding="utf-8", env=inference_environment())
        self.reader = threading.Thread(target=self.read_events, daemon=True)
        self.reader.start()
        try:
            ready = self.receive(30)
            if ready.get("type") != "ready" or ready.get("protocol") != 4:
                raise RuntimeError("掌機 Qwen 語音執行器未能載入模型。")
            name = ready["model"]["name"]
            self.name = "Qwen3-ASR 0.6B" if name == "Qwen3-ASR-0.6B" else name
        except BaseException:
            self.close()
            raise

    def read_events(self):
        try:
            for line in self.worker.stdout:
                record = json.loads(line)
                if not isinstance(record, dict):
                    break
                self.events.put(record)
        finally:
            self.events.put(None)

    def receive(self, timeout):
        try:
            record = self.events.get(timeout=timeout)
        except Empty:
            raise RuntimeError("掌機 Qwen 語音辨識逾時。") from None
        if record is None:
            raise RuntimeError("掌機 Qwen 語音辨識已中斷。")
        return record

    def set_language(self, language):
        self.language = language

    def transcribe(self, pcm):
        for payload in (
            {"type": "chunk", "id": "segment", "seq": 0, "pcm": base64.b64encode(pcm).decode("ascii")},
            {"type": "transcribe", "id": "segment", "sample_rate": RATE, "language": self.language},
        ):
            self.worker.stdin.write(json.dumps(payload) + "\n")
        self.worker.stdin.flush()
        while True:
            event = self.receive(15)
            if event.get("type") == "progress" and event.get("id") == "segment":
                continue
            if event.get("type") == "end" and event.get("id") == "segment" and event.get("stop") == "complete":
                return event["text"].strip(), tuple(event.get("languages", ()))
            raise RuntimeError("這句語音未能完整辨識，請再說一次。")

    def close(self):
        try:
            self.worker.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.worker.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.worker.kill()
            self.worker.wait()
        self.reader.join()
        self.worker.stdout.close()
