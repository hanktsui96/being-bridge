"""播放音訊 → 本機原文、繁體及簡體字幕。"""
import argparse
import json
import math
import os
import queue
import select
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import replace
from pathlib import Path

from asr import QWEN_LANGUAGES, WHISPER_LANGUAGES
from recognition import Recognizers, language_code
from segments import FRAME, RATE, MAX_FRAMES, Segmenter
from translate import Translator
from review import compare_sources, confirms_name, mixed_word


def pcm_frames(pipe):
    """輸入停止送樣本時仍定期喚醒控制迴圈，方便停止、顯示狀態及計時。"""
    tail = b""
    width = FRAME * 2
    while True:
        if not select.select([pipe], [], [], 0.25)[0]:
            yield None
            continue
        block = os.read(pipe.fileno(), 32768)
        if not block:
            return
        data = tail + block
        end = len(data) - len(data) % width
        for start in range(0, end, width):
            yield data[start:start + width]
        tail = data[end:]


class Pending:
    """確定片段優先；舊草稿可取代，超載時只保留最近三個確定片段。"""
    def __init__(self):
        self.lock = threading.Condition()
        self.finals = deque()
        self.draft = None
        self.closed = False

    def put(self, item, partial=False):
        with self.lock:
            if self.closed:
                return
            lost = None
            if partial:
                self.draft = item
            else:
                self.draft = None
                if len(self.finals) == 3:
                    lost = self.finals.popleft()
                self.finals.append(item)
            self.lock.notify()
            return lost

    def get(self):
        with self.lock:
            self.lock.wait_for(lambda: self.finals or self.draft is not None or self.closed)
            if self.finals:
                return self.finals.popleft()
            item, self.draft = self.draft, None
            return item

    def close(self, discard=False):
        with self.lock:
            self.closed = True
            self.draft = None
            if discard:
                self.finals.clear()
            self.lock.notify_all()

    def depth(self):
        with self.lock:
            return len(self.finals)


class SupersededTranslation(Exception):
    """結束已過時的串流，讓翻譯執行緒接手新的原文。"""


