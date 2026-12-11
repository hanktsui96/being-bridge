"""旅行模式已安裝的翻譯器與 Steam Deck 的即時系統讀值。"""
from __future__ import annotations
from dataclasses import dataclass
import os
from pathlib import Path

from travel_recognizer import COMPACT, inference_environment

SMALL = "hy-mt3-1.8b"
ATOMIC = "atomicchat-qwen4-q5"
ASR_NAME = "Qwen3-ASR 0.6B"
MODEL_NAMES = {SMALL: "Hy-MT3 1.8B", ATOMIC: "AtomicChat Qwen4-35B-A3B"}
PORTS = {SMALL: 11439, ATOMIC: 11440}
MT_EXECUTABLE = COMPACT / "runtime/llama-b13146/llama-server"
MT_WEIGHTS = COMPACT / "models/Hy-MT3-1.8B-Q4_K_M.gguf"


def strata_files():
    base = Path(os.environ.get("BEING_BRIDGE_STRATA_DIR") or Path.home() / "Applications/Pro-Strata")
    bin_dir = base / "Pro-Strata-v0.1.03-steamdeck-gfx1033-rocm10"
    name = "Qwen4-35B-A3B-Uncensored-AD-Q5_K_M"
    model_dir = base / "models" / ("AtomicChat-" + name)
    return base, bin_dir, [model_dir / f"{name}-{index:05d}-of-00002.gguf" for index in (1, 2)]


def installed(model):
    if model == SMALL:
        return MT_EXECUTABLE.is_file() and MT_WEIGHTS.is_file()
    if model == ATOMIC:
        base, binary, shards = strata_files()
        return all(p.is_file() for p in [*shards, binary/"unbiased-strata", binary/"strata-poly",
                   base/"ROCm-10.2/_rocm_sdk_core/lib/libamdhip64.so.7"])
    return False


def translation_command(model, device):
    if not installed(model):
        raise RuntimeError("所選翻譯模型或執行器尚未安裝。")
    endpoint = ["--alias", model, "--host", "127.0.0.1", "--port", str(PORTS[model]), "--parallel", "1"]
    if model == SMALL:
        return [str(MT_EXECUTABLE), "--model", str(MT_WEIGHTS), *endpoint, "--ctx-size", "1536",
                "--n-gpu-layers", "0" if device == "cpu" else "all", "--threads", "4",
                "--no-webui", "--offline"], inference_environment()
    base, binary, shards = strata_files()
    rocm = base / "ROCm-10.2"
    env = dict(inference_environment(), HSA_ENABLE_SDMA="0", AMD_OPT_FLUSH="0",
               TMPDIR=str(base/"work/tmp"), XDG_CACHE_HOME=str(base/"work/cache"),
               LD_LIBRARY_PATH=f"{rocm}/_rocm_sdk_core/lib:{rocm}/_rocm_sdk_libraries/lib",
               ROCBLAS_TENSILE_LIBPATH=str(rocm/"_rocm_sdk_libraries/lib/rocblas/library"))
    return [str(binary/"unbiased-strata"), "--engine", str(binary/"strata-poly"), "-m", str(shards[0]),
            *endpoint, "--threads", "4", "--chat-template-kwargs", '{"enable_thinking":false}', "--",
            "--model", str(shards[0]), "--max-context", "4096", "--kv", "q8_0", "--vram-reserve-mib", "2048",
            "--resident-budget-gib", "0", "--cache-bias", "0"], env


@dataclass
class SystemLoad:
    cpu: float | None
    gpu: int | None
    used_gib: float | None
    total_gib: float | None

    def label(self):
        cpu = "—" if self.cpu is None else f"{self.cpu:.0f}%"
        gpu = "—" if self.gpu is None else f"{self.gpu}%"
        ram = "—" if self.used_gib is None else f"{self.used_gib:.1f}/{self.total_gib:.1f} GiB"
        return f"CPU {cpu}     GPU {gpu}     RAM {ram}"


class Performance:
    def __init__(self):
        self.previous = None
        self.gpu_file = next(Path("/sys/class/drm").glob("card[0-9]*/device/gpu_busy_percent"), None)

    def sample(self):
        cpu = gpu = used = total = None
        try:
            with open("/proc/stat") as f:
                times = [int(v) for v in f.readline().split()[1:9]]
            current = sum(times), sum(times[3:5])
            if self.previous and current[0] > self.previous[0]:
                busy = 1 - (current[1] - self.previous[1]) / (current[0] - self.previous[0])
                cpu = min(100, max(0, busy * 100))
            self.previous = current
        except (OSError, ValueError):
            pass
        if self.gpu_file:
            try:
                gpu = int(self.gpu_file.read_text())
            except (OSError, ValueError):
                pass
        try:
            lines = Path("/proc/meminfo").read_text().splitlines()
            mem = {key: int(value.split()[0]) for key, value in (line.split(":", 1) for line in lines)}
            total = mem["MemTotal"] / 1048576
            used = total - mem["MemAvailable"] / 1048576
        except (OSError, KeyError, ValueError):
            pass
        return SystemLoad(cpu, gpu, used, total)
