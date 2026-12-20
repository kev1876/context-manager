"""用临时 Git 仓库和隔离的 CODEX_HOME 测试更新，不访问 GitHub。"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = Path('plugins/context-manager')
SKILL = PLUGIN / 'skills/context-manager'
FILES = ('SKILL.md', 'agents/openai.yaml', 'assets/index.html',
         'references/project.schema.json', 'scripts/project.py')
CLT = Path('/Library/Developer/CommandLineTools/usr/bin')
spec = importlib.util.spec_from_file_location('project', ROOT / SKILL / 'scripts/project.py')
project = importlib.util.module_from_spec(spec)
with patch.object(sys, 'dont_write_bytecode', True):
    spec.loader.exec_module(project)


class SkillUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.home = root / 'codex'
        self.target = self.home / 'skills/context-manager'
        self.local = self.target / 'SKILL.md'
        self.remote = root / 'upstream.git'
        checkout = root / 'checkout'
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(HOME=str(root), CODEX_HOME=str(self.home), GIT_ALLOW_PROTOCOL='file',
                   GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        if (CLT / 'git').is_file():
            env['PATH'] = str(CLT) + os.pathsep + env['PATH']
        override = patch.dict(os.environ, env, clear=True)
        override.start()
        self.addCleanup(override.stop)

        def git(*args):
            subprocess.run([shutil.which('git'), '-c', 'user.name=Test', '-c',
                            'user.email=test@example.invalid', *args], cwd=checkout, check=True)

        paths = [SKILL / f for f in FILES]
        for path in paths + [PLUGIN / 'plugin.json', PLUGIN / '.codex-plugin/plugin.json']:
            (checkout / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, checkout / path)
        git('init', '-q', '-b', 'main')
        git('add', 'plugins')
        git('commit', '-qm', 'initial')
        git('branch', 'dev')
        shutil.copytree(checkout / SKILL, self.target)
        self.before = self.local.read_bytes()
        self.latest = self.before + b'\nSame version, new instructions.\n'
        (checkout / SKILL / 'SKILL.md').write_bytes(self.latest)
        git('commit', '-qam', 'same version')
        # 默认分支故意指向旧内容，检查更新是否明确读取 main。
        git('checkout', '-q', 'dev')
        git('clone', '-q', '--bare', '.', str(self.remote))

    def update(self, check_only=False, repair=False):
        with patch.object(project, 'UPSTREAM', str(self.remote)):
            project.skill_update(check_only=check_only, repair=repair, plugin=False)

    def test_same_version_history_and_recheck(self):
        extra = self.target / 'notes.txt'
        extra.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            self.update(check_only=True)
        self.assertEqual(self.local.read_bytes(), self.before)
        self.update()
        self.assertEqual(self.local.read_bytes(), self.latest)
        self.update(check_only=True)
        self.update()
        self.assertEqual(extra.read_bytes(), b'keep')

    def test_missing_file(self):
        self.local.write_bytes(self.latest)
        template = self.target / 'assets/index.html'
        template.unlink()
        self.update()
        self.assertEqual(template.read_bytes(), (ROOT / SKILL / 'assets/index.html').read_bytes())

    def test_empty_file_must_be_confirmed(self):
        self.local.write_bytes(b'')
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.local.read_bytes(), b'')
        self.update(repair=True)
        self.assertEqual(self.local.read_bytes(), self.latest)

    def test_rollback_on_interrupted_write(self):
        template = self.target / 'assets/index.html'
        template.unlink()
        write = project.replace_file

        def interrupt(path, raw):
            if path == template:
                raise OSError('interrupted')
            write(path, raw)

        with patch.object(project, 'replace_file', interrupt), self.assertRaises(OSError):
            self.update()
        self.assertEqual(self.local.read_bytes(), self.before)
        self.assertFalse(template.exists())

    def test_post_install_recheck_and_concurrent_edit(self):
        write = project.replace_file
        note = self.target / 'agents/openai.yaml'

        def concurrent_edit(path, raw):
            write(path, raw)
            if raw == self.latest:
                note.write_bytes(b'concurrent edit')

        with patch.object(project, 'replace_file', concurrent_edit), self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.local.read_bytes(), self.before)
        self.assertEqual(note.read_bytes(), b'concurrent edit')

    def test_plugin_source_must_be_official(self):
        plugin = {'pluginId': 'context-manager@context-manager-tools', 'version': '0.1.16',
                  'marketplaceSource': {'sourceType': 'git', 'source': 'https://example.invalid/other'}}
        with patch.object(project, 'codex', return_value={'installed': [plugin]}) as cli:
            with self.assertRaises(ValueError):
                project.skill_update(plugin=True)
        cli.assert_called_once_with('list', '--marketplace', 'context-manager-tools')

    def test_local_edit_requires_repair_and_backup(self):
        edited = self.before + b'\nLocal edits.\n'
        self.local.write_bytes(edited)
        with self.assertRaises(ValueError):
            self.update()
        self.assertEqual(self.local.read_bytes(), edited)
        self.update(repair=True)
        self.assertEqual(self.local.read_bytes(), self.latest)
        backups = (self.home / 'backups').rglob('SKILL.md')
        self.assertTrue(any(p.read_bytes() == edited for p in backups))

    def test_refuse_downgrade_even_with_repair(self):
        newer = re.sub(rb'(?m)^  version: .*$', b'  version: "999.0.0"', self.before)
        self.local.write_bytes(newer)
        with self.assertRaises(ValueError):
            self.update(repair=True)
        self.assertEqual(self.local.read_bytes(), newer)

    def test_do_not_follow_symlink(self):
        original = self.local.rename(self.home / 'outside.md')
        self.local.symlink_to(original)
        with self.assertRaises((ValueError, OSError)):
            self.update(repair=True)
        self.assertTrue(self.local.is_symlink())
        self.assertEqual(original.read_bytes(), self.before)

    def test_unavailable_upstream(self):
        self.remote = self.remote.with_name('missing.git')
        with self.assertRaises((ValueError, OSError)):
            self.update()
        self.assertEqual(self.local.read_bytes(), self.before)


if __name__ == '__main__':
    unittest.main()