class Session:
    def __init__(self, args, output):
        self.args, self.output = args, output
        self.stop = threading.Event()
        self.lock = threading.RLock()
        self.start = None
        self.audioq, self.transq, self.reviewq = Pending(), Pending(), Pending()
        self.count = dict(segments=0, drafts=0, originals=0, finals=0, reviews=0, dropped=0,
                          asr_errors=0, translation_errors=0, review_errors=0)
        self.max_queue_lag_s = 0
        self.closed_draft_through = 0
        self.draft_meta = self.confirmed_meta = None
        self.engines = self.translator = None

    def emit(self, event, **fields):
        with self.lock:
            elapsed = round(time.monotonic() - self.start, 3) if self.start is not None else 0
            data = dict(event=event, time_s=elapsed, **fields)
            if event == "caption":
                data["lag_s"] = round(elapsed - fields["end_s"], 3)
            if self.args.json:
                print(json.dumps(data, ensure_ascii=False), file=self.output, flush=True)
            elif event == "caption":
                content = "  |  ".join(str(fields[k]) for k in
                                      ("source", "traditional", "simplified", "alternate", "message") if fields.get(k))
                print(f'[{fields["id"]} {fields["phase"]}] {content}', file=self.output, flush=True)
            elif event in ("status", "ready", "error", "summary"):
                print(fields.get("message", event), file=self.output, flush=True)

    def note(self, name):
        with self.lock:
            self.count[name] += 1

    def stats(self, event):
        with self.lock:
            self.emit(event, asr_queue=self.audioq.depth(), translation_queue=self.transq.depth(),
                      review_queue=self.reviewq.depth(), max_queue_lag_s=round(self.max_queue_lag_s, 3),
                      **self.count)

    def overload(self, lost, stage):
        if lost is not None:
            self.note("dropped")
            self.emit("status", message=f"{stage}落後，已略過較早的工作。")

    def retract_draft(self, utterance, message):
        # 片段 ID 依收音順序遞增。先結束該草稿，再通知畫面移除；
        # 回傳得更晚的辨識或翻譯都必須在同一把鎖內檢查這個界線。
        with self.lock:
            self.closed_draft_through = max(self.closed_draft_through, utterance.id)
            self.emit("caption", phase="retracted", id=utterance.id, message=message,
                      start_s=round(utterance.start_s, 3), end_s=round(utterance.end_s, 3))

    def queue_audio(self, utterance):
        lost = self.audioq.put(utterance, utterance.draft)
        if lost is not None:
            self.retract_draft(lost, "此片段的原語辨識已因佇列滿載略過。")
            self.overload(lost, "原語辨識")

    def check_mixed_name(self, utterance, wav, text, language):
        """在定稿前核對漏掉的外文。辨識文字不會成為任何模型的提示。"""
        first = mixed_word(text)
        if not first or self.audioq.depth() or self.reviewq.depth():
            return text, None
        other = None
        try:
            engine, _ = self.engines.secondary("qwen", language)
            if not engine or not self.engines.models[engine].resident:
                return text, None
            other, _ = self.engines.decode(engine, wav)
            second = mixed_word(other)
            if second and second[2].endswith(first[2]) and len(second[2]) >= len(first[2]) + 2:
                # 只改變分析窗對齊，不刪音訊。積壓或逾時立即沿用初次結果。
                deadline = time.monotonic() + .65
                for ms in (20, 40, 30, 50):
                    if self.stop.is_set() or self.audioq.depth() or time.monotonic() >= deadline:
                        break
                    padded = replace(utterance, pcm=bytes(ms * RATE // 1000 * 2) + utterance.pcm)
                    retry, code = self.engines.decode("qwen", padded.wav())
                    if code == language and confirms_name(first, second, retry):
                        return retry, other
        except (OSError, ValueError, RuntimeError):
            pass  # 額外複核失敗不能丟掉原文。一般複核仍會回報不可用。
        return text, other

    def recognize(self):
        previous_key, previous_result = None, None
        while (utterance := self.audioq.get()) is not None and not self.stop.is_set():
            meta = dict(id=utterance.id, start_s=round(utterance.start_s, 3), end_s=round(utterance.end_s, 3))
            if not utterance.draft:
                with self.lock:
                    self.max_queue_lag_s = max(self.max_queue_lag_s, time.monotonic() - utterance.queued_at)
            try:
                wav = utterance.wav()
                engine = self.engines.select(utterance, wav)
                key = (utterance.id, utterance.end_s, len(utterance.pcm), engine)
                if key != previous_key:
                    previous_result = self.engines.decode(engine, wav)
                    previous_key = key
                text, language = previous_result
                if self.stop.is_set():
                    continue
                if not text.strip():
                    if not utterance.draft:
                        self.retract_draft(utterance, "此片段未辨識出原文。")
                    continue
                checked = None
                if self.args.verify and not utterance.draft and engine == "qwen" and language in ("zh", "yue"):
                    text, checked = self.check_mixed_name(utterance, wav, text, language)
                meta.update(source=text, language=language, recognizer=engine)
                if utterance.draft:
                    with self.lock:
                        if utterance.id <= self.closed_draft_through:
                            continue
                        self.draft_meta = meta
                        self.note("drafts")
                        self.emit("caption", phase="draft", **meta)
                else:
                    with self.lock:
                        self.closed_draft_through = max(self.closed_draft_through, utterance.id)
                        self.confirmed_meta = meta
                        self.note("originals")
                        self.emit("caption", phase="original", **meta)
                    if self.args.verify:
                        self.overload(self.reviewq.put((meta, wav, checked)), "第二模型複核")
                lost = self.transq.put((meta, utterance.draft), utterance.draft)
                if lost is not None:
                    self.emit("caption", phase="translation_skipped",
                              message="翻譯佇列滿載，這段只保留原文。", **lost[0])
                    self.overload(lost, "翻譯")
            except Exception as exc:
                self.note("asr_errors")
                if not utterance.draft:
                    self.retract_draft(utterance, "未能完成本機原語辨識。")
                self.emit("status", message=f"原語辨識失敗：{exc}")

    def translations(self):
        if self.translator is None and not self.stop.is_set():
            try:
                self.translator = Translator()
                self.translator.preload()
            except (OSError, ValueError, RuntimeError) as exc:
                self.emit("status", message=f"翻譯模型預載未完成，收到原文時會重試：{exc}")
        previous_key, previous_result = None, None
        while (item := self.transq.get()) is not None and not self.stop.is_set():
            meta, draft = item
            key = meta["id"], meta["source"]
            def stale():
                return draft and (meta["id"] <= self.closed_draft_through or self.draft_meta != meta)
            if stale():
                continue
            try:
                if self.translator is None:
                    self.translator = Translator()
                if previous_key != key:
                    def partial(trad, simp):
                        with self.lock:
                            if self.stop.is_set():
                                raise SupersededTranslation()
                            target, phase = meta, "draft" if draft else "translating"
                            if stale():
                                confirmed = meta["id"] <= self.closed_draft_through
                                target = self.confirmed_meta if confirmed else self.draft_meta
                                if not target or (target["id"], target["source"]) != key:
                                    raise SupersededTranslation()
                                phase = "translating" if confirmed else "draft"
                            self.emit("caption", phase=phase, traditional=trad, simplified=simp,
                                      partial=True, **target)
                    previous_result = self.translator.translate(meta["source"], on_partial=partial)
                    previous_key = key
                trad, simp = previous_result
                with self.lock:
                    if self.stop.is_set() or stale():
                        continue
                    if not draft:
                        self.note("finals")
                    self.emit("caption", phase="draft" if draft else "final",
                              traditional=trad, simplified=simp, **meta)
            except SupersededTranslation:
                continue
            except Exception as exc:
                if not draft:
                    self.note("translation_errors")
                    self.emit("caption", phase="translation_error", message=str(exc), **meta)

    def reviews(self):
        while (item := self.reviewq.get()) is not None and not self.stop.is_set():
            meta, wav, other = item
            try:
                engine, message = self.engines.secondary(meta["recognizer"], meta["language"])
                if not engine:
                    self.emit("caption", phase="review", review="skipped", message=message, **meta)
                    continue
                if not other:
                    other, _ = self.engines.decode(engine, wav)
                if not other:
                    raise ValueError("第二模型沒有辨識結果")
                if self.stop.is_set():
                    return
                review, reason = compare_sources(meta["source"], other)
                self.note("reviews")
                self.emit("caption", phase="review", review=review, message=reason, alternate=other, verifier=engine, **meta)
            except Exception as exc:
                self.note("review_errors")
                self.emit("caption", phase="review", review="unavailable", message=str(exc), **meta)

    def run(self):
        self.emit("status", message="正在載入本地辨識模型")
        self.engines = Recognizers(self.args.asr, self.args.language, self.args.verify,
                                   lambda message: self.emit("status", message=message))
        if self.stop.is_set():
            return
        if self.args.all_playback:
            stream = [self.args.probe, "--all-playback"]
            source = "Deck 全機播放聲音"
        elif self.args.system_audio:
            stream = [self.args.probe, "--stream", "--system-audio"]
            source = "Mac 全機播放聲音"
        else:
            stream = [self.args.probe, "--stream", str(self.args.pid)]
            source = "所選播放程序的聲音"
        if self.args.mute_source:
            stream.append("--mute-while-tapped")
        probe = subprocess.Popen(stream, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.probe = probe
        resampler = None
        stream_ended = False
        log = queue.Queue()
        def diagnostics():
            for line in probe.stderr:
                log.put(line.decode(errors="replace").strip())
            log.put(None)
        log_reader = threading.Thread(target=diagnostics, daemon=True)
        log_reader.start()
        workers = [threading.Thread(target=fn, daemon=True) for fn in
                   (self.recognize, self.translations, self.reviews)]
        try:
            rate = None
            while not self.stop.is_set():
                try:
                    line = log.get(timeout=.2)
                except queue.Empty:
                    continue
                if line is None:
                    raise RuntimeError("擷取探針已結束，請確認來源正在播放及系統音訊權限")
                if line.startswith("sample_rate="):
                    rate = int(float(line.split()[0].split("=")[1]))
                if line.startswith("status="):
                    raise RuntimeError("擷取無法開始：" + line)
                if line.startswith("phase=start_io"):
                    self.emit("status", message=f"正在開啟{source}。若 macOS 詢問，請允許系統音訊錄製")
                if line == "phase=streaming":
                    break
            if self.stop.is_set():
                return
            if not rate:
                raise RuntimeError("未收到擷取取樣率")
            resampler = subprocess.Popen(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-probesize", "32",
                 "-analyzeduration", "0", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0",
                 "-ar", "16000", "-ac", "1", "-f", "s16le", "-flush_packets", "1", "pipe:1"],
                stdin=probe.stdout, stdout=subprocess.PIPE)
            probe.stdout.close()
            for worker in workers:
                worker.start()
            self.start = time.monotonic()
            self.emit("ready", message=f"正在接收{source}", pid=self.args.pid, sample_rate=rate)
            segmenter = Segmenter()
            next_metrics = self.start + 10
            # 取樣時間只計有資料的部分。上游暫停送樣本時，記下恢復點，
            # 讓中斷後的字幕仍使用本次擷取的時鐘，亦不推遲前一句的時間。
            offsets = deque([(0, 0.0)])

            def capture_time(seconds):
                for boundary, shift in reversed(offsets):
                    if seconds >= boundary:
                        return seconds + shift
                return seconds

            def submit(item):
                if item is None:
                    return
                item.start_s = capture_time(item.start_s)
                item.end_s = capture_time(item.end_s)
                item.queued_at = time.monotonic()
                if not item.draft:
                    self.note("segments")
                self.queue_audio(item)

            last_frame_at = self.start
            last_voice_notice = self.start
            voice_was_quiet = False
            for frame in pcm_frames(resampler.stdout):
                now = time.monotonic()
                if self.stop.is_set() or (self.args.seconds and now - self.start >= self.args.seconds):
                    break
                if frame is None:
                    submit(segmenter.finish_after_gap(now - last_frame_at))
                else:
                    if now - last_frame_at >= .25:
                        submit(segmenter.finish_after_gap(now - last_frame_at))
                        boundary = segmenter.clock * FRAME / RATE
                        shift = now - self.start - boundary
                        if shift > offsets[-1][1]:
                            offsets.append((boundary, shift))
                        while len(offsets) > 1 and offsets[1][0] < boundary - MAX_FRAMES * FRAME / RATE:
                            offsets.popleft()
                    last_frame_at = now
                    submit(segmenter.push(frame))
                if frame is not None and segmenter.frames:
                    last_voice_notice = now
                    if voice_was_quiet:
                        self.emit("status", message="已收到音訊")
                    voice_was_quiet = False
                elif not voice_was_quiet and now - last_voice_notice > 3:
                    self.emit("status", message="等待來源語音" if frame is not None else "等待來源音訊樣本")
                    voice_was_quiet = True
                if now >= next_metrics:
                    self.stats("metrics")
                    next_metrics = now + 10
            else:
                if resampler.wait(timeout=3) and not self.stop.is_set():
                    raise RuntimeError("本機音訊重採樣失敗")
                stream_ended = True
            if not self.stop.is_set():
                submit(segmenter.finish())
        finally:
            if probe.poll() is None:
                probe.terminate()
            try:
                probe.wait(timeout=3)
            except subprocess.TimeoutExpired:
                probe.kill()
                probe.wait()
            log_reader.join(timeout=2)
            if resampler:
                resampler.stdout.close()
                if resampler.poll() is None:
                    resampler.terminate()
                resampler.wait(timeout=5)
            self.audioq.close(self.stop.is_set())
            if workers[0].ident is not None and not self.stop.is_set():
                workers[0].join()
            self.transq.close(self.stop.is_set())
            self.reviewq.close(self.stop.is_set())
            for worker in workers[1:]:
                if worker.ident is not None and not self.stop.is_set():
                    worker.join()
            if self.start is not None:
                self.stats("summary")
            failures = []
            while not log.empty():
                line = log.get()
                if line and line.startswith("status="):
                    failures.append(line[7:])
            if any(x not in ("stopped", "consumer_closed", "source_gone") for x in failures):
                raise RuntimeError("擷取結束：" + ", ".join(failures))
            if "source_gone" in failures:
                self.emit("status", message="所選播放程序已結束")
            elif stream_ended and probe.returncode and not self.stop.is_set():
                raise RuntimeError(f"{source}意外中斷（退出碼 {probe.returncode}），請檢查連線或音訊裝置後再按開始")


def main():
    parser = argparse.ArgumentParser(description="Being Bridge 本地雙語字幕")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pid", type=int)
    target.add_argument("--system-audio", action="store_true", help="Mac 的全機播放聲音")
    target.add_argument("--all-playback", action="store_true", help="Steam Deck 目前輸出的全機播放聲音")
    parser.add_argument("--asr", choices=("auto", "qwen", "whisper"), default="auto")
    parser.add_argument("--language", default="auto", help="auto 或來源語言代碼，例如 yue、ja、ko、th")
    parser.add_argument("--verify", action="store_true", help="用另一個本機模型複核確定原文")
    parser.add_argument("--mute-source", action="store_true")
    parser.add_argument("--seconds", default=0, type=float)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--probe", default=os.environ.get("BEING_BRIDGE_PROBE"))
    args = parser.parse_args()
    if args.pid is not None and args.pid <= 0:
        parser.error("播放程序 PID 必須為正整數")
    if args.all_playback and args.mute_source:
        parser.error("Deck 全機播放聲音不支援靜音原聲")
    if args.seconds < 0 or not math.isfinite(args.seconds):
        parser.error("擷取秒數必須為有限的非負數")
    if not args.probe or not Path(args.probe).is_file():
        parser.error("找不到音訊探針。請使用 Being Bridge 或本機啟動腳本")
    if args.asr == "qwen" and args.language != "auto" and language_code(args.language, "qwen") not in QWEN_LANGUAGES:
        parser.error("此來源語言請使用 --asr whisper，或選擇 Qwen 支援的語言碼")
    if args.language != "auto" and language_code(args.language, "whisper") not in WHISPER_LANGUAGES:
        parser.error("未知的來源語言代碼")
    # 模型函式庫的進度訊息不得混進逐行 JSON 字幕資料。
    output = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    session = Session(args, output)
    def cancel(*unused):
        session.stop.set()
        probe = getattr(session, "probe", None)
        if probe and probe.poll() is None:
            probe.terminate()
    signal.signal(signal.SIGINT, cancel)
    signal.signal(signal.SIGTERM, cancel)
    try:
        session.run()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        session.emit("error", message=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
