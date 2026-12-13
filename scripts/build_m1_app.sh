#!/bin/bash
# 使用現有的模型環境，建置字幕 App 與內附的音訊探針。
set -euo pipefail
if [[ $# -gt 1 || $(uname -s) != Darwin ]]; then
    echo '用法：在 macOS 執行 bash scripts/build_m1_app.sh [工作目錄]' >&2
    exit 64
fi
project=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
source "$project/scripts/work_dir.sh"
runtime_work=${1:-${BEING_BRIDGE_WORK:-$project/.build/m1}}
# 建置輸出可獨立放置，程式包仍使用原工作目錄的模型、快取及 Deck 設定。
prepare_work_dir "${BEING_BRIDGE_APP_BUILD_DIR:-$runtime_work}"
app="$work/Being Bridge.app"
work=$(cd -- "$runtime_work" && pwd -P)
export PATH="${HOMEBREW_PREFIX:-/opt/homebrew}/bin:$PATH"
runtime=${BEING_BRIDGE_PYTHON:-"$work/runtime/bin/python"}
probe=${BEING_BRIDGE_PROBE:-}
qwen=${BEING_BRIDGE_ASR_MODEL:-"$work/models/qwen-asr"}
whisper=${BEING_BRIDGE_WHISPER_MODEL:-"$work/models/ggml-large-v3-turbo.bin"}
whisper_lib=${BEING_BRIDGE_WHISPER_LIB:-"$work/libBeingBridgeWhisper.dylib"}
[[ -f $whisper_lib ]] || whisper_lib=''
ffmpeg=$(command -v ffmpeg) || { echo '找不到 ffmpeg。' >&2; exit 1; }
if [[ ! -x $runtime || ( -n $probe && ! -x $probe ) ]]; then
    echo '找不到本機 Python 環境或指定的音訊探針。請依 docs/M1.md 準備。' >&2
    exit 1
fi

if [[ -e $app || -L $app ]]; then
    if [[ -L $app || $(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Contents/Info.plist" 2>/dev/null) != local.beingbridge.captions ]]; then
        echo '目標已存在，且無法辨認為本專案程式包。' >&2
        exit 1
    fi
fi
stage=$(mktemp -d "$TMPDIR/app-build.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
bundle="$stage/Being Bridge.app"
res="$bundle/Contents/Resources"
mkdir -p "$bundle/Contents/MacOS" "$res/m1"
cp "$project/src/m1/Info.plist" "$bundle/Contents/Info.plist"
cp "$project"/src/m1/*.py "$res/m1/"
install -m 755 "$project/src/steamdeck/connect" "$res/deck-connect"
# 記住在本機使用的工作目錄、模型及可執行檔路徑。
/usr/bin/python3 -B - "$res/settings.plist" "$work" "$runtime" "$probe" "$(dirname "$ffmpeg")" "$qwen" "$whisper" "$whisper_lib" <<'PY'
import os
import plistlib
import sys
from pathlib import Path
keys = ("Work", "Python", "Probe", "Tools", "Qwen", "Whisper", "WhisperLibrary")
settings = dict(zip(keys, (os.path.abspath(p) if p else "" for p in sys.argv[2:])))
port = int(os.environ.get("BEING_BRIDGE_OLLAMA_PORT", "11434"))
if not 0 < port < 65536:
    raise SystemExit("本機 Ollama 連接埠無效。")
settings["OllamaPort"] = str(port)
with Path(sys.argv[1]).open("wb") as output:
    plistlib.dump(settings, output)
PY
# 輸入內容相同便沿用已簽署的 bundle，保留穩定的本機身分。
(
    cd "$project"
    shasum -a 256 scripts/build_m1_app.sh scripts/build_m0.sh src/m0/tap.m src/m0/pcm_stream.{c,h} src/m0/Info.plist \
        src/m1/*.m src/m1/*.h src/m1/Info.plist src/m1/*.py src/m1/assets/BeingBridge.png src/steamdeck/connect
    cd "$res"
    shasum -a 256 settings.plist
) | shasum -a 256 | cut -d ' ' -f 1 > "$res/build-id"
if cmp -s "$res/build-id" "$app/Contents/Resources/build-id" && codesign --verify --deep --strict "$app" 2>/dev/null; then
    printf '%s\n' "$app"
    exit 0
fi
# 語言代碼來自本次打包的辨識器。啟動選單不必等 Python 子程序或模型就緒。
"$runtime" -I -B - "$res/m1" "$res/languages.plist" <<'PYLANG'
import plistlib
import sys
sys.path.insert(0, sys.argv[1])
from asr import QWEN_LANGUAGES, WHISPER_LANGUAGES

qwen, whisper = set(QWEN_LANGUAGES), set(WHISPER_LANGUAGES)
if not qwen or not whisper:
    raise SystemExit("辨識器語言清單不能為空。")
with open(sys.argv[2], "wb") as output:
    plistlib.dump({"auto": sorted(qwen | whisper), "qwen": sorted(qwen), "whisper": sorted(whisper)}, output)
PYLANG
if [[ -z $probe ]]; then
    bash "$project/scripts/build_m0.sh" --probe-only "$stage/probe" >&2
    mkdir -p "$bundle/Contents/Helpers"
    mv "$stage/probe/Being Bridge M0.app" "$bundle/Contents/Helpers/"
fi
icon_source="$project/src/m1/assets/BeingBridge.png"
prior_app="$work/Being Bridge.app"
if [[ -d $app ]]; then prior_app="$app"; fi
prior_icon="$prior_app/Contents/Resources/BeingBridge.icns"
# 本機更新只改程式時，沿用已簽章、且內嵌原始 1024px PNG 的整套圖示。
if [[ -f $prior_icon ]] && codesign --verify --strict "$prior_app" 2>/dev/null &&
    /usr/bin/python3 -B - "$icon_source" "$prior_icon" <<'PY'
from pathlib import Path
import sys
png, icns = (Path(arg).read_bytes() for arg in sys.argv[1:])
element = b"ic10" + (len(png) + 8).to_bytes(4, "big") + png
sys.exit(0 if element in icns else 1)
PY
then
    cp "$prior_icon" "$res/BeingBridge.icns"
else
    iconset="$stage/BeingBridge.iconset"
    mkdir "$iconset"
    for points in 16 32 128 256 512; do
        name="icon_${points}x${points}"
        /usr/bin/sips -z "$points" "$points" "$icon_source" --out "$iconset/$name.png" >/dev/null
        pixels=$((points * 2))
        /usr/bin/sips -z "$pixels" "$pixels" "$icon_source" --out "$iconset/$name@2x.png" >/dev/null
    done
    /usr/bin/iconutil -c icns "$iconset" -o "$res/BeingBridge.icns"
fi
xcrun clang -O2 -Wall -Wextra -Werror -fobjc-arc -mmacosx-version-min=14.2 -framework Cocoa -framework QuartzCore \
    "$project"/src/m1/*.m -o "$bundle/Contents/MacOS/BeingBridgeCaptions"
codesign --force --sign - "$bundle" >&2
codesign --verify --deep --strict "$bundle"
# 整包完成且簽章通過才替換，避免 Finder 在更新途中讀到一半的程式。
/usr/bin/python3 -B - "$bundle" "$app" <<'PY'
import ctypes
import os
import sys
source, target = sys.argv[1:]
if os.path.exists(target):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(source), os.fsencode(target), 0x2) != 0:  # macOS RENAME_SWAP
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
else:
    os.rename(source, target)
PY
printf '%s\n' "$app"
