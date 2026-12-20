#!/usr/bin/env python3
"""离线管理项目手册。仅 skill-update 联网检查和更新 Context Manager。"""
import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path
from urllib.parse import unquote, urlsplit

SKILL = Path(__file__).resolve().parents[1]
TEMPLATE = SKILL / 'assets/index.html'
SCHEMA = SKILL / 'references/project.schema.json'
ENTRY = '人机交互上下文管理器/index.html'
BLOCK = re.compile(r'<script type="application/json" id="project-data">(.*?)</script>', re.S)
UPSTREAM = 'https://github.com/kev1876/context-manager.git'
CLT_GIT = Path('/Library/Developer/CommandLineTools/usr/bin/git')
MARKET = 'context-manager-tools'
PLUGIN = 'plugins/context-manager/'
PACKAGE = 'skills/context-manager/'
FILES = ('SKILL.md', 'agents/openai.yaml', 'assets/index.html',
         'references/project.schema.json', 'scripts/project.py')
MANIFESTS = ('plugin.json', '.codex-plugin/plugin.json')
VERSION = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
LIMIT = 4 * 1024 * 1024


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(items):
    out = {}
    for name, value in items:
        require(name not in out, f'重复标识或字段 {name}')
        out[name] = value
    return out


def decode(text):
    return json.loads(text, object_pairs_hook=unique, parse_constant=lambda n: require(False, f'无效数字 {n}'))


def content(html):
    match = list(BLOCK.finditer(html))
    require(len(match) == 1, '未找到唯一的 project-data，保留原页。请先核对页面格式和归属。')
    return decode(match[0][1])


def structure(data):
    """只解释随包固定 Schema 用到的关键字，无需在线服务或第三方依赖。"""
    schema = decode(SCHEMA.read_text('utf-8'))
    types = {'object': dict, 'string': str, 'integer': int, 'boolean': bool, 'array': list}

    def visit(value, rule, path):
        if '$ref' in rule:
            visit(value, schema['$defs'][rule['$ref'].split('/')[-1]], path)
        if 'type' in rule:
            require(type(value) is types[rule['type']], f'{path} 类型应为 {rule["type"]}')
        if 'enum' in rule:
            require(value in rule['enum'], f'{path} 取值无效')
        if 'const' in rule:
            require(value == rule['const'], f'{path} 取值无效')
        if 'pattern' in rule:
            require(re.search(rule['pattern'], value), f'{path} 内容为空或格式错误')
        if 'not' in rule:
            require(not re.search(rule['not']['pattern'], value), f'{path} 标识含非法字符')
        if 'minimum' in rule:
            require(value >= rule['minimum'], f'{path} 数值太小')
        for name in ('minLength', 'minItems'):
            if name in rule:
                require(len(value) >= rule[name], f'{path} 内容不足')
        for key in rule.get('required', []):
            require(key in value, f'{path} 缺少 {key}')
        if isinstance(value, dict):
            for key, item in value.items():
                if 'propertyNames' in rule:
                    visit(key, rule['propertyNames'], path + '.' + key)
                child = rule.get('properties', {}).get(key, rule.get('additionalProperties'))
                if child:
                    visit(item, child, path + '.' + key)
        if 'items' in rule:
            for n, item in enumerate(value):
                visit(item, rule['items'], f'{path}[{n}]')

    visit(data, schema, 'project-data')


def tasks(data):
    return unique((t['id'], t) for s in data['stages'] for t in [s] + s['steps'])


