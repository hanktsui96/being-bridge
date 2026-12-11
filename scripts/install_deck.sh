#!/bin/bash
# 在 Mac 將程式與桌面入口安裝到已配對的 Deck。模型與使用者設定獨立存放。
set -euo pipefail
project=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
config=${BEING_BRIDGE_DECK_CONFIG:-"${BEING_BRIDGE_WORK:-$project/.build/m1}/deck.sshconfig"}
cd "$project"
COPYFILE_DISABLE=1 tar --format ustar -cf - -C src/steamdeck deck.py deck_layout.py deck_overlay.py \
    deck_settings.py travel_engine.py travel_numbers.py travel_recognizer.py travel_ui.py \
    travel_captions.py travel_models.py travel_speech.py travel_languages.py travel.css voices install-launchers.sh \
    -C "$project/src/m1" segments.py -C assets BeingBridge.png | \
    ssh -T -F "$config" -o BatchMode=yes -o StrictHostKeyChecking=yes being-bridge-deck '
        set -eu
        umask 077
        root="$HOME/.local/share/being-bridge"
        mkdir -p "$root/work"
        stage=$(mktemp -d "$root/work/install.XXXXXXXX")
        trap '\''rm -rf -- "$stage"'\'' EXIT
        tar -xf - -C "$stage"
        cd "$stage"
        sh install-launchers.sh "$root"
    '
