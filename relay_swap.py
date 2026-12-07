#!/usr/bin/env python3
"""relay-swap：按组批量替换 3xui-relay 住宅中转节点背后的 SOCKS5 落地。

用法（服务器上 root 运行）：
  relay-swap                 交互：选组 → 粘贴列表（空行结束）→ 看对照表 → 输入 yes
  relay-swap W               直接选 W 组，再粘贴列表
  relay-swap W 列表.txt       从文件读列表
  relay-swap --add L         只新建：每一行都新建节点（L-2、L-3…），现有节点不动
  relay-swap --proto both …  新建节点的协议：vless / hy2 / both（不写就在要新建时问）
  relay-swap --dry-run ...   只检测、只显示对照表，不改任何东西
  relay-swap --rollback      上次替换中途断开时，恢复到替换前
  relay-swap --check         自检：和服务器上的 3xui-relay 版本是否兼容

列表一行一个：IP:端口:账号:密码。第 n 行换组里第 n 个节点（按编号排序），
多出来的行新建节点（组名-下一个编号），行数少时没轮到的节点保持原样。
节点端口、UUID、密钥、链接都不变，只换背后的 SOCKS5。
新建时可选 VLESS、Hysteria2 或两个都要；Hy2 节点名为「组名-编号-Hy2」，
和同编号的 VLESS 节点算一个位置，换落地时一起换。

依赖第三方 3xui-residential-relay 的 /root/3xui-dual/manager.py，复用它的函数，不改它。
作者出新版时不看版本号，而是自检要用的函数和参数还在不在：在就照常运行，缺了才停。
"""
import concurrent.futures
import copy
import importlib.util
import inspect
import json
import os
import re
import secrets
import signal
import sqlite3
import sys
import time
import uuid
from pathlib import Path

ROOT = Path('/root/3xui-dual')
MANAGER = Path(os.environ.get('RS_MANAGER', ROOT / 'manager.py'))  # 安装时用来先自检下载的新版
TESTED = ('1.3.0', '1.3.3', '1.3.4')  # 逐个核对过的作者版本；更新的版本靠下面的自检放行
# 本脚本调用的作者函数和参数名。作者新版只要这些还在、参数没变，就照常运行。
NEEDS = {
    'save': ['path', 'value'], 'run': ['args'], 'ask': ['label', 'default'], 'socks_host': ['value'],
    'check_socks_dns': ['host', 'proxy_port'], 'random_port': ['excluded', 'udp'], 'has_home': ['s'],
    'curl_quote': ['value'], 'fetch_ip': ['proxy', 'auth', 'family4'], 'wait_panel': ['s', 'tls'],
    'xray_bin': ['s'], 'parse_x25519': ['output'], 'is_hy2': ['node'], 'update_template': ['api', 'value'],
    'get_template': ['api'], 'validate_routes': ['value', 'home'], 'client': ['s'], 'restart': ['s', 'tls'],
    'node_link': ['s', 'n'], 'write_results': ['s'], 'prepare_add': ['s'],
    'apply_residential_add': ['s', 'node', 'proxy', 'original', 'api', 'quiet'],
    'require_hy2_certificate': [], 'verify_exit': ['server', 'exit_ip', 'direct'],
    'check_node_route': ['config', 'item', 'home'], 'ensure_no_pending': [], 'operation_lock': [],
}
NEEDS_VALUES = ('SCRIPT_VERSION', 'STATE', 'RESIDENTIAL_PREFIX', 'HY2_HOME_PREFIX')
JOURNAL = ROOT / 'pending-swap.json'
BACKUPS = ROOT / 'swap-backups'

sys.dont_write_bytecode = True  # 不在第三方工具目录里留 __pycache__
spec = importlib.util.spec_from_file_location('manager', MANAGER)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def say(text=''):
    # SSH 断开后继续跑完（或回滚），打印失败不能打断事务。
    try:
        print(text, flush=True)
    except OSError:
        pass


m.say = say


def tty_lines(prompt):
    say(prompt)
    lines = []
    with open('/dev/tty') as tty:
        for raw in tty:
            line = raw.strip()
            if not line:
                if lines:
                    break
                continue
            lines.append(line)
    return lines


