# Being Bridge

**[v0.3.1 預覽版](https://github.com/hanktsui96/being-bridge/releases/tag/v0.3.1)** · [下載原始碼 ZIP](https://github.com/hanktsui96/being-bridge/archive/refs/tags/v0.3.1.zip) · [下載原始碼 tar.gz](https://github.com/hanktsui96/being-bridge/archive/refs/tags/v0.3.1.tar.gz) · **[繁中安裝說明](https://github.com/hanktsui96/being-bridge/blob/v0.3.1/docs/M1.md#從原始碼建置)**

在 Mac 上把正在播放的聲音轉成原文與繁簡中文字幕。選取播放器或其他正在出聲的程式，字幕會浮在原視窗上方，也可以同時顯示繁體與簡體。

- 自動辨識語言，也可以手動指定。開啟雙模型複核時，兩份辨識有差異會一起顯示。
- 桌面字幕可保留上一句，閱讀時仍能直接操作下方的影片。
- 音訊擷取、辨識與翻譯都在本機執行。一般使用時不儲存錄音或逐字稿。

## 從原始碼開始

這是 `0.3.1` 原始碼預覽。完整字幕流程已在 Apple Silicon 的 Mac Studio、macOS 27.2 上實測。請先依說明準備本機模型和執行環境，再從專案根目錄建置。

```sh
bash scripts/run_m1.sh --build-app
```

開啟指令輸出位置的 **Being Bridge.app**。開始播放一段有聲內容，在 App 裡選取來源並按「開始」。[安裝與操作步驟](docs/M1.md)

## 目前範圍

英語、粵語、粵英混語、普通話、日語、韓語、泰語已有短句實測。自動語種辨識、數字和專名仍可能出錯。播放器自身若已把音訊歸零，字幕也會失去輸入。中文語音是後續階段。

[語言與實測範圍](docs/M1.md#實測範圍) · [測試方法](tests/README.md) · [第三方來源與授權](docs/SOURCES.md)

## 授權

Being Bridge 原始碼採 Apache License 2.0。App 圖示保留所有權利。第三方套件與模型依各上游授權使用。[原始碼授權](LICENSE) · [權利聲明](NOTICE) · [第三方授權紀錄](docs/SOURCES.md)

## English overview

Being Bridge is a macOS app for live, on-device captions. It captures a selected audio process and displays the original speech with Traditional and Simplified Chinese translations. The source preview uses separately installed local models and tools. [Build and test instructions](docs/M1.md)