def verify(data, page, html):
    structure(data)
    steps = tasks(data)
    records = unique((r['id'], r) for r in data['records'])
    files = data['files']
    anchors = set(re.findall(r'\sid="([A-Za-z0-9_-]+)"', html)) | set(data.get('aliases', {}))
    for prefix, obj in (('task-', steps), ('decision-', records), ('asset-', files)):
        anchors.update(prefix + ident for ident in obj)

    def step(ident):
        require(ident in steps, f'无对应步骤 {ident}')

    def link(url):
        require(url == url.strip() and not re.search(r'[\x00-\x1f]', url), f'链接格式错误 {url!r}')
        parts = urlsplit(url)
        if parts.scheme in ('https', 'http') and parts.netloc:
            return  # 外部链接仅核对格式
        require(not parts.scheme and not parts.netloc, f'请用相对路径、页内锚点或网页链接 {url}')
        if parts.path:
            target = Path(unquote(parts.path))
            require(not target.is_absolute() and (page.parent / target).is_file(), f'找不到本地交付物 {url}')
        else:
            require(unquote(parts.fragment) in anchors, f'找不到页内成果 {url}')

    step(data['current'])
    for item in steps.values():
        evidence = item.get('evidence', {})
        require(sum(bool(evidence.get(k)) for k in ['table', 'image', 'diagram']) <= 1,
                '每步选用一张图或表。')
        if 'table' in evidence:
            table = evidence['table']
            require(all(len(row) == len(table['headers']) for row in table['rows']), '表头与数据列数不同。')
        if 'image' in evidence:
            src = evidence['image']['src']
            parts = urlsplit(src)
            require(parts.path and not parts.scheme and not parts.netloc, '截图请使用本地相对路径。')
            link(src)
        for fid in item.get('files', []):
            require(fid in files, f'未知交付物 {fid}')
    for group in data.get('modules', []):
        for node in group:
            step(node['step'])
    for f in files.values():
        step(f['step'])
        if 'url' in f:
            link(f['url'])
    for r in records.values():
        for ident in r['refs']:
            step(ident)
        for item in r.get('links', []):
            link(item['url'])
    if 'statusDraft' in data:
        require('id="statusDraft"' in html, '原页未提供草案显示区，请先保留原有内容并补齐该区域。')
        for ident in unique((i['step'], i) for i in data['statusDraft']['items']):
            step(ident)


def continuity(old, new, args):
    require(old['key'] == new['key'], '项目标识不同，不能串用。')
    before, after = tasks(old), tasks(new)
    for left, right in [(before, after), (old['files'], new['files']),
                        (old.get('aliases', {}), new.get('aliases', {})),
                        ([r['id'] for r in old['records']], [r['id'] for r in new['records']])]:
        missing = set(left) - set(right)
        require(not missing, f'请保留原标识和历史 {sorted(missing)}')
    for key, f in old['files'].items():
        if f.get('url'):
            require(new['files'][key].get('url') == f['url'], f'请保留 {key} 的原链接，新版本另用标识。')
    changes = {k + '=' + after[k]['status'] for k in before if before[k]['status'] != after[k]['status']}
    prior, draft = old.get('statusDraft'), new.get('statusDraft')
    if prior and not draft:
        require(args.accept_draft == prior['version'], '确认对应版本后，使用 --accept-draft 版本号')
        for item in prior['items']:
            key = item['step']
            require(after[key]['status'] == item['status'], f'{key} 与草案不一致，请先修订草案。')
            changes.discard(key + '=' + item['status'])
        require(any(r['id'] not in {a['id'] for a in old['records']} for r in new['records']),
                '请在时间线保留本次状态确认的依据。')
    elif args.accept_draft:
        raise ValueError('请核对原草案，并在采用后移除 statusDraft。')
    if draft:
        require(not any(before[i['step']]['status'] != after[i['step']]['status']
                        for i in draft['items'] if i['step'] in before), '草案待确认，保留对应步骤原状态。')
        if prior and prior != draft:
            require(prior['version'] != draft['version'], '修订草案须更改版本号。')
    require(changes == set(args.status), f'请先核对聊天授权及状态变化 {sorted(changes)}，逐项用 --status 标明。')


def write_page(page, original, updated):
    if original is None:
        page.parent.mkdir(parents=True, exist_ok=True)
        with page.open('x', encoding='utf-8') as f:
            f.write(updated)
        return
    if updated == original:
        return
    with tempfile.NamedTemporaryFile(dir=page.parent, prefix='.context-', delete=False) as f:
        tmp = Path(f.name)
        f.write(updated.encode('utf-8'))
    try:
        tmp.chmod(page.stat().st_mode & 0o777)
        require(page.read_bytes() == original.encode('utf-8'), '入口已变动，请重新导出。')
        with tempfile.NamedTemporaryFile(dir=page.parent, prefix='.context-', suffix='.bak', delete=False) as bak:
            bak.write(original.encode('utf-8'))
            print('原稿备份', bak.name, file=sys.stderr)
        os.replace(tmp, page)
    finally:
        tmp.unlink(missing_ok=True)


