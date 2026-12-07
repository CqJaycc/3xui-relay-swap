#!/usr/bin/env bash
# relay-install.sh —— 3xui-relay 批量住宅代理：安装 / 更新 引导脚本
#
#   bash relay-install.sh                 安装或更新（等同官方一条命令）
#   bash relay-install.sh --uninstall     恢复作者原版菜单，删除 relay-swap
#   bash relay-install.sh --local F       用本地 install.sh，不走网络
#   bash relay-install.sh --keep          保留下载的 install.sh（默认用完即删）
#   bash relay-install.sh --repo U/R      换个仓库
#   bash relay-install.sh -h              看帮助
#
# 其它参数原样传给 install.sh。可重复运行：已是最新就什么都不改。

# sh 调用时自动换成 bash（install.sh 用了 bash 特性）
if [ -z "${BASH_VERSION:-}" ]; then exec bash "$0" "$@"; fi
set -uo pipefail

REPO="${RS_REPO:-CqJaycc/3xui-relay-swap}"
FALLBACK_REPO="ko1113043952-creator/3xui-relay-swap"   # 旧仓库，新仓库拉不到时兜底
BRANCH="${RS_BRANCH:-main}"
KEEP=0
LOCAL_SRC=""

say()  { printf '%s\n' "$*" >&2; }
die()  { say "未完成：$*"; exit 1; }

usage() {
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
  exit 0
}

PASSTHRU=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)   usage ;;
    --keep)      KEEP=1; shift ;;
    --local)     [[ -n "${2:-}" ]] || die '--local 后面要跟文件路径。'; LOCAL_SRC="$2"; shift 2 ;;
    --repo)      [[ -n "${2:-}" ]] || die '--repo 后面要跟 用户名/仓库名。'; REPO="$2"; FALLBACK_REPO=""; shift 2 ;;
    *)           PASSTHRU+=("$1"); shift ;;
  esac
done

# ---------- 基本检查 ----------
[[ "$(uname -s)" == Linux ]] || die '这个脚本是给 Linux 服务器用的。'
[[ "${EUID:-$(id -u)}" -eq 0 ]] || die '请用 root 运行（sudo -i 后再跑）。'
command -v curl >/dev/null  || die '缺少 curl，先 apt install curl。'
command -v bash >/dev/null  || die '缺少 bash。'

TMPD=$(mktemp -d)
cleanup() {
  if [[ "$KEEP" -eq 1 && -n "${TARGET:-}" && -f "${TARGET:-}" ]]; then
    KEPT="/root/relay-install-$(date +%Y%m%d-%H%M%S).sh"
    cp -f "$TARGET" "$KEPT" && say "已保留：$KEPT"
  fi
  rm -rf -- "$TMPD"
}
trap cleanup EXIT

# ---------- 取到 install.sh ----------
validate() {  # $1=文件；校验它像不像真的 install.sh
  local f="$1"
  [[ -s "$f" ]] || return 1
  head -c 2 "$f" | grep -q '#!' || return 1
  grep -q 'REPO_RAW=' "$f" || return 1
  grep -q 'relay_swap.py' "$f" || return 1
  bash -n "$f" 2>/dev/null || return 1
}

TARGET="$TMPD/install.sh"
if [[ -n "$LOCAL_SRC" ]]; then
  [[ -f "$LOCAL_SRC" ]] || die "本地文件不存在：$LOCAL_SRC"
  cp -f "$LOCAL_SRC" "$TARGET"
  say "使用本地文件：$LOCAL_SRC"
  validate "$TARGET" || die '这个文件看起来不是 install.sh。'
else
  # 依次尝试：GitHub raw（新仓库）→ GitHub raw（旧仓库）→ jsDelivr 镜像
  URLS=()
  [[ -n "$REPO" ]] && URLS+=("https://raw.githubusercontent.com/$REPO/$BRANCH/install.sh")
  [[ -n "${FALLBACK_REPO:-}" && "${FALLBACK_REPO}" != "$REPO" ]] \
    && URLS+=("https://raw.githubusercontent.com/$FALLBACK_REPO/$BRANCH/install.sh")
  [[ -n "$REPO" ]] && URLS+=("https://cdn.jsdelivr.net/gh/$REPO@$BRANCH/install.sh")

  ok=0
  for u in "${URLS[@]}"; do
    say "下载 $u"
    if curl -fsSL --retry 2 --connect-timeout 20 --max-time 90 "$u" -o "$TARGET" 2>/dev/null \
       && validate "$TARGET"; then
      ok=1; say "  ✔ 已取到 $(wc -c <"$TARGET") 字节"
      break
    fi
    say '  ✘ 失败，换下一个源'
  done
  [[ "$ok" -eq 1 ]] || die '所有下载源都失败。检查服务器能否访问 GitHub，或改用 --local 传文件上来。'
fi

# ---------- 跑 install.sh ----------
say ''
say "开始执行 install.sh ${PASSTHRU[*]:-}"
say '────────────────────────────────────────────────'
bash "$TARGET" "${PASSTHRU[@]}"
rc=$?
say '────────────────────────────────────────────────'
if [[ "$rc" -eq 0 ]]; then
  say '完成。日常使用：3xui-relay 选 5，或直接敲 relay-swap'
else
  say "install.sh 退出码 $rc，没有完全成功。把上面的输出发我。"
fi
exit "$rc"
