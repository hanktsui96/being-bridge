# M0 真機音訊實驗

測試約一分鐘，會短暫播放本機合成的英語句子「Bridge test. Seven, not eleven.」，並切換 Mac 的輸出音量。請保持同一個預設輸出，確認已安裝 macOS 的 Daniel 英語聲音，然後從專案根目錄執行。

```sh
bash scripts/build_m0.sh
/usr/bin/python3 -B tests/run_m0.py
```

編譯產物、快取及合成參考檔放在專案內的 `.build/m0`。要使用其他目錄，請在兩個指令前設定同一個 `BEING_BRIDGE_WORK` 絕對路徑。每次實驗的量測紀錄放在專案的 `reports/`。

若 macOS 詢問是否允許錄製系統音訊，請在此次測試觸發的視窗為列出的探針「Being Bridge M0」或啟動它的宿主按「允許」。若先前已拒絕，可在「系統設定 → 隱私權與安全性 → 螢幕與系統音訊錄製」核對該項目的系統音訊權限，依系統提示重新開啟程式後重跑。這個探針只讀指定程序的音訊。

## 量測方式

- 播放器將同一段短句以 0.20 倍增益循環播放。探針鎖定其程序識別碼（PID），每個穩態測四秒。先記錄主音量歸零時系統自動採用的狀態，再分別設定「0% 且解除靜音」及「正常音量且靜音」，每次讀回實際設定。播放器的混音器歸零、暫停／恢復，以及工具的「只翻譯」原聲控制各自測量。
- 探針報告取樣格式、回呼次數、樣本數、非零數、峰值與均方根電平（RMS）。每 50 毫秒的 RMS 與已知參考檔比對。48 kHz 路徑另在記憶體比對每窗第一個有號樣本，時間對齊後計算相關係數。每次穩態有聲量測至少取 64 窗，兩種相關係數都須達 0.90。只有分數與電平寫入報告。
- 另開一次持續擷取，在同一個 tap 內切換正常、低音量與系統靜音。各區段避開切換邊界後與參考包絡比對，最後結束播放器，檢查探針是否回報來源結束。測試收尾時讀回系統音量及靜音狀態。
- `signal` 表示收到非零數位樣本，是否符合指定短句另看參考分數。`silence` 表示收到了樣本且全部為零。`no_callbacks`、`no_samples`、`format_error`、`permission_error` 與 `source_gone` 分別回報無回呼、無樣本、格式錯誤、明示的權限錯誤及來源結束。若在啟動階段等候系統回應，報告會保留最後階段與逾時狀態。

