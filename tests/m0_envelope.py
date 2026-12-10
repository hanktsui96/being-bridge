"""以已知循環語音核對 M0 探針的 50 毫秒均方根包絡及稀疏波形。"""

import math
import struct
import wave
from pathlib import Path


def _read_reference(reference_wav: Path) -> tuple[int, list[int]]:
    with wave.open(str(reference_wav), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("expected a mono 16-bit PCM reference WAV")
        rate = wav.getframerate()
        frames = wav.getnframes()
        if not frames or rate < 20:
            raise ValueError("empty or invalid reference")
        samples = [s for (s,) in struct.iter_unpack("<h", wav.readframes(frames))]
        if len(samples) != frames:
            raise ValueError("incomplete reference")
        return rate, samples


def _envelope_phase(rate: int, samples: list[int], envelope: list[float]) -> tuple[int, float]:
    if any(not math.isfinite(level) or level < 0 for level in envelope):
        raise ValueError("RMS values must be finite and nonnegative")
    if len(set(envelope)) < 2:
        return 0, 0.0
    frames = len(samples)
    energy = [0]
    for sample in samples:
        energy.append(energy[-1] + sample * sample)

    mean = sum(envelope) / len(envelope)
    centered = [level - mean for level in envelope]
    norm = math.sqrt(sum(level * level for level in centered))
    # 每窗直接依原檔時間換算取樣位置；循環週期可含不滿 50 毫秒的尾端。
    edges = [round(i * rate / 20) for i in range(len(envelope) + 1)]
    widths = [end - start for start, end in zip(edges, edges[1:])]

    def correlation(phase: int) -> float:
        sums = []
        for edge in edges:
            cycle, offset = divmod(phase + edge, frames)
            sums.append(cycle * energy[-1] + energy[offset])
        levels = [math.sqrt((end - start) / width)
                  for start, end, width in zip(sums, sums[1:], widths)]
        average = sum(levels) / len(levels)
        deltas = [level - average for level in levels]
        scale = norm * math.sqrt(sum(x * x for x in deltas))
        if not scale:
            return 0.0
        return sum(x * y for x, y in zip(centered, deltas)) / scale

    # 初掃每 2 毫秒，再在最高分附近逐個取樣細調。加上前後循環的起點。
    step = max(1, round(rate * 0.002))
    phase = max(range(0, frames, step), key=correlation)
    phase = max(range(phase - step, phase + step + 1), key=correlation)
    return phase, min(1.0, max(-1.0, correlation(phase)))


def match_reference(reference_wav: Path, envelope: list[float]) -> float:
    """回傳最佳循環相位的 Pearson 相關係數；固定或空包絡回傳 0。"""
    rate, samples = _read_reference(reference_wav)
    _, score = _envelope_phase(rate, samples, envelope)
    return score


def reference_scores(reference_wav: Path, envelope: list[float], checkpoints: list[float]) -> tuple[float, float]:
    """回傳包絡及稀疏波形兩個分數。限 48 kHz，每個完整 50 ms 窗各取第一個有號樣本。"""
    if len(envelope) != len(checkpoints) or any(not math.isfinite(s) for s in checkpoints):
        raise ValueError("expected one finite signed sample per complete 50 ms window")
    rate, samples = _read_reference(reference_wav)
    if rate != 48000:
        raise ValueError("signed checkpoints require a 48000 Hz reference and capture")
    phase, score = _envelope_phase(rate, samples, envelope)
    if not score or len(set(checkpoints)) < 2:
        return score, 0.0
    mean = sum(checkpoints) / len(checkpoints)
    centered = [s - mean for s in checkpoints]
    norm = math.sqrt(sum(s * s for s in centered))

    def correlation(offset: int) -> float:
        expected = [samples[(offset + i * 2400) % len(samples)] for i in range(len(checkpoints))]
        average = sum(expected) / len(expected)
        deviations = [s - average for s in expected]
        scale = norm * math.sqrt(sum(s * s for s in deviations))
        return sum(x * y for x, y in zip(centered, deviations)) / scale if scale else 0.0

    # 僅容許相對包絡定位 ±1 毫秒的固定偏移，不逐窗調整配對位置。
    best = max(correlation(offset) for offset in range(phase - 48, phase + 49))
    return score, min(1.0, max(-1.0, best))
