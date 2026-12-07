#!/usr/bin/env bash
# 3xui-relay-swap 一键安装
#   bash <(curl -fsSL https://raw.githubusercontent.com/CqJaycc/3xui-relay-swap/main/install.sh)
#
# - 服务器还没装 3xui-residential-relay：下载作者最新版安装脚本并运行，装好面板和节点
# - 已经装了：作者有新版就把管理脚本升级过去（只换 manager.py，不动面板、节点和链接）；
#   升级前先自检 relay-swap 和新版兼容不兼容，不兼容就保持现在的版本
# - 然后：装 relay-swap 命令，把 3xui-relay 菜单第 5 项改成「批量添加/替换住宅代理（粘贴列表）」
# 可重复运行。卸载定制：... install.sh --uninstall（恢复作者原版菜单，删除 relay-swap）
set -euo pipefail
umask 077

REPO_RAW="${RS_REPO_RAW:-https://raw.githubusercontent.com/CqJaycc/3xui-relay-swap/main}"
ROOT="${RS_ROOT:-/root/3xui-dual}"
BIN="${RS_BIN:-/usr/local/bin/relay-swap}"
MANAGER="$ROOT/manager.py"
ORIGINAL="$ROOT/manager.original.py"   # 作者原版（未打补丁）的 manager.py

# 作者最新版（跟着作者 main 分支走）
AUTHOR_URL="${RS_AUTHOR_URL:-https://gitlab.com/didushan-group/3xui-residential-relay/-/raw/main/3xui-residential-relay.sh}"
AUTHOR_SCRIPT="${RS_AUTHOR_SCRIPT:-/root/3xui-residential-relay.sh}"

say() { printf '%s\n' "$*"; }
die() { say "未完成：$*"; exit 1; }

[[ "$(uname -s)" == Linux && "$EUID" -eq 0 ]] || die '请用 root 运行。'
command -v curl >/dev/null || die '缺少 curl。'

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

manager_version() {
  python3 - "$1" <<'PY'
import re, sys
m = re.search(r"^SCRIPT_VERSION = '([^']+)'", open(sys.argv[1], encoding='utf-8').read(), re.M)
print(m.group(1) if m else '')
PY
}

# 下载作者最新安装脚本，取出其中的 manager.py。成功返回 0。
fetch_author() {
  say '下载作者 3xui-residential-relay 最新版……'
  curl -fsSL --retry 2 --connect-timeout 20 "$AUTHOR_URL" -o "$work/author.sh" || return 1
  awk "/<<'PYTHON_3XUI_DUAL_EOF'/{f=1;next} /^PYTHON_3XUI_DUAL_EOF\$/{f=0} f" "$work/author.sh" > "$work/manager.py"
  [[ -n "$(manager_version "$work/manager.py")" ]] || return 1
  python3 -c "import sys; compile(open(sys.argv[1], encoding='utf-8').read(), 'manager.py', 'exec')" "$work/manager.py" 2>/dev/null
}

if [[ "${1:-}" == "--uninstall" ]]; then
  [[ -f "$MANAGER" ]] || die "没找到 $MANAGER。"
  if [[ -f "$ORIGINAL" ]]; then cp -p "$ORIGINAL" "$MANAGER"; say '已恢复作者原版菜单。'; fi
  rm -f -- "$ROOT/relay_swap.py" "$BIN"
  say '已删除 relay-swap。备份目录 swap-backups/ 和结果文件保留。'
  exit 0
fi

# ---------- 0. 先下载 relay_swap.py（升级前要用它自检） ----------
say '下载 relay_swap.py ……'
if [[ -n "${RS_LOCAL_SRC:-}" ]]; then cp "$RS_LOCAL_SRC" "$work/relay_swap.py"; else curl -fsSL "$REPO_RAW/relay_swap.py" -o "$work/relay_swap.py"; fi
python3 -c "import sys; compile(open(sys.argv[1], encoding='utf-8').read(), 'relay_swap.py', 'exec')" "$work/relay_swap.py"

check_with() {  # 用 relay_swap 自检某个 manager.py，打印结果
  RS_MANAGER="$1" python3 -B "$work/relay_swap.py" --check
}

# ---------- 1. 没装就装，有新版就升级 ----------
if [[ ! -f "$MANAGER" ]]; then
  [[ -r /dev/tty ]] || die '首次安装需要在交互式 SSH 终端里运行。'
  fetch_author || die '下载作者安装脚本失败，检查网络后重试。'
  install -m 600 "$work/author.sh" "$AUTHOR_SCRIPT"
  say "这台服务器还没装 3xui-relay，开始全新安装 v$(manager_version "$work/manager.py")（按提示回答即可）……"
  bash "$AUTHOR_SCRIPT" </dev/tty || die '作者安装脚本没有成功，修好后重新运行本命令。'
  [[ -f "$MANAGER" ]] || die '安装后没找到管理脚本。'