def command(args, cwd=None, env=None):
    try:
        p = subprocess.run(args, cwd=cwd, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('检查更新超时，未能确认最新版。') from exc
    require(p.returncode == 0, f'{args[0]} 执行失败，无法确认更新。' +
            p.stderr.decode('utf-8', 'replace')[-400:])
    return p.stdout


def version(raw):
    front = raw.decode('utf-8', 'replace').replace('\r\n', '\n').split('---\n', 2)
    if len(front) == 3 and not front[0] and re.search(r'^name: context-manager$', front[1], re.M):
        found = re.findall(r'^  version: "(' + VERSION + r')"$', front[1], re.M)
        if len(found) == 1:
            return found[0]
    return None


def distribution(git, commit):
    """只读取指定提交中的数据，不检出或运行下载的代码。"""
    tree = git('ls-tree', '-r', commit + ':' + PLUGIN.rstrip('/')).decode().splitlines()
    files = {}
    expected = {PACKAGE + f for f in FILES} | set(MANIFESTS)
    for line in tree:
        info, name = line.split('\t', 1)
        mode, kind, oid = info.split()
        require(kind == 'blob' and mode in ('100644', '100755') and name in expected,
                '远端包结构有变化，请先核对新版安装说明。')
        require(0 < int(git('cat-file', '-s', oid)) <= LIMIT, '远端文件大小异常：' + name)
        raw = git('cat-file', 'blob', oid)
        require(raw.decode().strip() and b'\0' not in raw, '远端文件无效：' + name)
        files[name] = raw
    require(files.keys() == expected, '远端包缺少文件。')
    latest = version(files[PACKAGE + 'SKILL.md'])
    require(latest, '远端 Skill 名称或版本无效。')
    for name in MANIFESTS:
        manifest = decode(files[name].decode())
        require(isinstance(manifest, dict) and manifest.get('name') == 'context-manager'
                and manifest.get('version') == latest, '插件清单与 Skill 的版本不一致。')
    template = content(files[PACKAGE + 'assets/index.html'].decode())
    schema = decode(files[PACKAGE + 'references/project.schema.json'].decode())
    require(isinstance(template, dict) and template.get('stages') and isinstance(schema, dict)
            and isinstance(schema.get('properties'), dict) and 'stages' in schema['properties'] and
            b'interface:' in files[PACKAGE + 'agents/openai.yaml'], '模板、数据结构或界面配置不完整。')
    tree = ast.parse(files[PACKAGE + 'scripts/project.py'].decode())
    require(any(isinstance(n, ast.FunctionDef) and n.name == 'main' for n in tree.body),
            '远端脚本缺少入口。')
    return latest, files


def matches_release(git, commit, prefix, local):
    """允许缺件，但其余文件必须共同对应主线上的一个版本。"""
    def blob_id(raw):
        return hashlib.sha1(b'blob %d\0' % len(raw) + raw, usedforsecurity=False).hexdigest()

    known = {prefix + name: blob_id(raw) for name, raw in local.items()}
    history = git('log', '--first-parent', '--format=%H', commit, '--', prefix)
    for oid in history.decode().splitlines():
        entries = git('ls-tree', '-r', oid, '--', prefix).decode().splitlines()
        hashes = {name: info.split()[-1] for info, name in (s.split('\t', 1) for s in entries)}
        if all(hashes.get(name) == digest for name, digest in known.items()):
            return True
    return False


def read_install(root, names):
    require(root.is_dir() and root.resolve() == root, '找不到独立安装目录或路径含符号链接：' + str(root))
    result = {}
    for name in names:
        path = root / name
        require(path.resolve() == path and not path.is_symlink(), '拒绝跟随链接：' + name)
        if path.exists():
            require(path.is_file() and path.stat().st_nlink == 1 and path.stat().st_size <= LIMIT,
                    '非常规文件、硬链接或文件过大：' + name)
            result[name] = path.read_bytes()
    return result


def replace_file(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        tmp = Path(directory) / path.name
        with tmp.open('xb') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        tmp.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o600)
        os.replace(tmp, path)


def update_direct(root, old, new, changes):
    written = []
    try:
        for name in changes:
            require(read_install(root, [name]).get(name) == old.get(name),
                    '更新期间文件已变化：' + name)
            replace_file(root / name, new[name])
            written.append(name)
        require(read_install(root, new) == new, '更新后复查失败。')
    except BaseException as error:
        unrestored = []
        for name in reversed(written):
            try:
                if read_install(root, [name]).get(name) != new[name]:
                    unrestored.append(name)
                elif name in old:
                    replace_file(root / name, old[name])
                else:
                    (root / name).unlink()
            except (ValueError, OSError):
                unrestored.append(name)
        if unrestored:
            raise ValueError('更新中断，请对照备份核实：' + '、'.join(unrestored)) from error
        raise


def codex(*args):
    data = decode(command(['codex', 'plugin', *args, '--json']).decode())
    require(isinstance(data, dict) and not data.get('errors'), '插件管理器报告错误，请检查安装。')
    return data


def plugin_root(home):
    installed = codex('list', '--marketplace', MARKET).get('installed', [])
    match = [p for p in installed if p.get('pluginId') == 'context-manager@' + MARKET]
    require(len(match) == 1, '未找到唯一的 Context Manager 插件安装。')
    source = match[0].get('marketplaceSource', {})
    require(source.get('sourceType') == 'git' and source.get('ref') in (None, 'main')
            and source.get('source') in (UPSTREAM, UPSTREAM.removesuffix('.git'), 'kev1876/context-manager'),
            '插件市场并非官方 main 来源，已停止。')
    # 部分 CLI 版本的 JSON 省略 ref，另行检查市场快照的实际分支。
    snapshot = Path(match[0].get('source', {}).get('path', ''))
    require(snapshot.is_absolute() and snapshot.parts[-2:] == ('plugins', 'context-manager')
            and (snapshot.parent.parent / '.git/HEAD').read_text().strip() == 'ref: refs/heads/main',
            '无法确认插件市场使用 main，已停止。')
    v = match[0].get('version')
    require(isinstance(v, str) and re.fullmatch(VERSION, v), '无法确认插件版本。')
    return home / 'plugins/cache' / MARKET / 'context-manager' / v, snapshot


def skill_update(check_only=False, repair=False, plugin=False):
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser()
    require(home.is_absolute(), 'CODEX_HOME 需要绝对路径。')
    home = home.resolve()
    target = plugin_root(home)[0] if plugin else home / 'skills/context-manager'
    # 临时裸仓库保留主线历史，用于区分官方旧文件和无法核实的本地修改。
    with tempfile.TemporaryDirectory() as directory:
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0',
                   GIT_ALLOW_PROTOCOL='https' if UPSTREAM.startswith('https://') else 'file')

        def git(*args):
            return command([str(CLT_GIT) if CLT_GIT.is_file() else 'git', '--no-replace-objects',
                            '-c', 'core.hooksPath=' + os.devnull, *args], cwd=directory, env=env)

        git('clone', '--bare', '--quiet', '--no-tags', '--single-branch', '--branch', 'main', UPSTREAM, '.')
        commit = git('rev-parse', '--verify', 'refs/heads/main^{commit}').decode().strip()
        latest, files = distribution(git, commit)
        wanted = files if plugin else {name: files[PACKAGE + name] for name in FILES}
        local = read_install(target, wanted)
        md = (PACKAGE if plugin else '') + 'SKILL.md'
        current = version(local.get(md, b''))
        print(f'本机 {current or "版本未知"}，GitHub main {latest}，提交 {commit}')
        changes = [name for name in wanted if local.get(name) != wanted[name]]
        if not changes and (not plugin or target.name == latest):
            print('已是最新版本，所有分发文件一致。')
            return
        for name in changes:
            print('内容不同' if name in local else '缺失', name)
        require(not check_only, '仅检查，未修改安装。')
        for v in [current, target.name if plugin else None]:
            require(not v or tuple(map(int, v.split('.'))) <= tuple(map(int, latest.split('.'))),
                    '本机版本较新，拒绝降级。')
        require(local, '未找到已安装的文件，请先安装 Context Manager。')
        prefix = PLUGIN if plugin else PLUGIN + PACKAGE
        require(repair or matches_release(git, commit, prefix, local),
                '可能有本地修改或版本混用。请核对差异，确认备份后覆盖才使用 --repair。')
        if plugin:
            extras = [p for p in target.rglob('*') if p.is_symlink() or
                      (not p.is_dir() and p.relative_to(target).as_posix() not in wanted)]
            require(not extras, '插件目录有额外文件，请先保留并核对。')
        backups = home / 'backups'
        require(backups.resolve() == backups, '备份目录含符号链接。')
        backups.mkdir(mode=0o700, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix='context-manager-', dir=backups))
        for name, raw in local.items():
            path = backup / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        require(read_install(backup, wanted) == local and read_install(target, wanted) == local,
                '备份复核失败或原件已变化，停止更新。')
        print('原件备份', backup)
        if plugin:
            codex('marketplace', 'upgrade', MARKET)
            target, snapshot = plugin_root(home)
            require(read_install(snapshot, wanted) == wanted,
                    '市场快照与已核对的 main 提交不符，停止重装，请检查备份。')
            if target.name != latest or not target.exists() or read_install(target, wanted) != wanted:
                codex('add', 'context-manager@' + MARKET)
                target, _ = plugin_root(home)
            require(target.name == latest and read_install(target, wanted) == wanted,
                    '插件更新后复查未通过，已保留备份。')
        else:
            update_direct(target, local, wanted, changes)
        print(f'更新及修复完成，已逐文件复核 {latest} {commit}。请在新会话中使用。')


