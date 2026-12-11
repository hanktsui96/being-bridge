#!/bin/bash
# 用法：bash scripts/build_m0.sh [--probe-only] [工作目錄]
# 僅建置。系統音訊授權在另外執行探針時才會用到。
set -eu

build_player=1
if [[ ${1:-} == --probe-only ]]; then
    build_player=0
    shift
fi
if [[ $(uname -s) != Darwin || $# -gt 1 ]]; then
    echo '請在 macOS 執行 bash scripts/build_m0.sh [--probe-only] [工作目錄]' >&2
    exit 64
fi
project_root=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
source "$project_root/scripts/work_dir.sh"
prepare_work_dir "${1:-${BEING_BRIDGE_WORK:-$project_root/.build/m0}}"
app="$work/Being Bridge M0.app"
probe="$app/Contents/MacOS/BeingBridgeM0Probe"
player="$work/m0_player"
check_work_outputs "$probe" "$app/Contents/Info.plist" "$app/Contents/_CodeSignature/CodeResources"

cd -- "$project_root"
cflags=(-O2 -Wall -Wextra -Wno-unused-parameter -Werror -fobjc-arc)
if [[ ! -x $probe || src/m0/tap.m -nt $probe || src/m0/pcm_stream.c -nt $probe || src/m0/pcm_stream.h -nt $probe ]] ||
    ! cmp -s src/m0/Info.plist "$app/Contents/Info.plist" ||
    ! codesign --verify --strict "$app" 2>/dev/null; then
    mkdir -p "$app/Contents/MacOS"
    xcrun clang "${cflags[@]}" -mmacosx-version-min=14.2 -framework Foundation -framework CoreAudio \
        -Wl,-sectcreate,__TEXT,__info_plist,src/m0/Info.plist src/m0/tap.m src/m0/pcm_stream.c -o "$probe"
    cp src/m0/Info.plist "$app/Contents/Info.plist"
    codesign --force --sign - "$app"
    codesign --verify --strict "$app"
fi
printf '探針：%s\n' "$probe"
if (( ! build_player )); then exit 0; fi
check_work_outputs "$player"
if [[ ! -x $player || tests/m0_player.m -nt $player ]]; then
    xcrun clang "${cflags[@]}" -mmacosx-version-min=14.2 -framework Foundation -framework AVFoundation \
        tests/m0_player.m -o "$player"
fi
printf '播放器：%s\n' "$player"
