#!/bin/bash
# 相容 macOS 隨附的 Bash 3.2；只讀診斷，不安裝、不錄音、不連網。
set -u

show_help() {
    cat <<'HELP'
用法：bash scripts/check_environment.sh [--help]

檢查 macOS、執行架構、晶片、記憶體、專案磁碟空間與開發工具。
可從任何目錄執行；磁碟空間以此腳本的專案目錄為準。
只輸出到終端機，不自行保存硬體資料；可選命令僅檢查是否存在。
不安裝軟件、不使用 sudo、不更改系統設定、不連網、不擷取或播放音訊。

退出碼：
  0   原生 macOS arm64 的基礎檢查通過。
  1   專案目錄無法讀取，或目標平台的必要檢查／開發工具缺失。
  2   不是原生 macOS arm64；仍會列出可取得的診斷資訊。
  64  參數不支援。

通過只表示基礎環境可見，不代表音訊權限、模型效能或相容性已驗證。
HELP
}

if [ "$#" -gt 1 ]; then
    printf '%s\n' '參數不支援；請使用 --help 查看用法。' >&2
    exit 64
fi
if [ "$#" -eq 1 ]; then
    case "$1" in
        --help|-h) show_help; exit 0 ;;
        *) printf '%s\n' '參數不支援；請使用 --help 查看用法。' >&2; exit 64 ;;
    esac
fi

task_script_dir=$(CDPATH= cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd -P) || {
    printf '%s\n' '無法讀取腳本所在目錄。' >&2
    exit 1
}
task_project_dir=$(CDPATH= cd -- "$task_script_dir/.." && pwd -P) || {
    printf '%s\n' '無法讀取專案目錄。' >&2
    exit 1
}

task_os=$(uname -s 2>/dev/null) || task_os='未知'
task_arch=$(uname -m 2>/dev/null) || task_arch='未知'
task_missing=0
task_target=0
task_developer_dir=''

printf '%s\n' 'Being Bridge｜本機環境診斷（只讀）'
printf '平台：%s / %s\n' "$task_os" "$task_arch"

if [ "$task_os" = 'Darwin' ]; then
    if [ "$task_arch" = 'arm64' ]; then
        task_target=1
        printf '%s\n' '執行模式：Apple Silicon 原生 arm64。'
    else
        task_arm64_capable=$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null) || task_arm64_capable=''
        if [ "$task_arm64_capable" = '1' ]; then
            printf '%s\n' '執行模式：非原生 arm64；硬體支援 arm64，請用原生終端機重跑。'
        else
            printf '%s\n' '執行模式：不是本專案目前的原生 arm64 目標。'
        fi
    fi

    task_macos=$(/usr/bin/sw_vers -productVersion 2>/dev/null) || task_macos=''
    task_build=$(/usr/bin/sw_vers -buildVersion 2>/dev/null) || task_build=''
    if [ -n "$task_macos" ] && [ -n "$task_build" ]; then
        printf 'macOS：%s（組建 %s）\n' "$task_macos" "$task_build"
    else
        printf '%s\n' 'macOS 版本：無法讀取。'
        task_missing=1
    fi

    task_chip=$(/usr/sbin/sysctl -n machdep.cpu.brand_string 2>/dev/null) || task_chip=''
    if [ -n "$task_chip" ]; then
        printf '晶片：%s\n' "$task_chip"
    else
        printf '%s\n' '晶片：無法讀取。'
        task_missing=1
    fi

    task_memory=$(/usr/sbin/sysctl -n hw.memsize 2>/dev/null) || task_memory=''
    case "$task_memory" in
        ''|*[!0-9]*)
            printf '%s\n' '實體記憶體：無法讀取。'
            task_missing=1
            ;;
        *)
            task_memory_gib=$(LC_ALL=C awk -v bytes="$task_memory" 'BEGIN { printf "%.1f", bytes / 1073741824 }')
            printf '實體記憶體：%s GiB（不是目前剩餘可用量）。\n' "$task_memory_gib"
            ;;
    esac
else
    printf '%s\n' '此環境不是 macOS；無法在這裡驗證 Mac 音訊擷取。'
    printf '%s\n' 'macOS 版本、Apple 晶片與記憶體檢查：略過。'
