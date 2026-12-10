"""使用建置腳本選定的工作目錄來存放合成音及量測暫存。"""

import os
from pathlib import Path


def prepared_work_dir(project, component):
    requested = Path(os.environ.get("BEING_BRIDGE_WORK") or project / ".build" / component)
    if not requested.is_absolute() or ".." in requested.parts:
        raise ValueError("BEING_BRIDGE_WORK 須為不含 .. 的絕對路徑。")
    work = requested.resolve()
    temporary = work / "tmp"
    if not temporary.is_dir() or temporary.is_symlink():
        raise ValueError("請先依 tests/README.md 建置音訊探針與播放器。")
    if len(requested.parts) > 2 and requested.parts[1] == "Volumes":
        volume = Path(*requested.parts[:3])
        if not volume.is_mount() or temporary.stat().st_dev != volume.stat().st_dev:
            raise ValueError("暫存目錄須位於已掛載的指定工作碟。")
    os.environ["TMPDIR"] = str(temporary) + "/"
    return work
