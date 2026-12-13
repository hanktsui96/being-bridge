"""在本機已載入的模型間選擇語種路徑。主模型與複核模型各自保留原文。"""
import threading

from asr import ASR, QWEN_LANGUAGES, WHISPER_LANGUAGES
from segments import RATE


REDETECT_BYTES = int(1.5 * RATE) * 2  # 同一句累積 1.5 秒新的單聲道 16 位元語音後重判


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
        self.routed_id = None
        self.detected = (b"", None)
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
        # 短草稿沿用本句語種，停頓和定稿按完整音訊重判。相同音訊只預判一次。
        previous, _ = self.detected
        if (utterance.id != self.routed_id or len(wav) - len(previous) >= REDETECT_BYTES
                or ((utterance.near_end or not utterance.draft) and wav != previous)):
            code, confidence = self.models["whisper"].detect_language(wav)
            self.fixed = preferred(code)
            self.routed_id = utterance.id
            self.detected = wav, code if confidence >= .8 else None
        return self.fixed

    def decode(self, engine, wav):
        model = self.models[engine]
        with self.locks[engine]:
            language = language_code(self.language, engine)
            if self.routing and engine == "whisper":
                # 只重用 Whisper 自己對完全相同音訊的高信心判斷。重聽、換句或低信心仍自動判斷。
                sampled, code = self.detected
                if code in WHISPER_LANGUAGES and wav == sampled:
                    language = code
            text = model.transcribe(wav, language)
            return text, model.last_language or self.language

    def confirm_cantonese(self, wav):
        """自動辨識把粵英混語轉成國語時，只指定音訊語種，不提供任何待核對文字。"""
        if self.language != "auto":
            raise ValueError("手動指定的語言不能由複核變更")
        with self.locks["whisper"]:
            return self.models["whisper"].transcribe(wav, "yue")

    def secondary(self, primary, detected):
        other = "whisper" if primary == "qwen" else "qwen"
        supported = QWEN_LANGUAGES if other == "qwen" else WHISPER_LANGUAGES
        code = language_code(detected, other)
        if code not in supported and code != "auto":
            return None, "此語言超出第二模型的支援名單"
        if other not in self.models:
            return None, "第二個本地模型尚未就緒"
        return other, ""