else
  command -v python3 >/dev/null || die '缺少 python3。'
  current=$(manager_version "$MANAGER")
  [[ -n "$current" ]] || die '读不出现有管理脚本的版本。'
  if ! fetch_author; then
    say "连不上作者的下载地址，这次不升级，继续用现有的 v$current。"
  else
    latest=$(manager_version "$work/manager.py")
    newest=$(printf '%s\n%s\n' "$current" "$latest" | sort -V | tail -1)
    if [[ "$latest" == "$current" || "$newest" != "$latest" ]]; then
      say "3xui-relay 已是最新 v$current。"
    elif ! check_with "$work/manager.py" >"$work/check.txt" 2>&1; then
      say "作者新版 v$latest 和 relay-swap 不兼容（$(tail -1 "$work/check.txt")），这次不升级，继续用 v$current。"
    else
      for f in pending-add.json pending-change.json pending-swap.json; do
        [[ ! -e "$ROOT/$f" ]] || die "有未完成的操作（$f），先在 3xui-relay 菜单选 9 或 relay-swap --rollback 处理。"
      done
      cp -p "$MANAGER" "$ROOT/manager.before-upgrade-v$current.py"
      install -m 600 "$work/manager.py" "$MANAGER"
      install -m 600 "$work/author.sh" "$AUTHOR_SCRIPT"
      rm -f -- "$ORIGINAL"
      say "管理脚本已从 v$current 升级到 v$latest（面板、节点、链接不变；旧版备份 manager.before-upgrade-v$current.py）。"
    fi
  fi
fi

# ---------- 2. 装 relay-swap ----------
install -m 600 "$work/relay_swap.py" "$ROOT/relay_swap.py"
printf '#!/bin/sh\nexec python3 %s/relay_swap.py "$@"\n' "$ROOT" > "$BIN"
chmod 700 "$BIN"
if check_with "$MANAGER" >"$work/check.txt" 2>&1; then
  say "relay-swap 自检通过（3xui-relay v$(manager_version "$MANAGER")）。"
else
  say "注意：relay-swap 和现有 3xui-relay 不兼容（$(tail -1 "$work/check.txt")），暂时用不了；等本工具更新后重新运行本命令。"
fi

# ---------- 3. 菜单第 5 项改为批量 ----------
grep -q 'relay_swap.py' "$MANAGER" || cp -p "$MANAGER" "$ORIGINAL"
menu=ok
python3 - "$MANAGER" <<'PY' || menu=failed
import re
import sys
from pathlib import Path
p = Path(sys.argv[1])
t = p.read_text(encoding='utf-8')
if 'relay_swap.py' in t:
    print('菜单已是批量版。')
    sys.exit(0)
label_old = r'\n5. 替换住宅代理\n'
label_new = r'\n5. 批量添加/替换住宅代理（粘贴列表）\n'
if t.count(label_old) != 1:
    sys.exit('菜单里没找到「5. 替换住宅代理」，第 5 项保持原样。批量请直接运行 relay-swap。')
t = t.replace(label_old, label_new)
# 锚点：菜单读入选项后「0 = 退出」的分支。作者会给 ask 加 hint 参数（v1.3.6 就加了），
# 所以不比对整行：先定位 menu 里那句 ask('选择操作')，再取它后面第一个 0=退出 分支。
k = t.find("choice = ask('选择操作'")
if k < 0:
    sys.exit('菜单里没找到「选择操作」提示，第 5 项保持原样。批量请直接运行 relay-swap。')
pat = re.compile(r"(?m)^( +)if choice == '0':\n\1    return\n")
h = pat.search(t, k)
if not h:
    sys.exit('菜单退出逻辑和预期不同，第 5 项保持原样。批量请直接运行 relay-swap。')
ind = h.group(1)
hook = (f"{ind}if choice == '5':\n"
        f"{ind}    # 定制：批量添加/替换住宅代理（relay_swap.py 自己加锁，所以在菜单加锁前调用）\n"
        f"{ind}    subprocess.run([sys.executable, str(ROOT / 'relay_swap.py')])\n"
        f"{ind}    continue\n")
t = t[:h.end()] + hook + t[h.end():]
compile(t, 'manager.py', 'exec')
tmp = p.with_name(p.name + '.tmp')
tmp.write_text(t, encoding='utf-8')
tmp.chmod(0o600)
tmp.replace(p)
print('菜单第 5 项已改为批量添加/替换住宅代理。')
PY

say ''
say '安装完成：'
[[ "$menu" == ok ]] && say '  3xui-relay 选 5      批量添加/替换住宅代理（粘贴列表）'
say '  relay-swap           同上（命令行版，可带 --add / --dry-run / --proto）'
say '  relay-swap --help    全部用法'
say '作者出新版后：重新运行本命令即可跟上（会先自检）。用菜单 10 更新也行，但第 5 项会变回一次换一个，重新运行本命令就改回来。'

