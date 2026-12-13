"""播放音訊 → 本機原文、繁體及簡體字幕。"""
import argparse
import copy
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
from concurrent.futures import Future, TimeoutError as ReviewTimeout
from dataclasses import dataclass, replace
from pathlib import Path

from asr import QWEN_LANGUAGES, WHISPER_LANGUAGES
from recognition import Recognizers, language_code
from segments import FRAME, RATE, MAX_FRAMES, SAMPLE_GAP_S, Segmenter
from sentences import SentenceBuffer
from simultaneous import StableSpeech, clean, extends, readable_pair
from translate import LocalServiceTimeout, Translator
from review import compare_sources, paused_name, possible_ending, resolve_source


def pcm_frames(pipe):
    """輸入停止送樣本時仍定期喚醒控制迴圈，方便停止、顯示狀態及計時。"""
    tail = b""
    width = FRAME * 2
    while True:
        if not select.select([pipe], [], [], 0.10)[0]:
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

    def get(self, timeout=None):
        with self.lock:
            if not self.lock.wait_for(lambda: self.finals or self.draft is not None or self.closed, timeout):
                raise queue.Empty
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


@dataclass
class ReviewJob:
    number: int
    engine: str
    wav: bytes
    future: Future
    cantonese: bool = False


def matching_pause(pause, utterance, engine, language):
    """限同語言、同模型、同片段，且停頓時的錄音必須是完整錄音的真前綴。"""
    if pause:
        prefix, model, code, name = pause
        if (prefix.id == utterance.id and model == engine and code == language
                and len(prefix.pcm) < len(utterance.pcm) and utterance.pcm.startswith(prefix.pcm)):
            return name
    return None


class DraftPacing:
    """只觀察辨識執行緒。模型變慢時留出時間給停頓、定稿與複核。"""
    def __init__(self):
        self.slow = 0
        self.last = None
        self.finished = 0

    def skip(self, item, now):
        if now - self.finished >= 2.5:
            self.slow = 0
        return bool(self.slow and item.draft and not item.near_end and self.last
                    and item.id == self.last[0] and item.end_s - self.last[1] < 2.1)

    def finish(self, item, start, now):
        self.last = item.id, item.end_s
        self.finished = now
        if now - start >= .85:
            self.slow = 2
        elif now - start <= .55:
            self.slow = max(0, self.slow - 1)


