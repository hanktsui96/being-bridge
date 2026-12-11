#!/bin/bash
# 無參數開 App。終端字幕可指定 --system-audio 或 --pid N。
set -eu
project=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
if [[ $(uname -s) != Darwin ]]; then
    echo '請在 macOS 執行 Being Bridge。' >&2
    exit 64
fi
source "$project/scripts/work_dir.sh"
prepare_work_dir "${BEING_BRIDGE_WORK:-$project/.build/m1}"
export XDG_CACHE_HOME="$work/cache" HF_HOME="$work/cache/huggingface"
export MPLCONFIGDIR="$work/cache/matplotlib" NUMBA_CACHE_DIR="$work/cache/numba"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export PYTHONDONTWRITEBYTECODE=1 TOKENIZERS_PARALLELISM=false
export BEING_BRIDGE_ASR_MODEL=${BEING_BRIDGE_ASR_MODEL:-"$work/models/qwen-asr"}
export BEING_BRIDGE_WHISPER_MODEL=${BEING_BRIDGE_WHISPER_MODEL:-"$work/models/ggml-large-v3-turbo.bin"}
if [[ $# -gt 0 && $1 != --build-app ]]; then
    bash "$project/scripts/build_m0.sh" --probe-only "$work" >&2
    export BEING_BRIDGE_PROBE="$work/Being Bridge M0.app/Contents/MacOS/BeingBridgeM0Probe"
    if [[ $1 == --list-sources ]]; then exec "$BEING_BRIDGE_PROBE" --list-sources; fi
fi
prefix=${HOMEBREW_PREFIX:-/opt/homebrew}
export PATH="$prefix/bin:$PATH"
if [[ -r "$prefix/opt/whisper.cpp/include/whisper.h" && -r "$prefix/opt/ggml/include/ggml-backend.h" ]]; then
    BEING_BRIDGE_WHISPER_LIB=$(bash "$project/scripts/build_m1_whisper.sh" "$work")
    export BEING_BRIDGE_WHISPER_LIB
fi
runtime=${BEING_BRIDGE_PYTHON:-"$work/runtime/bin/python"}
if [[ ! -x $runtime ]]; then
    echo '請依 docs/M1.md 準備 Python 環境，或以 BEING_BRIDGE_PYTHON 指定既有環境。' >&2
    exit 1
fi
if [[ ${1:-} = --build-app ]]; then exec bash "$project/scripts/build_m1_app.sh" "$work"; fi
if [[ $# -gt 0 ]]; then exec "$runtime" -B "$project/src/m1/live.py" "$@"; fi
bundle=$(bash "$project/scripts/build_m1_app.sh" "$work")
exec /usr/bin/open "$bundle"
