"""在本機已載入的模型間選擇語種路徑。主模型與複核模型各自保留原文。"""
import threading

from asr import ASR, QWEN_LANGUAGES, WHISPER_LANGUAGES


def language_code(code, engine):
    if engine == "qwen" and code == "tl":
        return "fil"
    if engine == "whisper" and code == "fil":
        return "tl"
    return code


def preferred(code):
    return "qwen" if language_code(code, "qwen") in QWEN_LANGUAGES else "whisper"


class Recognizers:
    def __init__(self, mode, language, verify, status):
        self.language = language
        self.models, self.locks = {}, {}
        self.routing = mode == "auto" and language == "auto"
        self.fixed = preferred(language) if mode == "auto" else mode
        self.routed_id, self.routed_frames = None, 0
        # 手動語種只載所需模型。全域自動先用 Whisper 辨別語種。
        engines = [self.fixed]
        if self.routing or verify:
            engines.append("qwen" if self.fixed == "whisper" else "whisper")
        for engine in engines:
            try:
                self.models[engine] = ASR(backend=engine)
                self.locks[engine] = threading.Lock()
            except (OSError, RuntimeError, ValueError, ImportError) as exc:
                if engine == self.fixed and not self.routing:
                    raise
                status(f"{engine} 無法啟用：{exc}")
        if not self.models:
            raise RuntimeError("缺少可用的本地語音辨識模型")
        if self.routing and (len(self.models) < 2 or not self.models["whisper"].resident):
            self.fixed = "whisper" if "whisper" in self.models else "qwen"
            self.routing = False
            status(f"目前以 {self.fixed} 的自動語言辨識範圍運作")

    def select(self, utterance, wav):
        if not self.routing:
            return self.fixed
        # 同一短句的草稿沿用語種。較完整的語音可重新判斷，避免鎖定第一個詞。
        duration = len(utterance.pcm) // 2
        new_audio = duration - self.routed_frames
        if utterance.id != self.routed_id or new_audio >= (24000 if utterance.draft else 6400):
            code, _ = self.models["whisper"].detect_language(wav)
            self.fixed = preferred(code)
            self.routed_id, self.routed_frames = utterance.id, duration
        return self.fixed

    def decode(self, engine, wav):
        model = self.models[engine]
        with self.locks[engine]:
            text = model.transcribe(wav, language_code(self.language, engine))
            return text, model.last_language or self.language

    def secondary(self, primary, detected):
        other = "whisper" if primary == "qwen" else "qwen"
        supported = QWEN_LANGUAGES if other == "qwen" else WHISPER_LANGUAGES
        code = language_code(detected, other)
        if code not in supported and code != "auto":
            return None, "此語言超出第二模型的支援名單"
        if other not in self.models:
            return None, "第二個本地模型尚未就緒"
        return other, ""