[已實測環境](../docs/M1.md#實測範圍)

## M1 即時字幕

前景啟動回歸測試會開啟一個新的字幕實例，等候語言選單載入，檢查字幕主視窗持續可見，再按該實例的紅色關閉鈕。需有此測試程序的 macOS 輔助使用權限。先依 M1 步驟建置本機 App，再從專案根目錄執行。[建置步驟](../docs/M1.md#從原始碼建置)

```bash
work=$(cd "${BEING_BRIDGE_WORK:-$PWD/.build/m1}" && pwd -P)
TMPDIR="$work/tmp/" CLANG_MODULE_CACHE_PATH="$work/cache" \
  xcrun clang -fobjc-arc -O2 -Wall -Wextra -Werror \
  -framework AppKit -framework ApplicationServices tests/m1_launch.m -o "$work/tmp/m1_launch"
"$work/tmp/m1_launch" "$work/Being Bridge.app"
```

[七句合成音與 30 分鐘播放測試](run_m1.py)沿用同一播放器與擷取路徑，記錄實際播放時刻以計算延遲。第一次測試以 macOS 的 Daniel、Sinji、Meijia、Kyoko、Yuna、Kanya 聲音產生音檔。`say -v '?'` 可列出已安裝的聲音。[操作命令](../docs/M1.md#重現與除錯)

使用 `/usr/bin/python3 -B tests/run_m1.py --quick --dense --asr auto --music` 可在七句之間保留約 0.9 秒停頓並加入固定合成配樂。配樂整段均方根電平比同長且包含停頓的語音低 20 分貝。拿掉 `--music` 可測無配樂版本。配對失敗、漏掉參考詞或顛倒指定時間的肯定與否定會回傳非零狀態。這項判定只針對參考句，仍應逐句看譯文。用 `BEING_BRIDGE_VOCABULARY` 設定命令列測試的專名提示，這不會修改圖形程式的偏好設定。

桌面字幕的原生測試會打開測試專用視窗，送入含數字與否定詞的字幕修訂，比對中文位置的像素、逐步揭露的文字、拖動後的鎖定狀態及歷史回看位置。測試也會讓後句搶先、讓前句的定稿晚到，並啟動測試子程序核對自然退出及手動暫停。最後一句的約十二秒停留按實際時間測量。

透明字幕框的回歸會從模式按鈕切換，拖動框內與右下角，比對縮放前後的視窗尺寸和字形像素，再重建字幕面板核對還原。如果測試程序沒有連上桌面，在測試執行檔後加上 `--offscreen` 可用 1440 × 900 點的模擬螢幕範圍執行。其他前景程式的實際點擊穿透與全螢幕疊放需在圖形桌面驗收。

```bash
work=$(cd "${BEING_BRIDGE_WORK:-$PWD/.build/m1}" && pwd -P)
export TMPDIR="$work/tmp/" CLANG_MODULE_CACHE_PATH="$work/cache"
xcrun clang -O2 -Wall -Wextra -Werror -fobjc-arc -mmacosx-version-min=14.2 -framework Cocoa \
  tests/m1_desktop_captions.m src/m1/CaptionLine.m src/m1/DesktopCaptions.m src/m1/DeckDisplay.m \
  -o "$work/tmp/m1_desktop_captions"
"$work/tmp/m1_desktop_captions"
```

Python 單元測試可直接從專案根目錄執行。

```sh
/usr/bin/python3 -B -m unittest discover -s tests -p 'test_*.py'
```

### Steam Deck 播放來源

將 `tests/steamdeck_audio.py` 和 Deck 端程式放到同一台 SteamOS 設備，在 Deck 指定可寫的工作目錄執行。測試建立獨立的 PipeWire 音訊服務，僅啟用軟體播放輸出。用三個頻率核對同時播放、單一來源隔離、預設輸出切換與來源結束，全程不更換日常桌面的音訊裝置。

```sh
python3 -B steamdeck_audio.py --helper "$HOME/.local/share/being-bridge/deck.py" --work "$PWD"
```

### Deck 旅行口譯

將本目錄的 `steamdeck_travel.py`、`steamdeck_travel_timing.py` 和 `steamdeck_conversation.py` 放進掌機安裝目錄的 `work`。在 Deck 桌面的終端機執行以下測試，系統的 Wi-Fi 狀態不受影響。第一個測試使用臨時設定及模擬翻譯服務，檢查操作和離線通訊。第二個測試需掌機模型完成部署，將一段授權短句依原速交給真實語音及文字模型，輸出初始化時間及句尾至各項結果的秒數。輸入為 16 kHz 單聲道 PCM16 WAV。

```sh
cd "$HOME/.local/share/being-bridge"
unshare -Urn sh -c 'ip link set lo up && python3 -B work/steamdeck_travel.py --app-dir . --work work'
unshare -Urn sh -c 'ip link set lo up && python3 -B work/steamdeck_travel_timing.py --app-dir . --wav work/fixtures/english.wav --source en --target zh'
gamescope --backend headless -w 1280 -h 800 -W 1280 -H 800 -- unshare -Urn sh -c 'ip link set lo up && python3 -B work/steamdeck_conversation.py --app-dir . --work work --fixtures work/fixtures --screenshot work/conversation.png'
```

計時程式依模型回報語言核對預期方向，分開記錄辨識和翻譯耗時。第三個測試在 1280 × 800 獨立 Gamescope 顯示與虛擬麥克風重播本地測句 `english.wav`、`travel-zh-meijia.wav`、`new-travel-yue.wav`、`new-travel-ja.wav`，檢查實際兩列文字、連續換人、語言組外的語音、暫停和收音中換語言。

在第三個指令加上 `--check voice` 可驗證文字預設靜音、四種譯音、播放中接話、關閉開關及簡繁互轉。此測試另需 `voice-mainland.wav`，使用 Tingting 朗讀「车票是七块钱，不是十一块」。測試把獨立喇叭的播放以 −12 dB 回送到測試麥克風，另一路同時送入下一位說話人的聲音。加上 `--check models` 會在實際對話框切換兩個已安裝的翻譯模型，以相同測句驗證譯文、模型服務及效能讀值。35B 的比較在掌機單獨運行，前一個工作階段先關閉。
