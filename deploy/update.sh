#!/usr/bin/env bash
# 从公开分支下载完整源码。所有部署和回退逻辑都由同一份 Python 脚本执行。
set -euo pipefail

main() {
    local archive='https://codeload.github.com/Bunuly/trojan-web/tar.gz/refs/heads/main'
    local -a elevate=()
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || { echo '请以 root 身份运行，或安装 sudo。' >&2; exit 1; }
        elevate=(sudo)
    fi
    umask 077
    work=$(mktemp -d /tmp/trojan-web.XXXXXXXX)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    echo '正在下载面板源码…' >&2
    curl --disable --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --retry 3 --connect-timeout 15 --max-time 180 "$archive" -o "$work/source.tar.gz"
    tar -xzf "$work/source.tar.gz" -C "$work" --strip-components=1
    test -f "$work/deploy/update.py" && test -f "$work/go.mod" || {
        echo '下载的源码不完整，更新已停止。' >&2
        exit 1
    }
    if (( $# == 0 )); then
        set -- --install-deps
    fi
    "${elevate[@]}" python3 "$work/deploy/update.py" "$@" </dev/null
}

main "$@"
