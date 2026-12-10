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