class Session:
    def __init__(self, args, output):
        self.args, self.output = args, output
        self.stop = threading.Event()
        self.lock = threading.RLock()
        self.start = None
        self.audioq, self.transq, self.reviewq = Pending(), Pending(), Pending()
        self.review_pending = None
        self.pacing = DraftPacing()
        self.simultaneous = StableSpeech() if getattr(args, "simultaneous", False) else None
        self.sentences = SentenceBuffer() if self.simultaneous or getattr(args, "sentences", False) else None
        self.preview_segment = 0
        self.cancelled_through = 0
        self.cue_number = 0
        self.count = dict(segments=0, drafts=0, originals=0, finals=0, reviews=0, corrections=0, dropped=0,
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
            elif event == "caption" and fields["phase"] != "review":
                content = "  |  ".join(str(fields[k]) for k in
                                      ("source", "traditional", "simplified", "message") if fields.get(k))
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
        if self.sentences:
            if self.simultaneous:
                with self.lock:
                    self.cancelled_through = max(self.cancelled_through, utterance.id)
                    if self.preview_segment == utterance.id and not self.sentences.pending:
                        self.cue_number += 1
                        self.preview_segment = 0
                        self.closed_draft_through = self.cue_number
                        self.draft_meta = None
                        self.emit("caption", phase="retracted", id=self.cue_number,
                                  start_s=utterance.start_s, end_s=utterance.end_s, message=message)
            return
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

    def begin_review(self, number, engine, wav):
        """停頓時提前辨識。只有片段編號、模型及每個音訊位元組都相同才沿用。"""
        job = self.review_pending
        if job is not None:
            if job.number == number and job.engine == engine and job.wav == wav:
                return job
            if not job.future.done():
                return None
        job = self.review_pending = ReviewJob(number, engine, wav, Future())
        self.reviewq.put(job)
        return job

    def verify_source(self, utterance, wav, primary, language, text, earlier=None):
        """在送出唯一一份定稿原文前決定是否修正。草稿和暫譯照常串流。"""
        engine, _ = self.engines.secondary(primary, language)
        if not engine:
            return text, dict(review="skipped")
        pending = self.begin_review(utterance.id, engine, wav)
        if pending is None:
            return text, dict(review="skipped")
        try:
            alternate, alternate_code = pending.future.result(timeout=.8)
            if not alternate.strip():
                return text, dict(review="retained", verifier=engine)
        except ReviewTimeout:
            return text, dict(review="timeout", verifier=engine)
        except Exception:
            self.note("review_errors")
            return text, dict(review="unavailable", verifier=engine)

        self.note("reviews")
        deadline = time.monotonic() + .65
        cantonese = (primary == "qwen" and language == "yue" and engine == "whisper"
                     and alternate_code == "zh" and self.engines.language == "auto")

        # 在粵語被第二模型轉述成國語且只有一般措辭不同時，避免進一步擠壓下一句。
        # 兩個模型仍完整辨識；數字、否定和外文分歧仍按原流程重聽。
        if (cantonese and self.pacing.slow and time.monotonic() - utterance.queued_at >= .85
                and compare_sources(text, alternate) == ("different", "原文")):
            return text, dict(review="retained", verifier=engine, alternate=alternate)

        def can_retry():
            return not self.stop.is_set() and not self.audioq.depth() and time.monotonic() < deadline

        # 只在重負載、粵英混語且第二模型遺漏整個外文詞時並行。兩個模型互不提供文字。
        confirmation = None
        if self.pacing.slow and cantonese and possible_ending(text, alternate) and can_retry():
            confirmation = Future()
            self.reviewq.put(ReviewJob(utterance.id, engine, wav, confirmation, cantonese=True))

        def replay(ms):
            if not can_retry():
                return None
            # 只改變分析窗對齊，整段語音都保留。辨識文字不作為模型提示。
            padded = replace(utterance, pcm=bytes(ms * RATE // 1000 * 2) + utterance.pcm)
            retry, code = self.engines.decode(primary, padded.wav())
            return retry if language == code else None

        def confirm_ending(candidate):
            # 僅在粵英混語缺少外文時按粵語再聽。與主模型共用原本的重聽時間。
            nonlocal alternate, confirmation
            if not can_retry():
                return False
            if confirmation is None:
                confirmation = Future()
                self.reviewq.put(ReviewJob(utterance.id, engine, wav, confirmation, cantonese=True))
            verified = confirmation.result(timeout=max(0, deadline - time.monotonic()))
            if compare_sources(candidate, verified)[0] != "agree" or not can_retry():
                return False
            alternate = verified
            return True

        try:
            selected, decision = resolve_source(text, alternate, replay, earlier,
                                                confirm_ending if cantonese else None)
        except ReviewTimeout:
            selected, decision = text, "retained"
        except Exception:
            # 額外重聽不能使原本可用的字幕消失。
            self.note("review_errors")
            selected, decision = text, "retained"
        if decision == "corrected":
            self.note("corrections")
        return selected, dict(review=decision, verifier=engine, alternate=alternate)

    def queue_translation(self, meta, draft):
        lost = self.transq.put((meta, draft), draft)
        if lost is not None:
            self.emit("caption", phase="translation_skipped",
                      message="翻譯佇列滿載，這段只保留原文。", **lost[0])
            self.overload(lost, "翻譯")

    def preview_sentence(self, meta, near_end):
        # 預覽不消耗待接的半句，也不挪用後面正式字幕的編號。
        # 即使新辨識還沒有可用的接續，也要阻止被否定的舊譯稍後上屏。
        with self.lock:
            if (self.draft_meta and self.preview_segment == meta["id"] and
                    not self.sentences.pending and not extends(self.draft_meta["source"], meta["source"])):
                self.draft_meta = None
        candidate = self.simultaneous.observe(meta, near_end)
        if not candidate or self.transq.depth() or self.audioq.depth():
            return
        if self.sentences.pending:
            ready = copy.copy(self.sentences).feed(dict(meta, source=candidate), time.monotonic())
            if not ready or ready[0]["segment_ids"][-1] != meta["id"]:
                return
            cue = ready[0]
        else:
            cue = dict(meta, source=candidate, segment_ids=[meta["id"]])
        with self.lock:
            if self.stop.is_set() or meta["id"] <= self.cancelled_through:
                return
            self.preview_segment = meta["id"]
            self.draft_meta = dict(cue, id=self.cue_number + 1)
            self.queue_translation(self.draft_meta, True)

    def publish_sentences(self, ready):
        for item in ready:
            # 拆出前文或合併兩段時，字幕編號仍按語音順序遞增。
            with self.lock:
                self.cue_number += 1
                meta = dict(item, id=self.cue_number)
                self.preview_segment = 0
                self.draft_meta = None
                self.confirmed_meta = meta
                self.closed_draft_through = self.cue_number
                self.note("originals")
                if self.args.json:
                    self.emit("caption", phase="original", **meta)
                self.queue_translation(meta, False)

    def recognition_inputs(self):
        buf = self.sentences
        while not self.stop.is_set():
            if buf and buf.pending:
                try:
                    item = self.audioq.get(timeout=max(0, buf.deadline - time.monotonic()))
                except queue.Empty:
                    self.publish_sentences(buf.flush())
                    continue
            else:
                item = self.audioq.get()
            if self.stop.is_set():
                return
            if item is None:
                if buf:
                    self.publish_sentences(buf.flush())
                return
            if buf:
                self.publish_sentences(buf.heard(item, time.monotonic()))
                if item.draft and not self.simultaneous and not (self.args.verify and item.near_end):
                    continue  # 僅讓停頓時的預先複核取得音訊。
            yield item

    def recognize(self):
        previous_key, previous_result = None, None
        pause = None
        for utterance in self.recognition_inputs():
            start = time.monotonic()
            if self.pacing.skip(utterance, start):
                continue
            meta = dict(id=utterance.id, start_s=round(utterance.start_s, 3), end_s=round(utterance.end_s, 3))
            if pause and pause[0].id != utterance.id:
                pause = None
            if not utterance.draft:
                with self.lock:
                    self.max_queue_lag_s = max(self.max_queue_lag_s, time.monotonic() - utterance.queued_at)
            try:
                wav = utterance.wav()
                engine = self.engines.select(utterance, wav)
                verify = self.args.verify and not utterance.draft
                # Qwen 的語種都有對應的 Whisper 語碼，可並行處理。
                # 若由 Whisper 主辨識，則等語碼確認後才決定是否能使用 Qwen。
                if self.args.verify and engine == "qwen" and (not utterance.draft or utterance.near_end):
                    other, _ = self.engines.secondary(engine, "auto")
                    if other:
                        self.begin_review(utterance.id, other, wav)
                key = (utterance.id, utterance.end_s, engine, utterance.pcm)
                if utterance.draft and key == previous_key:
                    continue  # 停頓和定時草稿可能涵蓋完全相同的聲音。
                if key != previous_key:
                    previous_result = self.engines.decode(engine, wav)
                    previous_key = key
                text, language = previous_result
                self.pacing.finish(utterance, start, time.monotonic())
                if self.stop.is_set():
                    continue
                if not text.strip():
                    if not utterance.draft:
                        self.retract_draft(utterance, "此片段未辨識出原文。")
                    continue
                if self.args.verify and utterance.draft and utterance.near_end:
                    name = paused_name(text)
                    if name:
                        pause = utterance, engine, language, name
                if verify:
                    earlier = matching_pause(pause, utterance, engine, language)
                    pause = None
                    text, review = self.verify_source(utterance, wav, engine, language, text, earlier)
                    if self.stop.is_set():
                        continue
                meta.update(source=text, language=language, recognizer=engine)
                if self.sentences:
                    if utterance.draft and self.simultaneous:
                        self.preview_sentence(meta, utterance.near_end)
                    elif not utterance.draft:
                        self.publish_sentences(self.sentences.feed(meta, time.monotonic(), utterance.hard_cut))
                    continue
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
                        if verify and self.args.json:
                            self.emit("caption", phase="review", **meta, **review)
                self.queue_translation(meta, utterance.draft)
            except Exception as exc:
                self.note("asr_errors")
                if not utterance.draft:
                    self.retract_draft(utterance, "未能完成本機原語辨識。")
                self.emit("status", message=f"原語辨識失敗：{exc}")

    def translations(self):
        if self.translator is None and not self.stop.is_set():
            try:
                self.translator = Translator(timeout=2)
                self.translator.preload()
            except (OSError, ValueError, RuntimeError) as exc:
                self.emit("status", message=f"翻譯模型預載未完成，收到原文時會重試：{exc}")
        retry_drafts_after = 0
        shown_id, shown = None, None
        previous_key, previous_result = None, None
        while (item := self.transq.get()) is not None and not self.stop.is_set():
            meta, draft = item
            key = meta["id"], meta["source"]
            def stale():
                if not draft:
                    return False
                if meta["id"] <= self.closed_draft_through:
                    return True
                if self.simultaneous and self.draft_meta:
                    return (meta["id"] != self.draft_meta["id"] or
                            not extends(meta["source"], self.draft_meta["source"]))
                return self.draft_meta != meta
            if stale():
                continue
            try:
                if self.translator is None:
                    if draft and time.monotonic() < retry_drafts_after:
                        continue
                    self.translator = Translator(timeout=2)
                    if stale():
                        continue
                if previous_key != key or (self.simultaneous and not draft):
                    def partial(trad, simp):
                        with self.lock:
                            if self.stop.is_set():
                                raise SupersededTranslation()
                            if self.simultaneous:
                                if stale():
                                    raise SupersededTranslation()
                                return  # 只藉串流取消過期工作，逐字結果不送到畫面。
                            target, phase = meta, "draft" if draft else "translating"
                            if stale():
                                confirmed = meta["id"] <= self.closed_draft_through
                                target = self.confirmed_meta if confirmed else self.draft_meta
                                if not target or (target["id"], target["source"]) != key:
                                    raise SupersededTranslation()
                                phase = "translating" if confirmed else "draft"
                            self.emit("caption", phase=phase, traditional=trad, simplified=simp,
                                      partial=True, **target)
                    # 最終翻譯只看確認過的完整原文，不把暫譯當成新的說話內容。
                    previous_result = self.translator.translate(
                        meta["source"], on_partial=partial if draft or not self.sentences else None)
                    previous_key = key
                trad, simp = previous_result
                with self.lock:
                    if self.stop.is_set() or stale():
                        continue
                    if self.simultaneous and draft:
                        pair = (clean(meta["source"]), clean(trad), clean(simp))
                        if not readable_pair(*pair, shown if shown_id == meta["id"] else None):
                            continue
                        shown_id, shown = meta["id"], pair
                        self.note("drafts")
                        self.emit("caption", phase="progress", traditional=pair[1], simplified=pair[2],
                                  **dict(meta, source=pair[0]))
                        continue
                    if not draft:
                        self.note("finals")
                    self.emit("caption", phase="draft" if draft else "final",
                              traditional=trad, simplified=simp, **meta)
            except SupersededTranslation:
                continue
            except Exception as exc:
                if isinstance(exc, LocalServiceTimeout):
                    # 只暫停嘗試草稿。定稿仍可立即重試並確認服務已經恢復。
                    self.translator = None
                    previous_key, previous_result = None, None
                    retry_drafts_after = time.monotonic() + 2
                if not draft:
                    self.note("translation_errors")
                    self.emit("caption", phase="translation_error", message=str(exc), **meta)

    def reviews(self):
        while (job := self.reviewq.get()) is not None and not self.stop.is_set():
            try:
                if job.cantonese:
                    job.future.set_result(self.engines.confirm_cantonese(job.wav))
                else:
                    job.future.set_result(self.engines.decode(job.engine, job.wav))
            except Exception as exc:
                job.future.set_exception(exc)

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
            segmenter = Segmenter(sentences=True, simultaneous=bool(self.simultaneous)) if self.sentences else Segmenter()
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
                    if now - last_frame_at >= SAMPLE_GAP_S:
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
    parser.add_argument("--verify", action="store_true", help="本機雙模型自動複核，有分歧時重聽並修正後翻譯")
    parser.add_argument("--mute-source", action="store_true")
    parser.add_argument("--seconds", default=0, type=float)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--simultaneous", action="store_true", help="邊聽邊譯，穩定片語先顯示，整句在背景複核")
    mode.add_argument("--sentences", action="store_true", help="等待整句複核完成後一次翻譯，不輸出草稿或逐字暫譯")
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
