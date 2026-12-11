"""Deck 本機字幕偏好。座標以可讀區域的百分比表示。"""
import json
import os
from pathlib import Path
import tempfile

DEFAULTS = {"scale": 100, "x": 0, "y": 100}


def settings_file():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "being-bridge" / "display.json"


def load_layout():
    try:
        data = json.loads(settings_file().read_text())
    except (OSError, ValueError):
        return DEFAULTS.copy()
    result = DEFAULTS.copy()
    if isinstance(data, dict):
        for key in result:
            low, high = (60, 180) if key == "scale" else (0, 100)
            if type(data.get(key)) is int and low <= data[key] <= high:
                result[key] = data[key]
    return result


def save_layout(layout):
    save_preference(settings_file(), layout)


def save_preference(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            json.dump(value, f)
            f.flush()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)
