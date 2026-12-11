#!/bin/sh
set -eu
root=$1
menu="${XDG_DATA_HOME:-"$HOME/.local/share"}/applications"
desktop=$(xdg-user-dir DESKTOP)
mkdir -p "$menu"
for file in deck_layout.py deck_settings.py deck_overlay.py segments.py travel_engine.py travel_numbers.py \
    travel_recognizer.py travel_captions.py travel_models.py travel_speech.py travel_languages.py travel.css travel_ui.py BeingBridge.png deck.py
do
    mv "$file" "$root/$file"
done
mkdir -p "$root/voices"
for resource in tw-pinyin.tsv.gz McBopomofo-LICENSE.txt; do
    mv "voices/$resource" "$root/voices/$resource"
done
for mode in travel settings; do
    case "$mode" in
        travel) name='Being Bridge 旅行口譯'; name_cn='Being Bridge 旅行口译' ;;
        settings) name='Being Bridge 字幕設定'; name_cn='Being Bridge 字幕设置' ;;
    esac
    printf '#!/bin/sh\nexec /usr/bin/python3 -B "$(dirname -- "$0")/deck.py" --%s\n' "$mode" > "launch-$mode"
    chmod 755 "launch-$mode"
    mv "launch-$mode" "$root/launch-$mode"
    entry="local.beingbridge.$mode.desktop"
    cat > "$entry" <<EOF
[Desktop Entry]
Type=Application
Name=$name
Name[zh_CN]=$name_cn
Exec="$root/launch-$mode"
Icon=$root/BeingBridge.png
Terminal=false
Categories=Utility;
EOF
    chmod 755 "$entry"
    desktop-file-validate "$entry"
    mv "$entry" "$menu/$entry"
    if [ "$desktop" != "$HOME" ] && [ -d "$desktop" ] && [ ! -e "$desktop/$entry" ] && [ ! -L "$desktop/$entry" ]; then
        ln -s "$menu/$entry" "$desktop/$entry"
    fi
done
