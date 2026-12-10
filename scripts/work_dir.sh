# 正規化建置目錄並設定編譯用的暫存與快取。由 macOS 建置腳本引用。
prepare_work_dir() {
    local requested=${1%/} existing volume_name volume device
    if [[ $requested != /* || "$requested/" == */../* ]]; then
        printf '%s\n' '工作目錄須為絕對路徑，且不能包含 ..。' >&2
        return 64
    fi
    if [[ $requested == /Volumes/* ]]; then
        volume_name=${requested#/Volumes/}
        volume="/Volumes/${volume_name%%/*}"
        if [[ $requested == "$volume" || ! -d $volume || -L $volume ]] ||
            [[ $(stat -f %d "$volume") == "$(stat -f %d /Volumes)" ]]; then
            printf '工作目錄須位於已掛載磁碟的子目錄：%s\n' "$requested" >&2
            return 1
        fi
        existing=$requested
        while [[ ! -e $existing && ! -L $existing ]]; do existing=${existing%/*}; done
        device=$(stat -Lf %d "$existing") || return 1
        if [[ $device != "$(stat -f %d "$volume")" ]]; then
            printf '路徑離開指定的工作碟：%s\n' "$existing" >&2
            return 1
        fi
    fi
    mkdir -p -- "$requested" || return 1
    work=$(cd -- "$requested" && pwd -P) || return 1
    check_work_outputs "$work/tmp" "$work/cache" || return 1
    mkdir -p -- "$work/tmp" "$work/cache" || return 1
    export TMPDIR="$work/tmp/" CLANG_MODULE_CACHE_PATH="$work/cache"
}

# 工作目錄本身可連到自選位置。其下的建置輸出不得經連結改寫其他位置。
check_work_outputs() {
    local path
    for path in "$@"; do
        while [[ $path == "$work/"* ]]; do
            if [[ -L $path ]]; then
                printf '建置輸出路徑含有符號連結：%s\n' "$path" >&2
                return 1
            fi
            path=${path%/*}
        done
    done
}