def main():
    if sys.argv[1:2] == ['skill-update']:
        p = argparse.ArgumentParser(prog='project.py skill-update', description='检查 GitHub main，更新并复核当前安装。')
        actions = p.add_mutually_exclusive_group()
        actions.add_argument('--check-only', action='store_true', help='只核对，不更新')
        actions.add_argument('--repair', action='store_true', help='已确认备份并覆盖有本地修改的分发文件')
        p.add_argument('--plugin', action='store_true', help='通过 Codex CLI 更新插件版')
        skill_update(**vars(p.parse_args(sys.argv[2:])))
        return
    p = argparse.ArgumentParser(description=__doc__, epilog='已有项目先 export，修订导出的 JSON 后再 update。执行与验收须有用户聊天授权。')
    p.add_argument('action', choices=['init', 'export', 'update', 'check'])
    p.add_argument('--root', type=Path, required=True, help='已存在的项目根目录')
    p.add_argument('--page', default=ENTRY, help='项目内已有入口的相对路径，默认 ' + ENTRY)
    p.add_argument('--data', type=Path, help='init 或 update 所需的完整项目 JSON')
    p.add_argument('--status', action='append', default=[], help='聊天授权对应的状态变化，例如 --status plan=active，可重复')
    p.add_argument('--accept-draft', help='仅在用户已明确确认该版本时填写，如 v1')
    a = p.parse_args()
    root = a.root.resolve(strict=True)
    require(root.is_dir(), '找不到项目目录。')
    page = root / a.page
    require(not Path(a.page).is_absolute() and '..' not in Path(a.page).parts and
            page.resolve() == page and root in page.parents and SKILL not in page.parents,
            '入口必须位于项目目录内，不可指向符号链接或 Skill 本身。')
    create = a.action == 'init'
    if create:
        require(a.page == ENTRY and not page.exists(), '请检查原有入口，禁止覆盖或重复创建。')
    else:
        require(page.is_file(), '找不到已有入口，请先核对路径及归属。')
    html = (TEMPLATE if create else page).read_bytes().decode('utf-8')
    old = content(html)
    if a.action == 'export':
        print(json.dumps(old, indent=2, ensure_ascii=False))
        return
    if a.action == 'check':
        verify(old, page, html)
    else:
        require(a.data is not None, '请用 --data 指定本项目数据文件。')
        data = decode(a.data.read_text('utf-8-sig'))
        verify(data, page, html)
        if create:
            require(data['key'] != 'sample', '请另设项目唯一标识。')
        else:
            structure(old)
            continuity(old, data, a)
        body = json.dumps(data, indent=2, ensure_ascii=False).replace('<', r'\u003c')
        m = BLOCK.search(html)
        updated = html[:m.start(1)] + '\n' + body + '\n' + html[m.end(1):]
        updated = re.sub(r'<title>.*?</title>', lambda _: '<title>' + escape(data['title']) + ' · 项目手册</title>', updated, count=1)
        require(content(updated) == data, '数据回读不一致。')
        write_page(page, None if create else html, updated)
    print(page)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, RuntimeError, SyntaxError) as error:
        sys.exit(f'未完成操作。{error}')