def ask(label, default=None):
    return m.ask(label, default)


def group_of(name):
    hit = re.fullmatch(r'(.+?)-(\d+)(?:-Hy2)?', name)
    return (hit.group(1), int(hit.group(2))) if hit else (None, None)


def groups(s):
    """{组名: [(编号, [同编号的节点…])]}，按编号排序；W-3 和 W-3-Hy2 是同一个位置。"""
    out = {}
    for e in s.get('additional_residential', []):
        g, n = group_of(e['node']['name'])
        if g:
            out.setdefault(g, {}).setdefault(n, []).append(e)
    return {g: [(n, sorted(v[n], key=lambda e: m.is_hy2(e['node']))) for n in sorted(v)]
            for g, v in out.items()}


def slot_name(group, number, entries):
    if len(entries) > 1:
        return f'{group}-{number}+Hy2'
    return f'{group}-{number}' + ('-Hy2' if m.is_hy2(entries[0]['node']) else '')


PROTOS = {'1': ('vless',), '2': ('hy2',), '3': ('vless', 'hy2'),
          'vless': ('vless',), 'hy2': ('hy2',), 'both': ('vless', 'hy2')}


def ask_protos(count):
    say(f'\n要新建 {count} 个位置，用什么协议？')
    say('  1. VLESS + REALITY（TCP，推荐，直接回车即选此项）')
    say('  2. Hysteria2（UDP；落地也要支持 UDP，否则视频通话、游戏等 UDP 应用用不了）')
    say('  3. 两个都要（每个位置建 VLESS 和 Hy2 两个节点，共用同一个落地）')
    while True:
        choice = ask('输入 1、2 或 3', '1')
        if choice in ('1', '2', '3'):
            return PROTOS[choice]
        say('请输入 1、2 或 3。')


def parse(lines):
    items, errors = [], []
    for i, line in enumerate(lines, 1):
        line = re.sub(r'^socks5h?://', '', line)
        parts = line.split(':', 3)
        try:
            if len(parts) != 4:
                raise ValueError('格式应为 IP:端口:账号:密码')
            host = m.socks_host(parts[0])
            port = int(parts[1])
            if not 1 <= port <= 65535:
                raise ValueError('端口须为 1–65535')
            user, pw = parts[2], parts[3]
            for v in (user, pw):
                m.curl_quote(v)
                if not v or len(v.encode()) > 255:
                    raise ValueError('账号和密码须为 1–255 字节')
            items.append({'line': i, 'proxy': {'host': host, 'port': port, 'username': user, 'password': pw}})
        except ValueError as exc:
            errors.append(f'第 {i} 行：{exc}')
    return items, errors


def precheck(proxy, server):
    try:
        m.check_socks_dns(proxy['host'], proxy['port'])
        ip = m.fetch_ip(f"socks5h://{proxy['host']}:{proxy['port']}",
                        proxy['username'] + ':' + proxy['password'], family4=True)
        if ip == server:
            return None, '出口和服务器相同'
        return ip, None
    except Exception as exc:  # noqa: BLE001 — 只显示本地写的错误描述
        return None, str(exc)


def backup(s, template):
    d = BACKUPS / time.strftime('%Y%m%d-%H%M%S')
    d.mkdir(parents=True, mode=0o700)
    m.save(d / 'state.json', s)
    m.save(d / 'xray-template.json', template)
    src = sqlite3.connect('file:/etc/x-ui/x-ui.db?mode=ro', uri=True)
    dst = sqlite3.connect(d / 'x-ui.db')
    src.backup(dst)  # 在线备份，WAL 里的内容一并带上
    dst.close()
    src.close()
    (d / 'x-ui.db').chmod(0o600)
    return d


def probe_state(s, nodes):
    return dict(copy.deepcopy(s), nodes=list(copy.deepcopy(s['nodes'])) + [copy.deepcopy(n) for n in nodes])


