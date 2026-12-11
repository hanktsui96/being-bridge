"""掌機選單使用的語言、辨識標籤與顯示字形。既有 zh 偏好對應台灣國語。"""
from functools import lru_cache
import os
import subprocess

LANGUAGES = {
    "zh-CN": ("简体中文", "普通话 · 简体", "cmn"),
    "zh": ("繁體中文", "台灣國語 · 繁體", "cmn"),
    "yue": ("粵語", "粵語", "yue"),
    "en": ("英語", "English", "en-us"),
    "ja": ("日語", "日本語", "ja"), "ko": ("韓語", "한국어", "ko"),
    "th": ("泰語", "ไทย", "th"), "es": ("西班牙語", "Español", "es"),
    "fr": ("法語", "Français", "fr"),
}
MANDARIN = {"zh", "zh-CN"}


def direction(detected, pair):
    for i, lang in enumerate(pair):
        if detected == ("zh" if lang in MANDARIN else lang):
            return lang, pair[1-i]
    return None


def written(text, lang):
    if (lang not in MANDARIN and lang != "yue") or text.isascii():
        return text
    transform = "Hant-Hans" if lang == "zh-CN" else "Hans-Hant"
    return subprocess.run(["uconv", "-f", "utf-8", "-t", "utf-8", "-x", transform],
                          input=text, encoding="utf-8", capture_output=True, check=True, timeout=3).stdout


@lru_cache(maxsize=192)
def ui_text(text):
    """只轉換介面文案。語言選單用各語言原名，對話的文字由來源和目標決定。"""
    locale = next((os.environ[key] for key in ("LC_ALL", "LANGUAGE", "LC_MESSAGES", "LANG")
                   if os.environ.get(key)), "").split(":")[0].lower().replace("-", "_")
    if text.isascii() or not locale.startswith(("zh_cn", "zh_sg", "zh_hans")):
        return text
    try:
        value = written(text, "zh-CN")
    except (OSError, subprocess.SubprocessError):
        return text
    for regional, local in (("设定", "设置"), ("储存", "保存"), ("载入", "加载"), ("记忆体", "内存"),
                            ("语音辨识", "语音识别"), ("套用", "应用"), ("预设", "默认")):
        value = value.replace(regional, local)
    return value
