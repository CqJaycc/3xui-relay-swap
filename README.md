# 3xui-relay-swap

一行命令装好 [3xui-residential-relay](https://gitlab.com/didushan-group/3xui-residential-relay) 最新版，并加上**按组批量替换住宅 SOCKS5 落地**。

原脚本菜单「5. 替换住宅代理」一次只能换一个节点。装上本工具后，第 5 项变成：**选组 → 粘贴整组落地列表 → 看对照表 → 输入 yes**，一次换完或全部新建，只重启一次 Xray；替换时节点端口、UUID、链接都不变。

也可以纯新建（不动任何现有节点）：输入一个新组名，或命令行加 `--add`。

## 安装

以 root 运行（新服务器、旧服务器都用这一条）：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/CqJaycc/3xui-relay-swap/main/install.sh)
```

GitHub 连不上时用 jsDelivr 镜像（内容一致）：

```bash
bash <(curl -fsSL https://cdn.jsdelivr.net/gh/CqJaycc/3xui-relay-swap@main/install.sh)
```

也可以用引导脚本 `relay-install.sh`：在 GitHub raw / 旧仓库 / jsDelivr 之间自动切换，下载后先校验再执行，参数原样传给 install.sh。

```bash
curl -fsSL https://raw.githubusercontent.com/CqJaycc/3xui-relay-swap/main/relay-install.sh -o relay-install.sh
bash relay-install.sh          # 安装/更新；--uninstall / --local F / --keep / -h
```

- 没装过 3xui-relay：先自动下载作者最新安装脚本并运行，按提示回答即可
- 装过了：作者有新版就把管理脚本升级过去（面板、节点、链接不变，旧版留备份）。升级前先自检 relay-swap 能不能配合新版，不能就保持现有版本
- 然后装 relay-swap，并把菜单第 5 项改成批量替换（作者菜单代码变了就跳过这步，直接用 `relay-swap` 命令）

可以重复运行：作者出新版后、或用菜单 10 更新后，再跑一次就跟上。

卸载（恢复原版菜单）：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/CqJaycc/3xui-relay-swap/main/install.sh) --uninstall
```

## 用法

- `3xui-relay` 选 5（菜单名已改为「批量添加/替换住宅代理」），或直接 `relay-swap`
- 组里还没有节点、或输入了一个新组名 → **全部新建**，不会被「还没有住宅节点」卡住
- 节点名按 `组名-编号` 分组（如 W-1、L-3）；输入新组名就是建新组
- 列表一行一个：`IP:端口:账号:密码`
- 第 n 行换组里第 n 个节点；行多则新建（组名-下一个编号）；行少则其余不动；不通的落地对应节点不动
- 要新建节点时会问协议：1 VLESS（默认）/ 2 Hysteria2 / 3 两个都要；也可直接写 `--proto vless|hy2|both`
  - Hy2 节点名为 `组名-编号-Hy2`，和同编号的 VLESS 节点算一个位置，换落地时一起换
  - Hy2 走 UDP：落地不支持 UDP 时（如 Webshare）网页照常、视频通话/游戏可能不行；云防火墙要放行新端口的 UDP
- `relay-swap --add L`：每行都新建，不换现有节点
- `relay-swap --dry-run W`：只检测、只看对照表
- `relay-swap --rollback`：替换中途断开时恢复
- `relay-swap --check`：自检和服务器上的 3xui-relay 是否兼容

每次替换前备份到 `/root/3xui-dual/swap-backups/<时间>/`，结果存 `/root/3xui-dual/swap-results-<时间>.txt`。

## 说明

- 逐个核对过 3xui-relay v1.3.0 / v1.3.3 / v1.3.4。更新的版本不看版本号，而是自检本工具要用的作者函数和参数还在不在：在就照常运行（会提示一句），缺了才停下，不改任何东西。替换中途出错会自动恢复到替换前。
- 安装命令跟着作者 gitlab main 分支走，不再固定版本、核对指纹，相当于直接运行作者的安装命令。
- 菜单补丁不比对整行原文，而是先定位 `选择操作` 的读取处、再取其后的 `0=退出` 分支插入 hook，所以作者给 `ask()` 加参数（v1.3.6 就加了 `hint`）也不会失效。
- 本仓库不含原作者代码：安装时只备份并修改服务器上 `manager.py` 菜单的两处，原版留在 `manager.original.py`。
- 原脚本菜单「10. 更新管理脚本」会覆盖菜单修改（relay-swap 命令还能用），重新运行安装命令即可改回。

