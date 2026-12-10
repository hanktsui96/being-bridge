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

桌面字幕的原生測試會打開測試專用視窗，送入含數字與否定詞的字幕修訂，比對中文位置的像素、逐步揭露的文字、拖動後的鎖定狀態及歷史回看位置。測試也會讓後句搶先、讓前句的定稿晚到，並啟動測試子程序核對自然退出及手動暫停。最後一句的約十二秒停留按實際時間測量。

```bash
work=$(cd "${BEING_BRIDGE_WORK:-$PWD/.build/m1}" && pwd -P)
export TMPDIR="$work/tmp/" CLANG_MODULE_CACHE_PATH="$work/cache"
xcrun clang -O2 -Wall -Wextra -Werror -fobjc-arc -mmacosx-version-min=14.2 -framework Cocoa \
  tests/m1_desktop_captions.m src/m1/CaptionLine.m src/m1/DesktopCaptions.m \
  -o "$work/tmp/m1_desktop_captions"
"$work/tmp/m1_desktop_captions"
```

Python 單元測試可直接從專案根目錄執行。

```sh
/usr/bin/python3 -B -m unittest discover -s tests -p 'test_*.py'
```
