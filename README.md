# Being Bridge

**[v0.5.7 原始碼預覽版](https://github.com/hanktsui96/being-bridge/releases/tag/v0.5.7)** · [下載 ZIP](https://github.com/hanktsui96/being-bridge/archive/refs/tags/v0.5.7.zip) · [下載 tar.gz](https://github.com/hanktsui96/being-bridge/archive/refs/tags/v0.5.7.tar.gz) · **[繁中安裝說明](https://github.com/hanktsui96/being-bridge/blob/v0.5.7/docs/M1.md#從原始碼建置)** · [更新內容](CHANGELOG.md)

上一版 **[v0.5.0 預覽版](https://github.com/hanktsui96/being-bridge/releases/tag/v0.5.0)** · [下載原始碼 ZIP](https://github.com/hanktsui96/being-bridge/archive/refs/tags/v0.5.0.zip) · [下載原始碼 tar.gz](https://github.com/hanktsui96/being-bridge/archive/refs/tags/v0.5.0.tar.gz) · **[繁中安裝說明](https://github.com/hanktsui96/being-bridge/blob/v0.5.0/docs/M1.md#從原始碼建置)**

在 Mac 上把正在播放的聲音轉成原文與繁簡中文字幕。預設接收全機播放聲音，包含通知。只想聽指定播放器時，先選「單一程式」再按「開始」。

## 0.5.7 即時雙語字幕

- 即時串流翻譯。中文一有結果就和相應的原文一起顯示。說話途中可能隨後文修正，換句或改口時會保留已有文字，等新譯文接上。
- 自動辨識語言，也可以手動指定。兩個模型有分歧時會在本機重聽。遇到粵英混語漏聽的英文詞，也會用粵語再次複核。確認修正後，原文和譯文一起更新。
- 控制窗可回看最近 60 段。按「回到即時」會跳到最新一句，並跟隨後續翻譯。
- 啟動時檢查本機模型檔案和翻譯服務。可在開始前填寫專名詞庫，或選用電影、遊戲、會議三種字幕樣式。
- 桌面字幕可保留上一句，也可切換「滑鼠穿透」與「透明字幕框」，拖動框的右下角即可連同文字縮放。
- 音訊擷取、辨識與翻譯都在本機執行。一般使用時不儲存錄音或逐字稿。

## 從原始碼開始

此版本提供原始碼，需要 Apple Silicon Mac、Xcode 和本機模型。已在 macOS 27.2 的 Mac Studio 上建置並驗證。請先依[繁中安裝說明](docs/M1.md#從原始碼建置)準備執行環境，再從專案根目錄建置。

```sh
bash scripts/run_m1.sh --build-app
```

開啟指令輸出位置的 **Being Bridge.app**，按「開始」並播放有聲內容。從 0.5.0 升級時可沿用相容的模型和執行環境。確認視窗標題顯示 0.5.7。[開始看字幕](docs/M1.md#開始看字幕)

## Steam Deck 實驗功能

在家模式下，Deck 播放遊戲或影片，Mac 在區網內辨識、翻譯，再把字幕送回掌機。選擇 Deck 時預設擷取目前輸出的全機聲音，也能切到單一播放程式。[Steam Deck 設定與操作](docs/STEAM_DECK.md)

Deck 另有開發中的離線旅行口譯。在掌機選兩種語言，輪流對著麥克風說話。上排顯示原文，下排逐步顯示譯文。預設只顯示文字，打開語音同傳可自動朗讀，支援大陸普通話、台灣國語、粵語及英語。畫面底部可切換本機翻譯模型並查看系統用量。[旅行口譯操作](docs/STEAM_DECK.md#旅行時面對面交談)

## 目前範圍

英語、粵語、粵英混語、普通話、日語、韓語、泰語已有短句實測。自動語種辨識、數字和專名仍可能出錯。播放器自身若已把音訊歸零，字幕也會失去輸入。Mac 版目前只輸出字幕。

[語言與實測範圍](docs/M1.md#實測範圍) · [測試方法](tests/README.md) · [第三方來源與授權](docs/SOURCES.md)

## 授權

Being Bridge 原始碼採 Apache License 2.0。App 圖示保留所有權利。第三方套件與模型依各上游授權使用。[原始碼授權](LICENSE) · [權利聲明](NOTICE) · [第三方授權紀錄](docs/SOURCES.md)

## English overview

Being Bridge is a macOS app for live, on-device captions. It captions system playback by default, including notifications. You can also select a single audio process before starting. It shows the original speech alongside Traditional and Simplified Chinese translations. Version 0.5.7 combines live streaming translation with automatic transcript review. The app displays the first translated words as they arrive and updates them in place as more speech comes in. To resume automatic scrolling after reading earlier captions, click 「回到即時」. The source preview requires a local build and separately installed models. [Build and test instructions](docs/M1.md)
