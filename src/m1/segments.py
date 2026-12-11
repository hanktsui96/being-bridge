"""從 16 kHz PCM 的播放時間分句。PCM 只保留在工作階段記憶體。"""
import io
import wave
from collections import deque
from dataclasses import dataclass
from array import array

RATE = 16000
FRAME = 320  # 20 ms
VOICE_POWER = 48 ** 2  # PCM16 幀的均方能量門檻
MAX_FRAMES = 500
FIRST_DRAFT_FRAMES = 48  # 含前置緩衝約 0.96 秒；定稿仍等待完整句尾。
END_QUIET_FRAMES = 40


@dataclass
class Utterance:
    id: int
    start_s: float
    end_s: float
    pcm: bytes
    draft: bool
    queued_at: float = 0

    def wav(self):
        output = io.BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, RATE, 0, "NONE", ""))
            wav.writeframes(self.pcm)
        return output.getvalue()


class Segmenter:
    def __init__(self):
        self.history = deque(maxlen=10)
        self.frames = []
        self.power = []
        self.clock = self.number = self.voiced = self.last_voice = 0
        self.next_draft = 0
        self.background = deque(maxlen=25)
        self.threshold = VOICE_POWER

    def adapt_threshold(self, power):
        """從半秒低且平穩的背景估算停頓門檻。保留原始樣本，不對聲音做增益。"""
        self.background.append(power)
        if len(self.background) < self.background.maxlen or self.clock % 5:
            return
        levels = sorted(self.background)
        if levels[-3] <= VOICE_POWER:
            self.threshold = VOICE_POWER
            return
        # 限制可學習的底音和起伏，避免以說話時的高能量抬高門檻。
        if levels[-3] > 320 ** 2 or levels[-3] > 9 * levels[2]:
            return
        threshold = max(VOICE_POWER, 1.28 ** 2 * levels[-3])
        if self.frames and threshold > self.threshold:
            # 背景可能在一句話之後才出現，回看剛才的停頓，避免多等半秒。
            n = len(self.power)
            last = next((i + 1 for i in range(n - 1, -1, -1) if self.power[i] > threshold), 0)
            if last:
                self.last_voice = self.start + last
            elif n < 35:  # 只允許撤掉尚未發出過草稿的前導底音。
                self.history.extend(zip(self.frames, self.power))
                self.frames.clear()
                self.power.clear()
            else:
                return
        self.threshold = threshold

    def push(self, frame):
        self.clock += 1
        values = array("h", frame)
        power = sum(x * x for x in values) / len(values)
        self.adapt_threshold(power)
        voiced = power > self.threshold
        if not self.frames:
            if not voiced:
                self.history.append((frame, power))
                return None
            self.number += 1
            self.frames = [data for data, _ in self.history]
            self.power = [level for _, level in self.history]
            self.history.clear()
            self.start = self.clock - len(self.frames) - 1
            self.next_draft = FIRST_DRAFT_FRAMES
            self.voiced = 0
        self.frames.append(frame)
        self.power.append(power)
        if voiced:
            self.last_voice = self.clock
            self.voiced += 1
        quiet = self.clock - self.last_voice
        n = len(self.frames)
        if quiet >= END_QUIET_FRAMES or (n >= 300 and quiet >= 15):
            return self.finish()
        if n >= 375 and n % 5 == 0:
            cut = self.long_boundary()
            if cut is not None:
                return self.split_at(cut)
        # 短暫停頓先出可修訂的草稿，再等句尾。同音詞可保留前後文。
        if (n >= self.next_draft or quiet == 11) and self.voiced >= 8 and n >= 35:
            self.next_draft = n + 125
            return self.snapshot(True)
        return None

    def long_boundary(self):
        """長段每 100 ms 檢查一次；有底噪時相對於本段較響的語音找停頓。"""
        n = len(self.power)
        typical_loud = sorted(self.power)[n * 4 // 5]
        # 相對於第 80 百分位 RMS 至少低約 18 dB，持續 200 ms 才提早切分。
        quiet_power = max(self.threshold, typical_loud * 0.12 ** 2)
        if max(self.power[-10:]) <= quiet_power:
            return n - 5
        if n < MAX_FRAMES:
            return None
        # 強制上限前若僅有較短停頓，取最近 1.5 秒中最安靜的 80 ms 中點。
        # 持續等強度發聲時沒有可靠切點，仍限制單次模型輸入長度。
        candidates = range(n - 4, n - 76, -1)
        quietest = min(candidates, key=lambda i: max(self.power[i:i + 4]))
        if max(self.power[quietest:quietest + 4]) <= quiet_power:
            return quietest + 2
        return n

    def split_at(self, cut):
        """前段取到切點，已收到的後段幀留給下一個 ID，交界不補音、不重疊。"""
        last_voice = next((i + 1 for i in range(cut - 1, -1, -1)
                           if self.power[i] > self.threshold), 0)
        item = Utterance(self.number, self.start * .02, (self.start + last_voice) * .02,
                         b"".join(self.frames[:cut]), False)
        self.start += cut
        self.frames = self.frames[cut:]
        self.power = self.power[cut:]
        if self.frames:
            self.number += 1
            self.next_draft = FIRST_DRAFT_FRAMES
            self.voiced = sum(p > self.threshold for p in self.power)
            self.last_voice = next((self.clock - i for i, p in enumerate(reversed(self.power))
                                    if p > self.threshold), self.start)
        return item

    def snapshot(self, draft):
        # 有配樂時多保留低聲量的尾音，避免較高的停頓門檻切掉字尾。
        padding = 15 if self.threshold > VOICE_POWER else 6
        end = self.last_voice - self.start + padding
        return Utterance(self.number, self.start * .02, self.last_voice * .02,
                         b"".join(self.frames[:end]), draft)

    def finish_after_gap(self, seconds_without_samples):
        # 播放器可保持開啟卻停止送樣本。用已過的靜音及等待時間判斷句尾，僅提交實收音訊。
        silent_frames = self.clock - self.last_voice + seconds_without_samples * RATE / FRAME
        if self.frames and silent_frames >= END_QUIET_FRAMES:
            return self.finish()
        return None

    def finish(self):
        item = self.snapshot(False) if self.frames and self.voiced >= 6 else None
        self.frames = []
        self.power = []
        self.history.clear()
        return item
