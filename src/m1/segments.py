"""從 16 kHz PCM 的播放時間分句。PCM 只保留在工作階段記憶體。"""
import io
import math
import wave
from array import array
from collections import deque
from dataclasses import dataclass

RATE = 16000
FRAME = 320  # 20 ms
VOICE_POWER = 32 ** 2  # PCM16 幀的均方能量門檻
FLOOR_STEP = 1.12  # 已辨認的背景每次微調最多增加約 0.5 dB
MAX_FRAMES = 500
HISTORY_FRAMES = 10
SAMPLE_GAP_S = .25  # 來源恢復時，從這個中斷長度開始另記音訊時間差
BACKGROUND_FRAMES = 25
FIRST_DRAFT_FRAMES = HISTORY_FRAMES + BACKGROUND_FRAMES  # 啟動時先收齊半秒背景
NEXT_PHRASE_FRAMES = 32  # 有了背景估計後，含句首緩衝 640 ms
FIRST_UPDATE_FRAMES = 20  # 首份草稿常只有一兩個詞，隔 400 ms 先補上後文
DRAFT_INTERVAL = 55  # 其後連續發聲時每 1.1 秒更新一次
END_QUIET_FRAMES = 27  # 540 ms
MUSIC_TAIL_FRAMES = 15  # 300 ms


@dataclass
class Utterance:
    id: int
    start_s: float
    end_s: float
    pcm: bytes
    draft: bool
    queued_at: float = 0
    near_end: bool = False
    hard_cut: bool = False

    def wav(self):
        output = io.BytesIO()
        with wave.open(output, "wb") as wav:
            wav.setparams((1, 2, RATE, 0, "NONE", ""))
            wav.writeframes(self.pcm)
        return output.getvalue()


