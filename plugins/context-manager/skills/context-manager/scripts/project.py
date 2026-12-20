#!/usr/bin/env python3
"""离线创建、读取、续写和检查项目手册。只使用 Python 3.9+ 标准库。"""
import argparse
import json
import os
import re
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


def main():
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
    except (ValueError, OSError, RuntimeError) as error:
        sys.exit(f'未完成操作。{error}')
