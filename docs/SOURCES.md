# 參考來源

核對日期為 2026-12-10。[本專案的真機條件](M1.md#實測範圍)

## macOS 音訊與輸出

- Core Audio taps：https://developer.apple.com/documentation/coreaudio/capturing-system-audio-with-core-audio-taps
- Tap 原聲播放行為：https://developer.apple.com/documentation/coreaudio/catapmutebehavior
- 本地文字翻譯：https://developer.apple.com/documentation/translation/translationsession
- 檢查語言配對：https://developer.apple.com/documentation/translation/languageavailability
- 文字轉語音：https://developer.apple.com/documentation/avfaudio/avspeechsynthesizer

Core Audio taps 支援擷取時不向音訊硬件輸出原音。這不等於所有播放器內部靜音或所有系統輸出路線均已驗證。
Apple taps 範例頁的版本 metadata 與正文曾有不同標示，最低系統版本需按當前 SDK 的 API availability 及真機核對。
Apple Translation 在支援且已安裝的語言配對上執行本地翻譯；不能假定所有辨識語言都有對應翻譯模型。

## 語音辨識與文本翻譯候選

- Whisper：https://github.com/openai/whisper
- Whisper large-v3 模型卡：https://huggingface.co/openai/whisper-large-v3
- Apple MLX Whisper：https://github.com/ml-explore/mlx-examples/blob/main/whisper/README.md
- whisper.cpp：https://github.com/ggml-org/whisper.cpp
- Qwen3-ASR：https://github.com/QwenLM/Qwen3-ASR
- Qwen3-4B：https://huggingface.co/Qwen/Qwen3-4B

Whisper 內建 translate 目標是英文；turbo 未針對翻譯訓練。中文字幕需要另一個文本翻譯步驟。
Qwen3-ASR 官方列出 30 語言及 22 種中國方言／口音；支援名單不等於準確率保證，也不等於精確地區口音分類。
Qwen3-ASR 官方 streaming backend 與 Mac 上的可用實作需獨立核對；不把第三方移植視為已驗證。

## M1 本機模型與執行器

### Steam Deck 旅行口譯

離線譯音呼叫 SteamOS 的 eSpeak NG 1.52.0。大陸普通話、香港粵語及英語使用 `cmn`、`yue`、`en-us`。台灣國語把能確定讀音的字詞交給拼音語音，其餘交給普通話辭典。簡繁字形由系統 ICU 的 `uconv` 轉換。播放與收音透過 PipeWire 的 WebRTC 回音消除模組連接。[eSpeak NG 語音清單](https://github.com/espeak-ng/espeak-ng/blob/1.52.0/docs/languages.md) · [PipeWire 回音消除](https://docs.pipewire.org/page_module_echo_cancel.html)

台灣讀音取自小麥注音 McBopomofo 版本 `34fad8208fade9b6f99fe9961baaeb007c1f1bc4` 的 `BPMFBase.txt` 和 `BPMFMappings.txt`。重建工具校驗兩份資料及授權檔，保留 154,458 個讀音無歧義的字詞。讀音表隨附[原始 MIT 授權聲明](../src/steamdeck/voices/McBopomofo-LICENSE.txt)。[上游資料](https://github.com/openvanilla/McBopomofo/tree/34fad8208fade9b6f99fe9961baaeb007c1f1bc4/Source/Data) · [原始授權](https://github.com/openvanilla/McBopomofo/blob/34fad8208fade9b6f99fe9961baaeb007c1f1bc4/LICENSE.txt) · [重建工具](../scripts/build_deck_tw_lexicon.py)

較早的掌機原型曾採用 Whisper 多語 base 的 ggml 轉檔，來源 SHA-256 為 `60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe`。Whisper 原始碼與權重標示 MIT。該原型使用 pywhispercpp 1.5.1 的 Linux CPython 3.14 套件及 NumPy 2.3.5，各自的授權和隨附二進位公告須與其發行檔一併核對。[Whisper](https://github.com/openai/whisper#license) · [轉檔](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base.bin) · [pywhispercpp 1.5.1](https://pypi.org/project/pywhispercpp/1.5.1/) · [NumPy 2.3.5](https://pypi.org/project/numpy/2.3.5/)

AtomicChat 的量化模型卡列出 Apache-2.0，Pro-Strata 上游列出 MIT 及第三方聲明。Deck 現階段呼叫 SteamOS 既有的 eSpeak NG 朗讀，掌機套件標示 GPL-3.0-or-later。商業安裝包仍需按實際隨包提供的元件、模型、ROCm 執行庫及語音資料逐項保存授權與公告。[AtomicChat 模型卡](https://huggingface.co/AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF) · [Pro-Strata](https://github.com/Noriel-cb/Pro-Strata#licence--credits) · [eSpeak NG](https://github.com/espeak-ng/espeak-ng)

旅行版使用 Hy-MT3 1.8B Q4_K_M 和 Qwen3-ASR 0.6B Q6_K。Hy-MT3 是 Tencent 的官方量化檔，以 Apache-2.0 發布。Qwen3-ASR 基礎模型同為 Apache-2.0，使用 sakasegawa 為 speech.cpp 轉換的 GGUF 格式。兩套本機執行器 llama.cpp b13146 及 speech.cpp 0.16.0 均列 MIT。複製發行元件時須保留各自的授權及第三方聲明。[Hy-MT3 量化檔與授權](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/tree/02969629feae5b30a9c084179517a5de188f8862) · [Qwen 原始模型](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) · [Q6_K 轉檔](https://huggingface.co/sakasegawa/Qwen3-ASR-0.6B-GGUF/tree/e6744a19008a6296a361d58868077101e85d210b) · [llama.cpp](https://github.com/ggml-org/llama.cpp/releases/tag/b13146) · [speech.cpp](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.16.0)

### Studio

M1 模型及執行器另有對應來源。語音辨識使用 Qwen 與 OpenAI 發布的模型，分別由 MLX Audio 和 whisper.cpp 在 Studio 執行。文本翻譯經本機 Ollama。程式包引用工作碟上的現有權重。[Qwen3-ASR 模型卡](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) · [社群 MLX BF16 權重](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-bf16) · [MLX Audio](https://github.com/Blaizzy/mlx-audio) · [Whisper large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) · [Qwen3-14B](https://huggingface.co/Qwen/Qwen3-14B) · [Ollama 本機對話 API](https://docs.ollama.com/api/chat)

### 第三方授權紀錄

| 元件 | 授權與使用方式 |
| --- | --- |
| MLX Audio 0.6.9、MLX 0.32.5 | MIT。以本機 Python 套件載入辨識模型。[MLX Audio](https://pypi.org/project/mlx-audio/0.6.9/) · [MLX](https://pypi.org/project/mlx/0.32.5/) |
| whisper.cpp 1.9.6、ggml 1.1.1 | MIT。原始碼提供介接程式，建置時使用本機函式庫。[whisper.cpp](https://github.com/ggml-org/whisper.cpp/blob/v1.9.6/LICENSE) · [ggml](https://github.com/ggml-org/ggml/blob/v1.1.1/LICENSE) |
| FFmpeg | 授權隨建置選項而異。此次使用的可執行檔回報 GPL-3.0-or-later，由 Being Bridge 作為外部程序呼叫。[FFmpeg 授權說明](https://ffmpeg.org/legal.html) |
| Ollama | MIT。透過本機 API 執行翻譯。[Ollama 授權](https://github.com/ollama/ollama/blob/main/LICENSE) |
| Qwen3-ASR-1.7B、Qwen3-14B | Apache-2.0。使用社群轉換的 MLX 辨識權重及 Ollama 的 GGUF 翻譯權重。[Qwen3-ASR](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) · [MLX BF16](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-bf16) · [Qwen3-14B](https://huggingface.co/Qwen/Qwen3-14B) · [Ollama 權重](https://ollama.com/library/qwen3:14b) |
| Whisper large-v3-turbo | MIT。使用 whisper.cpp 提供的 GGML 權重。[OpenAI 模型卡](https://huggingface.co/openai/whisper-large-v3-turbo) · [GGML 檔案來源](https://huggingface.co/ggerganov/whisper.cpp) |

本機建置的 App 引用使用者另外安裝的執行環境及模型。Being Bridge 圖示由專案使用 ImageGen 生成，原稿由建置腳本轉成 App 圖示。[圖示原稿](../src/m1/assets/BeingBridge.png)

## 既有開源產品

- https://github.com/KazKozDev/live-translation
- https://github.com/glenau/marswind

M0 已唯讀核對兩個固定版本的程式、依賴與授權。比較結果與選用程序音訊擷取的理由見[上游評估](UPSTREAM_REVIEW.md)。

## 授權參考

- https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository
- https://www.apache.org/licenses/LICENSE-2.0
- https://opensource.org/license/mit