class Segmenter:
    def __init__(self, sentences=False, simultaneous=False):
        self.simultaneous = simultaneous
        self.sentences = sentences or simultaneous
        self.history = deque(maxlen=HISTORY_FRAMES)
        self.frames = []
        self.power = []
        self.clock = self.number = self.voiced = self.last_voice = 0
        self.next_draft = 0
        self.background = deque(maxlen=BACKGROUND_FRAMES)
        self.threshold = VOICE_POWER

    @property
    def first_draft(self):
        return FIRST_DRAFT_FRAMES if self.number <= 1 else NEXT_PHRASE_FRAMES

    def background_level(self):
        """取最近半秒的音量範圍，排除兩端各兩幀的短暫起伏。"""
        levels = sorted(self.background)
        low, high = levels[2], levels[-3]
        if high <= VOICE_POWER:
            return VOICE_POWER
        if low > 900 ** 2 or high > 2048 ** 2 or high > 9 * low:
            return self.threshold

        estimate = 1.13 ** 2 * high
        if not self.frames or estimate <= self.threshold:
            return estimate
        # 連續配樂的音量起伏較平滑。避免把響亮的音節當成底音而切斷一句話。
        rms = [math.sqrt(p) for p in self.background]
        jumps = sorted(abs(a - b) for a, b in zip(rms, rms[1:]))
        peak = math.sqrt(high)
        if peak > 120 and (jumps[-3] > .18 * peak or jumps[-1] > .65 * peak):
            return self.threshold
        if self.number == 1 and len(self.frames) < FIRST_DRAFT_FRAMES and self.threshold == VOICE_POWER:
            return estimate
        # 片中才加入配樂，須先聽到明顯較響的語音和一段平穩的停頓才可大幅上調。
        if (estimate > 4 * self.threshold and max(self.power) >= 1.6 ** 2 * estimate
                and jumps[-3] < .15 * peak and jumps[-1] < .37 * peak):
            return estimate
        # 其餘情形維持安靜門檻，或讓已確認的底音每 100 ms 最多上升約 0.5 dB。
        if self.threshold == VOICE_POWER:
            return self.threshold
        return min(estimate, self.threshold * FLOOR_STEP)

    def adapt_threshold(self, power):
        self.background.append(power)
        # 第一份草稿前也檢查一次，避免播放器啟動時間偏移幾幀就錯過初始配樂。
        first = len(self.frames) == self.first_draft - 1 and self.threshold == VOICE_POWER
        if len(self.background) < BACKGROUND_FRAMES or (self.clock % 5 and not first):
            return
        threshold = self.background_level()
        # 微調只對新樣本生效，不能抹掉剛收到的輕聲。初始估計或底音突變才回看停頓。
        if self.frames and threshold > self.threshold and (
                len(self.frames) < self.first_draft or threshold > self.threshold * FLOOR_STEP):
            n = len(self.power)
            last = next((i + 1 for i in range(n - 1, -1, -1) if self.power[i] > threshold), 0)
            if last:
                # 不能用半秒的底音推翻更早的發聲，否則輕聲後半句可能整段消失。
                if n - last > BACKGROUND_FRAMES + MUSIC_TAIL_FRAMES:
                    return
                self.last_voice = self.start + last
                if n < self.first_draft:
                    # 升高門檻後，早先計入的配樂不能再湊足一段人聲。
                    self.voiced = min(self.voiced, sum(p > threshold for p in self.power))
            elif n < self.first_draft:  # 只允許撤掉尚未發出過草稿的前導底音。
                self.history.extend(zip(self.frames, self.power))
                self.frames.clear()
                self.power.clear()
            else:
                return
        self.threshold = threshold

    @property
    def end_quiet(self):
        # 短促的開頭可能只是停頓前的稱呼，稍等後半句。輕聲和配樂也留少許餘量。
        normal = 31 if self.sentences else END_QUIET_FRAMES  # 整句模式多留 80 ms 給句中換氣。
        if self.voiced < 12:
            return 36
        if self.threshold > VOICE_POWER or max(self.power, default=0) < 150 ** 2:
            return normal + 2
        return normal

    @property
    def padded_end(self):
        # 有配樂時多保留低聲量的尾音，避免較高的停頓門檻切掉字尾。
        return self.last_voice - self.start + (MUSIC_TAIL_FRAMES if self.threshold > VOICE_POWER else 6)

    def push(self, frame):
        self.clock += 1
        values = array("h", frame)
        power = sum(x * x for x in values) / len(values)
        self.adapt_threshold(power)
        voiced = power > self.threshold
        # 配樂中的單個弱拍不重置句尾計時。若下一幀仍高於門檻就繼續收音，樣本都保留。
        if (voiced and self.frames and self.threshold > VOICE_POWER
                and self.clock - self.last_voice > 3 and power < 1.12 ** 2 * self.threshold
                and self.power[-1] <= self.threshold):
            voiced = False
        if not self.frames:
            if not voiced:
                self.history.append((frame, power))
                return None
            self.number += 1
            self.frames = [data for data, _ in self.history]
            self.power = [level for _, level in self.history]
            self.history.clear()
            self.start = self.clock - len(self.frames) - 1
            self.next_draft = self.first_draft
            self.voiced = 0
        self.frames.append(frame)
        self.power.append(power)
        if voiced:
            self.last_voice = self.clock
            self.voiced += 1
        quiet = self.clock - self.last_voice
        n = len(self.frames)
        if (quiet >= END_QUIET_FRAMES and quiet >= self.end_quiet) or (not self.sentences and n >= 300 and quiet >= 15):
            return self.finish()
        # 整句模式中，短暫換氣也不會在長句中途提早切開。保留十秒的模型上限。
        if n >= MAX_FRAMES or (not self.sentences and n >= 375 and n % 5 == 0):
            cut = self.long_boundary()
            if cut is not None:
                return self.split_at(cut)
        # 短暫停頓先出可修訂的草稿，再等句尾。同音詞可保留前後文。
        # 軟體可在等候句尾時提早複核。配樂下須先收齊 15 幀尾音。
        draft_quiet = MUSIC_TAIL_FRAMES if self.threshold > VOICE_POWER else 8
        if n >= self.first_draft and self.voiced >= 8 and (n >= self.next_draft or quiet == draft_quiet):
            # 同傳需要在說話中途取得兩次相鄰辨識，不能等到句末才開始翻。
            interval = DRAFT_INTERVAL
            if self.simultaneous:
                interval = 25 if n < 150 else 36
            self.next_draft = n + (FIRST_UPDATE_FRAMES if n == self.first_draft else interval)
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
                         b"".join(self.frames[:cut]), False, hard_cut=True)
        self.start += cut
        self.frames = self.frames[cut:]
        self.power = self.power[cut:]
        if self.frames:
            self.number += 1
            self.next_draft = self.first_draft
            self.voiced = sum(p > self.threshold for p in self.power)
            self.last_voice = next((self.clock - i for i, p in enumerate(reversed(self.power))
                                    if p > self.threshold), self.start)
        return item

    def snapshot(self, draft):
        end = self.padded_end
        return Utterance(self.number, self.start * .02, self.last_voice * .02,
                         b"".join(self.frames[:end]), draft, near_end=draft and len(self.frames) >= end)

    def finish_after_gap(self, seconds_without_samples):
        # 播放器可保持開啟卻停止送樣本。用已過的靜音及等待時間判斷句尾，僅提交實收音訊。
        silent_frames = self.clock - self.last_voice + seconds_without_samples * RATE / FRAME
        item = self.finish() if self.frames and silent_frames >= self.end_quiet else None
        if seconds_without_samples >= SAMPLE_GAP_S:
            # 已跨過擷取時鐘的中斷點，舊的句首緩衝會讓新句被標在暫停之前。
            self.history.clear()
        return item

    def finish(self):
        item = self.snapshot(False) if self.frames and self.voiced >= 6 else None
        self.history.clear()
        if self.frames:
            # 短句距時也保留下一句的輕聲起頭，已提交的尾音不會再出現。
            rest = self.padded_end
            self.history.extend(zip(self.frames[rest:], self.power[rest:]))
        self.frames = []
        self.power = []
        return item
