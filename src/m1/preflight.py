"""只讀檢查本機模型與程式，不啟動收音或載入權重。"""
import json
import os
import shutil
from importlib.util import find_spec
from pathlib import Path

from translate import Translator


def check():
    qwen = Path(os.getenv("BEING_BRIDGE_ASR_MODEL") or "/dev/null")
    whisper = Path(os.getenv("BEING_BRIDGE_WHISPER_MODEL") or "/dev/null")
    library = os.getenv("BEING_BRIDGE_WHISPER_LIB")
    probe = os.getenv("BEING_BRIDGE_PROBE", "")
    stages = [
        ("音訊擷取與轉換工具", os.path.isfile(probe) and os.access(probe, os.X_OK) and shutil.which("ffmpeg")),
        ("Qwen 語音辨識檔案", (qwen / "config.json").is_file() and any(qwen.glob("*.safetensors"))
         and find_spec("mlx_audio") and find_spec("mlx")),
        ("Whisper 語音辨識檔案", whisper.is_file() and (Path(library).is_file() if library
                                               else shutil.which("whisper-cli"))),
    ]
    details = [("✓  " if ready else "缺少  ") + title for title, ready in stages]
    try:
        Translator(timeout=2)
    except (OSError, ValueError, RuntimeError) as exc:
        details.append("翻譯暫不可用，仍可顯示原文。%s" % exc)
    else:
        details.append("✓  本機翻譯服務與 Qwen3 14B")
    return {"ok": all(line.startswith("✓") for line in details), "details": details}


if __name__ == "__main__":
    print(json.dumps(check(), ensure_ascii=False))