fi

task_disk_stats=$(LC_ALL=C df -Pk "$task_project_dir" 2>/dev/null) || task_disk_stats=''
task_available_kib=$(printf '%s\n' "$task_disk_stats" | LC_ALL=C awk 'NR == 2 { print $4 }')
case "$task_available_kib" in
    ''|*[!0-9]*)
        printf '%s\n' '專案所在磁碟可用空間：無法讀取。'
        task_missing=1
        ;;
    *)
        task_available_gib=$(LC_ALL=C awk -v kib="$task_available_kib" 'BEGIN { printf "%.1f", kib / 1048576 }')
        printf '專案所在磁碟可用空間：約 %s GiB。\n' "$task_available_gib"
        ;;
esac

printf '\n%s\n' '開發工具'
if [ "$task_os" = 'Darwin' ]; then
    if [ -x /usr/bin/xcode-select ]; then
        task_developer_dir=$(/usr/bin/xcode-select -p 2>/dev/null) || task_developer_dir=''
    fi
    if [ -n "$task_developer_dir" ] && [ -d "$task_developer_dir" ]; then
        printf '%s\n' 'xcode-select：已選定且目錄存在（不輸出個人路徑）。'
    else
        task_developer_dir=''
        printf '%s\n' 'xcode-select：未找到有效的已選定開發工具。'
        task_missing=1
    fi
else
    printf '%s\n' 'xcode-select：僅適用 macOS，略過。'
fi

check_compiler() {
    local task_compiler="$1"
    local task_compiler_path=''
    local task_version=''
    local task_version_line=''

    if [ "$task_os" = 'Darwin' ]; then
        # 使用實際工具鏈，避免 /usr/bin 的系統入口喚起安裝提示。
        if [ -n "$task_developer_dir" ]; then
            if [ -x "$task_developer_dir/Toolchains/XcodeDefault.xctoolchain/usr/bin/$task_compiler" ]; then
                task_compiler_path="$task_developer_dir/Toolchains/XcodeDefault.xctoolchain/usr/bin/$task_compiler"
            elif [ -x "$task_developer_dir/usr/bin/$task_compiler" ]; then
                task_compiler_path="$task_developer_dir/usr/bin/$task_compiler"
            fi
        fi
    else
        task_compiler_path=$(command -v "$task_compiler" 2>/dev/null) || task_compiler_path=''
    fi

    if [ -z "$task_compiler_path" ]; then
        printf '%s：未找到可檢查的編譯器。\n' "$task_compiler"
        task_missing=1
        return
    fi
    if task_version=$("$task_compiler_path" --version 2>/dev/null); then
        # 僅顯示版本行，不顯示 InstalledDir 等可能包含個人路徑的資訊。
        task_version_line=$(printf '%s\n' "$task_version" | LC_ALL=C awk 'NR == 1 { print; exit }')
        if [ -n "$task_version_line" ]; then
            printf '%s：%s\n' "$task_compiler" "$task_version_line"
        else
            printf '%s：存在，但未取得版本。\n' "$task_compiler"
            task_missing=1
        fi
    else
        printf '%s：存在，但版本查詢失敗。\n' "$task_compiler"
        task_missing=1
    fi
}

check_compiler clang
check_compiler swift

printf '\n%s\n' '可選命令（只檢查存在，不執行；缺少不影響退出碼）'
for task_optional in python3 git ffmpeg ollama; do
    if command -v "$task_optional" >/dev/null 2>&1; then
        printf '%s：已找到命令；未驗證可執行性或服務狀態。\n' "$task_optional"
    else
        printf '%s：未找到。\n' "$task_optional"
    fi
done

printf '\n%s\n' '未擷取音訊、未測模型；錄音權限及實際相容性仍未驗證。'
if [ "$task_target" -ne 1 ]; then
    printf '%s\n' '結果：非原生 macOS arm64，退出碼 2。'
    exit 2
fi
if [ "$task_missing" -ne 0 ]; then
    printf '%s\n' '結果：有必要檢查或開發工具缺失，退出碼 1。'
    exit 1
fi
printf '%s\n' '結果：基礎環境檢查通過，退出碼 0。'
exit 0
