"""以已授權的短句 WAV 原速送入掌機旅行管線，計到首個譯字及完成。"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time
import wave


def read_fixture(path, rate, width):
    with wave.open(str(path)) as wav:
        if wav.getparams()[:3] != (1, 2, rate):
            raise ValueError("測試音源須為 16 kHz 單聲道 PCM16 WAV。")
        pcm = wav.readframes(wav.getnframes())
    return pcm + bytes((-len(pcm)) % width + rate * 2)


def measure(args):
    sys.path.insert(0, str(args.app_dir.resolve()))
    from travel_engine import LANGUAGES, translate, translator
    from travel_languages import direction
    from travel_recognizer import QwenRecognizer
    from segments import FRAME, RATE, Segmenter

    cases = [(args.source, args.target, args.wav), *args.case]
    width = FRAME * 2
    fixtures = []
    for source, target, path in cases:
        if source not in LANGUAGES or target not in LANGUAGES or source == target:
            raise ValueError("請指定兩種不同的支援語言。")
        fixtures.append((source, target, Path(path).name, read_fixture(path, RATE, width)))
    preload = time.monotonic()
    with ExitStack() as resources:
        asr = QwenRecognizer(device=args.device)
        resources.callback(asr.close)
        asr_ready = time.monotonic()
        resources.enter_context(translator(device=args.device))
        print(json.dumps({"prepare_seconds": round(time.monotonic() - preload, 3),
                          "asr_prepare_seconds": round(asr_ready - preload, 3),
                          "device": args.device}), flush=True)
        for source_lang, target_lang, filename, pcm in fixtures:
            for repeat in range(1, args.runs + 1):
                segmenter, part = Segmenter(), None
                start = time.monotonic()
                for offset in range(0, len(pcm), width):
                    due = start + (offset + width) / (2 * RATE)
                    time.sleep(max(0, due - time.monotonic()))
                    item = segmenter.push(pcm[offset:offset + width])
                    if item and not item.draft:
                        part = item
                        break
                if part is None:
                    raise ValueError("此音源未產生有效語句。")
                end_voice = start + part.end_s
                asr_start = time.monotonic()
                source, detected = asr.transcribe(part.pcm)
                asr_end = time.monotonic()
                if len(detected) != 1 or direction(detected[0], (source_lang, target_lang)) != (source_lang, target_lang):
                    raise RuntimeError(f"{filename} 語種誤判 {detected}，預期 {source_lang}")
                if not source:
                    raise RuntimeError("語音辨識沒有產生原文。")
                first = None

                def token(text):
                    nonlocal first
                    if first is None and text.strip():
                        first = time.monotonic()

                result = translate(source, source_lang, target_lang, token)
                finished = time.monotonic()
                print(json.dumps({"run": repeat, "fixture": filename, "direction": f"{source_lang}-{target_lang}",
                                  "source": source, "translation": result,
                                  "asr_compute_s": round(asr_end - asr_start, 3),
                                  "translation_compute_s": round(finished - asr_end, 3),
                                  "from_speech_end_to_source_s": round(asr_end - end_voice, 3),
                                  "from_speech_end_to_first_translated_text_s": round(first - end_voice, 3),
                                  "from_speech_end_to_final_s": round(finished - end_voice, 3)},
                                 ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, required=True)
    parser.add_argument("--wav", type=Path, required=True, help="只傳入單一已授權的測試短句")
    parser.add_argument("--source", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--case", action="append", nargs=3, default=[], metavar=("SOURCE", "TARGET", "WAV"),
                        help="附加測試共用同一組已載入的模型")
    parser.add_argument("--runs", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--device", choices=("gpu", "cpu"), default="gpu", help="小型模型使用的裝置")
    measure(parser.parse_args())
