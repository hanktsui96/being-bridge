#!/bin/bash
# 將本機 whisper.cpp 的記憶體介面建到指定工作目錄，輸出 dylib 路徑。
set -eu
project=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
if [[ $# -gt 1 || $(uname -s) != Darwin ]]; then
    echo '用法：在 macOS 執行 bash scripts/build_m1_whisper.sh [工作目錄]' >&2
    exit 64
fi
source "$project/scripts/work_dir.sh"
prepare_work_dir "${1:-${BEING_BRIDGE_WORK:-$project/.build/m1}}"
prefix=${HOMEBREW_PREFIX:-/opt/homebrew}
whisper="$prefix/opt/whisper.cpp"
ggml="$prefix/opt/ggml"
source="$project/src/m1/whisper_bridge.cpp"
target="$work/libBeingBridgeWhisper.dylib"
check_work_outputs "$target"
for dep in "$whisper/include/whisper.h" "$whisper/lib/libwhisper.dylib" "$ggml/include/ggml-backend.h"; do
    [[ -r $dep ]] || { echo "缺少本機 whisper.cpp 或 ggml 開發檔：$dep" >&2; exit 1; }
done
if [[ ! -f "$target" || "$source" -nt "$target" || "$0" -nt "$target" ||
      "$whisper/include/whisper.h" -nt "$target" || "$whisper/lib/libwhisper.dylib" -nt "$target" ||
      "$ggml/include/ggml-backend.h" -nt "$target" ]]; then
    stage=$(mktemp "$work/tmp/whisper-bridge.XXXXXXXX")
    trap 'rm -f "$stage"' EXIT
    xcrun clang++ -O2 -Wall -Wextra -Werror -std=c++17 -dynamiclib "$source" \
        -I"$whisper/include" -I"$ggml/include" -L"$whisper/lib" -L"$ggml/lib" \
        -lwhisper -lggml -lggml-base -o "$stage"
    mv -f "$stage" "$target"
fi
printf '%s\n' "$target"
