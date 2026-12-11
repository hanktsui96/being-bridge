"""本機語音轉錄，輸入為記憶體中的 16 kHz 單聲道 PCM16 WAV。"""

import ctypes
import io
import json
import os
import re
import shutil
import subprocess
import threading
import wave
import weakref
from pathlib import Path


QWEN_LANGUAGES = {
    "ar": "Arabic", "cs": "Czech", "da": "Danish", "de": "German", "el": "Greek",
    "en": "English", "es": "Spanish", "fa": "Persian", "fi": "Finnish", "fil": "Filipino",
    "fr": "French", "hi": "Hindi", "hu": "Hungarian", "id": "Indonesian", "it": "Italian",
    "ja": "Japanese", "ko": "Korean", "mk": "Macedonian", "ms": "Malay", "nl": "Dutch",
    "pl": "Polish", "pt": "Portuguese", "ro": "Romanian", "ru": "Russian", "sv": "Swedish",
    "th": "Thai", "tr": "Turkish", "vi": "Vietnamese", "yue": "Cantonese", "zh": "Chinese",
}

# 本機 whisper.cpp 1.9.6 的 whisper_lang_str() 列出的完整手動語碼。
WHISPER_LANGUAGES = frozenset((
    "en zh de es ru ko fr ja pt tr pl ca nl ar sv it id hi fi vi he uk el ms cs ro da hu "
    "ta no th ur hr bg lt la mi ml cy sk te fa lv bn sr az sl kn et mk br eu is hy ne mn "
    "bs kk sq sw gl mr pa si km sn yo so af oc ka be tg sd gu am yi lo uz fo ht ps tk nn "
    "mt sa lb my bo tl mg as tt haw ln ha ba jw su yue"
).split())


def _read_pcm(wav_bytes):
    with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
            raise ValueError("需要 16 kHz 單聲道 16-bit PCM WAV")
        frames = wav.getnframes()
        pcm = wav.readframes(frames)
        if len(pcm) != frames * 2:
            raise ValueError("WAV 未包含全部取樣")
        return pcm