def swap(s, plan):
    """plan: [(entry, proxy, precheck_ip)]。一次写模板、一次重启。"""
    api = m.wait_panel(s, True)
    before = m.get_template(api)
    m.validate_routes(before, m.has_home(s))
    after = copy.deepcopy(before)
    updated = copy.deepcopy(s)
    for entry, proxy, _ in plan:
        tag = entry['node']['tag']
        m.check_node_route(before, entry, m.has_home(s))
        outs = [o for o in after['outbounds'] if o.get('tag') == tag + '-out']
        if len(outs) != 1 or outs[0].get('protocol') != 'socks':
            raise RuntimeError(f"{entry['node']['name']} 的出站不唯一或不是 SOCKS，停止。")
        outs[0]['settings']['servers'] = [{'address': proxy['host'], 'port': proxy['port'],
                                          'users': [{'user': proxy['username'], 'pass': proxy['password']}]}]
        target = next(e for e in updated['additional_residential'] if e['node']['tag'] == tag)
        target['proxy'] = copy.deepcopy(proxy)
    d = backup(s, before)
    say(f'已备份到 {d}')
    m.save(JOURNAL, {'state_before': s, 'template_before': before, 'template_after': after, 'backup': str(d)})
    nodes = [e['node'] for e, _, _ in plan]
    results = []
    try:
        say('正在写入新落地并重启 Xray（节点会断几秒）……')
        m.update_template(api, after)
        api = m.restart(probe_state(s, nodes), True)
        if m.get_template(api) != after:
            raise RuntimeError('写入后的配置和预期不一致。')
        say('逐个经中转节点实测出口……')
        server = m.fetch_ip(family4=True)
        with m.client(probe_state(s, nodes)) as proxies:
            for (entry, proxy, pre_ip), p in zip(plan, proxies[len(s['nodes']):]):
                ip = m.fetch_ip(p)
                m.verify_exit(False, ip, server)
                target = next(e for e in updated['additional_residential'] if e['node']['tag'] == entry['node']['tag'])
                target['exit_ip'] = ip
                target['udp_test_passed'] = None
                results.append((entry['node']['name'], proxy, ip, pre_ip))
        m.save(m.STATE, updated)
    except BaseException:
        say('出错了，正在恢复替换前的配置……')
        rollback(quiet=True)
        raise
    JOURNAL.unlink()
    s.clear()
    s.update(updated)
    m.write_results(s)
    return results


def rollback(quiet=False):
    if not JOURNAL.exists():
        say('没有中断的替换。')
        return
    rec = json.loads(JOURNAL.read_text())
    s = rec['state_before']
    api = m.wait_panel(s, True)
    m.update_template(api, rec['template_before'])
    m.save(m.STATE, s)
    m.restart(s, True)
    if m.get_template(m.wait_panel(s, True)) != rec['template_before']:
        raise RuntimeError(f"恢复后核对失败，请用备份 {rec['backup']} 人工处理。")
    JOURNAL.unlink()
    say('已恢复到替换前的落地。')


def add_node(s, group, number, proxy, hy2=False):
    # 字段和作者 new_node() 建的节点一致，只是端口随机、不逐个提问
    api, original, entries = m.prepare_add(s)
    excluded = {80, s['panel_port'], s['api_port']} | {int(e['port']) for e in entries}
    prefix = m.HY2_HOME_PREFIX if hy2 else m.RESIDENTIAL_PREFIX
    node = {'tag': prefix + secrets.token_hex(6), 'name': f'{group}-{number}' + ('-Hy2' if hy2 else ''),
            'port': m.random_port(excluded, hy2)}
    if any(e.get('tag') == node['tag'] for e in entries):
        raise RuntimeError('入站标签冲突，请重试。')
    if hy2:
        node.update(protocol='hysteria2', auth=secrets.token_hex(16), subid=secrets.token_hex(8))
    else:
        node.update(uuid=str(uuid.uuid4()), subid=secrets.token_hex(8), sid=secrets.token_hex(8))
        node['private'], node['public'] = m.parse_x25519(m.run([m.xray_bin(s), 'x25519']).stdout)
    m.apply_residential_add(s, node, proxy, original, api, quiet=True)
    entry = next(e for e in s['additional_residential'] if e['node']['tag'] == node['tag'])
    return node, entry.get('exit_ip')


