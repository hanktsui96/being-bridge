#!/usr/bin/env python3
"""測試專用的音訊探針。按原速把 WAV 樣本送至標準輸出，不開啟播放或錄音裝置。"""
import json
import struct
import sys
import time
import wave


RATE = 16000
FRAMES = RATE // 50
GAIN = .2  # 與 tests/m0_player.m 相同。


def stream(source, output, seconds):
    if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, RATE):
        raise ValueError("測試音檔必須是 16 kHz 單聲道 PCM16")
    if not source.getnframes() or not 0 < seconds <= 3600:
        raise ValueError("空音檔或測試時長無效")
    started = time.monotonic()
    sent = 0
    # 在指定時間送完所有樣本，自然結束輸入，讓重採樣器先排空輸出。
    total = round(seconds * RATE)
    while sent < total:
        if source.tell() == source.getnframes():
            source.rewind()
        # 只允許完整讀完後循環。截斷的檔案不能用重複前半段來補齊。
        count = min(FRAMES, total - sent, source.getnframes() - source.tell())
        pcm = source.readframes(count)
        if count <= 0 or len(pcm) != count * 2:
            raise ValueError("測試音檔缺少樣本")
        samples = struct.unpack(f"<{count}h", pcm)
        floats = struct.pack(f"<{count}f", *(s * (GAIN / 32768) for s in samples))
        sent += count
        time.sleep(max(0, started + sent / RATE - time.monotonic()))
        output.write(floats)
        output.flush()


def main():
    if (len(sys.argv) != 3 or sys.argv[1] != "--stream" or not sys.argv[2].isdigit()
            or sys.stdin.isatty() or sys.stdout.isatty()):
        return 2
    print(f"sample_rate={RATE}", file=sys.stderr, flush=True)
    print("phase=streaming", file=sys.stderr, flush=True)
    # 等字幕程序回報就緒，父程序才會傳入這一輪的測試音檔。
    spec = json.loads(sys.stdin.readline())
    with wave.open(spec["path"], "rb") as source:
        stream(source, sys.stdout.buffer, spec["seconds"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        # 字幕程序正常結束時會關閉讀取端。
        sys.stdout = None