class _ResidentWhisper:
    def __init__(self, library, model_path):
        self.lib = ctypes.CDLL(library)
        self.lib.bb_whisper_open.argtypes = [ctypes.c_char_p]
        self.lib.bb_whisper_open.restype = ctypes.c_void_p
        self.lib.bb_whisper_close.argtypes = [ctypes.c_void_p]
        self.lib.bb_whisper_close.restype = None
        self.lib.bb_whisper_decode.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_char_p),
        ]
        self.lib.bb_whisper_decode.restype = ctypes.c_char_p
        self.lib.bb_whisper_detect.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_float),
        ]
        self.lib.bb_whisper_detect.restype = ctypes.c_char_p
        self.context = ctypes.c_void_p(self.lib.bb_whisper_open(os.fsencode(model_path)))
        if not self.context.value:
            raise RuntimeError("Whisper 無法載入本機 GGML 模型")
        self.lock = threading.Lock()
        # GC 或程序結束時等正在使用 Metal 的呼叫完成，再釋放同一個 context。
        weakref.finalize(self, self._release, self.lib.bb_whisper_close, self.context, self.lock)

    @staticmethod
    def _release(close, context, lock):
        with lock:
            if context.value:
                close(context)
                context.value = None

    def decode(self, pcm, code):
        detected = ctypes.c_char_p()
        with self.lock:
            text = self.lib.bb_whisper_decode(self.context, pcm, len(pcm) // 2, code.encode("ascii"),
                                              ctypes.byref(detected))
            if text is None:
                raise RuntimeError("Whisper 常駐模型辨識失敗")
            return text.decode().strip(), detected.value.decode() if detected.value else None

    def detect(self, pcm):
        score = ctypes.c_float()
        with self.lock:
            code = self.lib.bb_whisper_detect(self.context, pcm, len(pcm) // 2, ctypes.byref(score))
            if code is None:
                raise RuntimeError("Whisper 語言預判失敗")
            return code.decode(), score.value


def vocabulary(text):
    names = []
    for raw in re.split(r"[,，、;；\r\n]+", text):
        word = " ".join(raw.split())
        if 0 < len(word) <= 48 and not any(c in word for c in "<>|") and word not in names:
            names.append(word)
        if len(names) == 32:
            break
    return names


class ASR:
    def __init__(self, model_path=None, backend="qwen"):
        if backend not in ("qwen", "whisper"):
            raise ValueError("語音辨識後端須為 qwen 或 whisper")
        self.backend = backend
        self.last_language = None
        variable = "BEING_BRIDGE_ASR_MODEL" if backend == "qwen" else "BEING_BRIDGE_WHISPER_MODEL"
        location = model_path or os.environ.get(variable)
        if not location:
            raise ValueError(f"請指定本機模型路徑或設定 {variable}")
        self.path = Path(location).expanduser().resolve()
        if backend == "whisper":
            if not self.path.is_file():
                raise RuntimeError("找不到本機 Whisper GGML 模型檔")
            library = os.environ.get("BEING_BRIDGE_WHISPER_LIB")
            self.resident = _ResidentWhisper(library, self.path) if library else None
            if self.resident is None:
                self.cli = shutil.which("whisper-cli")
                if not self.cli:
                    raise RuntimeError("請建置本機 Whisper 常駐介面，或安裝 whisper-cli")
            return
        if not (self.path / "config.json").is_file():
            raise ValueError("找不到本機 Qwen3-ASR 模型設定檔")
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        from mlx_audio.stt import load_model

        self.model = load_model(str(self.path))
        # 只接受使用者在設定中填寫的專名。辨識結果不能自行成為下一句的提示。
        self.hotwords = vocabulary(os.environ.get("BEING_BRIDGE_VOCABULARY", ""))

    def detect_language(self, pcm16_wav_bytes):
        """回傳 Whisper 預測語碼與模型分數；靜音回傳 (None, 0.0)。"""
        if self.backend != "whisper" or self.resident is None:
            raise RuntimeError("語言預判需要 Whisper 常駐模型")
        pcm = _read_pcm(pcm16_wav_bytes)
        return self.resident.detect(pcm) if any(pcm) else (None, 0.0)

    def transcribe(self, pcm16_wav_bytes, language="auto"):
        self.last_language = None
        pcm = _read_pcm(pcm16_wav_bytes)
        if not any(pcm):
            return ""
        code = str(language).strip().lower()
        if self.backend == "whisper":
            if code != "auto" and code not in WHISPER_LANGUAGES:
                raise ValueError(f"Whisper 不支援語言代碼 {code}")
            if self.resident is not None:
                text, self.last_language = self.resident.decode(pcm, code)
                return text
            # 缺少常駐介面時，透過同一主機 whisper-cli 的標準輸入傳遞 WAV。
            result = subprocess.run(
                [self.cli, "-m", str(self.path), "-f", "-", "-l", code, "-nt", "-oj", "-of", "-"],
                input=pcm16_wav_bytes, capture_output=True, timeout=90,
            )
            diagnostic = result.stderr.decode(errors="replace")
            if result.returncode or re.search(r"^error:", diagnostic, re.MULTILINE | re.IGNORECASE):
                raise RuntimeError(f"Whisper 本機辨識失敗，退出碼 {result.returncode}，語言 {code}")
            output = json.loads(result.stdout)
            self.last_language = output["result"]["language"]
            return "".join(segment["text"] for segment in output["transcription"]).strip()

        import numpy as np

        names = {name.lower(): name for name in QWEN_LANGUAGES.values()}
        selected = QWEN_LANGUAGES.get(code, names.get(code))
        if code != "auto" and selected is None:
            raise ValueError(f"Qwen3-ASR 不支援語言 {language}")
        signal = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        result = self.model.generate(signal, language=selected, temperature=0.0, max_tokens=256,
                                     hotwords=self.hotwords or None)
        labels = result.language if isinstance(result.language, list) else [result.language]
        detected = next((label for label in labels if label), selected)
        self.last_language = next((key for key, name in QWEN_LANGUAGES.items() if name == detected), None)
        return result.text.strip()