def self_check():
    """作者脚本里本工具要用的东西是否都在、参数是否没变。返回问题列表，空表示兼容。"""
    problems = [f'缺少 {k}' for k in NEEDS_VALUES if not hasattr(m, k)]
    for name, params in NEEDS.items():
        fn = getattr(m, name, None)
        if not callable(fn):
            problems.append(f'缺少函数 {name}')
            continue
        fn = getattr(fn, '__wrapped__', fn)  # operation_lock / client 是 contextmanager
        try:
            actual = list(inspect.signature(fn).parameters)
        except (TypeError, ValueError):
            problems.append(f'读不出 {name} 的参数')
            continue
        if actual[:len(params)] != params:
            problems.append(f'{name} 的参数变了')
    return problems


def main():
    argv = sys.argv[1:]
    dry = '--dry-run' in argv
    add_only = '--add' in argv
    protos = None
    if '--proto' in argv:
        i = argv.index('--proto')
        protos = PROTOS.get(argv[i + 1] if i + 1 < len(argv) else '')
        if not protos or argv[i + 1] in ('1', '2', '3'):
            raise ValueError('--proto 后面写 vless、hy2 或 both。')
        del argv[i:i + 2]
    argv = [a for a in argv if a not in ('--dry-run', '--add')]
    if argv and argv[0] in ('-h', '--help'):
        say(__doc__)
        return
    problems = self_check()
    if argv and argv[0] == '--check':
        say('自检通过' if not problems else '自检不通过：' + '；'.join(problems))
        sys.exit(1 if problems else 0)
    if problems:
        raise RuntimeError(f'3xui-relay v{getattr(m, "SCRIPT_VERSION", "?")} 和本工具不兼容（{"；".join(problems)}），'
                           '为安全没有改任何东西。请等 3xui-relay-swap 更新后重新运行一键安装命令。')
    if m.SCRIPT_VERSION not in TESTED:
        say(f'提示：3xui-relay v{m.SCRIPT_VERSION} 是作者新版，本工具还没专门核对过；自检已通过，照常运行'
            '（替换中途出错会自动恢复到替换前）。')
    with m.operation_lock():
        if argv and argv[0] == '--rollback':
            rollback()
            return
        if JOURNAL.exists():
            say('上次替换中途断了，没有完成。')
            if ask('现在恢复到替换前？输入 yes', 'no') == 'yes':
                rollback()
            return
        m.ensure_no_pending()
        s = json.loads(m.STATE.read_text())
        if s.get('managed_by') != '3xui-dual-v1' or not s.get('complete'):
            raise RuntimeError('不是 3xui-relay 完成的部署。')
        g = groups(s)
        group = argv[0] if argv else None
        if not group:
            say('现有分组：' + '、'.join(f'{k}（{len(v)} 个）' for k, v in g.items()))
            group = ask('换哪一组？（输入新名字就是建新组）')
        if not re.fullmatch(r'[A-Za-z0-9\u4e00-\u9fff_]{1,20}', group or ''):
            raise ValueError('组名只能用字母、数字、中文、下划线。')
        members = g.get(group, [])
        if len(argv) > 1:
            lines = [l.strip() for l in Path(argv[1]).read_text().splitlines() if l.strip()]
        else:
            lines = tty_lines(f'把 {group} 组的新落地粘贴进来（一行一个 IP:端口:账号:密码），粘完按两次回车：')
        items, errors = parse(lines)
        for e in errors:
            say('  ✘ ' + e)
        if errors:
            raise ValueError('列表有格式错误，改好再来（没有改任何东西）。')
        if not items:
            raise ValueError('没有读到落地。')
        say(f'\n检测 {len(items)} 个新落地的连通和出口……')
        server = m.fetch_ip(family4=True)
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            checks = list(ex.map(lambda it: precheck(it['proxy'], server), items))
        start = max([n for n, _ in members], default=0)
        slots = [] if add_only else members  # --add：每一行都新建，现有节点一个不动
        new_count = sum(1 for i, (_, err) in enumerate(checks) if i >= len(slots) and not err)
        if new_count and not protos:
            protos = ask_protos(new_count)
        suffix = {('vless',): '', ('hy2',): '-Hy2', ('vless', 'hy2'): '+Hy2'}.get(protos, '')
        swaps, adds, rows = [], [], []
        for i, (it, (ip, err)) in enumerate(zip(items, checks)):
            p = it['proxy']
            new = f"{p['host']}:{p['port']}"
            if i < len(slots):
                n, es = slots[i]
                old = f"{es[0]['proxy']['host']}:{es[0]['proxy']['port']}"
                name = slot_name(group, n, es)
                if err:
                    rows.append(f'  ✘ {name:<10} {old:<22} 保持不动（新落地 {new} 不通：{err}）')
                elif all(e['proxy'] == p for e in es):
                    rows.append(f'  · {name:<10} {old:<22} 和原来一样，跳过')
                else:
                    swaps += [(e, p, ip) for e in es]
                    rows.append(f'  ✔ {name:<10} {old:<22} → {new:<22} 出口 {ip}')
            else:
                number = start + len(adds) + 1
                if err:
                    rows.append(f'  ✘ 新建       {"":<22} 跳过（{new} 不通：{err}）')
                else:
                    adds.append((number, p, ip))
                    label = f'{group}-{number}{suffix}'
                    rows.append(f'  ＋ {label:<10} {"(新建)":<22} → {new:<22} 出口 {ip}')
        for n, es in (members if add_only else members[len(items):]):
            old = f"{es[0]['proxy']['host']}:{es[0]['proxy']['port']}"
            rows.append(f"  · {slot_name(group, n, es):<10} {old:<22} 列表没轮到，保持不动")
        say(f'\n{group} 组对照表：')
        for r in rows:
            say(r)
        say(f'\n要替换 {len(swaps)} 个节点、新建 {len(adds) * len(protos or ())} 个节点。')
        if adds and 'hy2' in protos:
            say('注意：Hy2 走 UDP。落地不支持 UDP 时（比如 Webshare），网页、刷视频照常，视频通话、游戏可能不行；'
                '云服务商防火墙还要放行新 Hy2 端口的 UDP。')
        if dry:
            say('（--dry-run：只检测，没有改任何东西）')
            return
        if not swaps and not adds:
            say('没有需要改的。')
            return
        if ask('确认执行？输入 yes', 'no') != 'yes':
            say('已取消，没有改任何东西。')
            return
        if adds and 'hy2' in protos:
            m.require_hy2_certificate()
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        out = [f'relay-swap {time.strftime("%Y-%m-%d %H:%M:%S")} {group} 组']
        if swaps:
            for name, p, ip, pre in swap(s, swaps):
                line = f'  ✔ {name} → {p["host"]}:{p["port"]}  实测出口 {ip}' + ('' if ip == pre else f'（预检时是 {pre}，落地可能是轮换 IP）')
                say(line)
                out.append(line)
            say('替换完成，这些节点的链接不变。')
        for number, p, _ in adds:
            for proto in protos:
                hy2 = proto == 'hy2'
                name = f'{group}-{number}' + ('-Hy2' if hy2 else '')
                say(f'正在新建 {name}（会短暂重启 Xray）……')
                node, ip = add_node(s, group, number, p, hy2)
                link = m.node_link(s, node)
                head = f'  ＋ {name} 端口 {node["port"]}/{"UDP" if hy2 else "TCP"} 出口 {ip}'
                say(f'{head}\n  {link}')
                out += [head, '  ' + link]
        if adds:
            kinds = '、'.join({'vless': 'TCP（VLESS 节点）', 'hy2': 'UDP（Hy2 节点）'}[x] for x in protos)
            say(f'\n提醒：新节点端口要在云服务商防火墙（安全组）放行 {kinds}。')
        result = ROOT / f'swap-results-{time.strftime("%Y%m%d-%H%M%S")}.txt'
        m.save(result, '\n'.join(out) + '\n')
        say(f'\n结果已保存：{result}')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        say('\n已中断。如果是在替换途中，运行 relay-swap --rollback。')
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001
        say(f'\n未完成：{exc}')
        sys.exit(1)

