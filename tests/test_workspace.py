import subprocess
import tempfile
import unittest
from pathlib import Path

from workspace import WorkspaceError, inspect_workspace, parse_worktrees


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('commit', '--allow-empty', '-m', 'init')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], stderr=subprocess.PIPE)

    def add_worktree(self, branch='feat/6-workspace', name='with spaces'):
        path = self.root / name
        self.git('worktree', 'add', '-b', branch, str(path))
        return path

    def test_existing_dirty_worktree_preserved(self):
        path = self.add_worktree()
        (path / 'untracked.txt').write_text('keep me')
        result = inspect_workspace(self.repo, 'feat/6-workspace')
        self.assertEqual(Path(result['workspace']).resolve(), path.resolve())
        self.assertTrue(result['dirty'])
        self.assertEqual((path / 'untracked.txt').read_text(), 'keep me')
        self.assertEqual(self.git('branch', '--show-current').strip(), b'main')

    def test_clean_locked_workspace_is_reported(self):
        path = self.add_worktree()
        self.git('worktree', 'lock', '--reason', 'host-managed', str(path))
        result = inspect_workspace(self.repo, 'feat/6-workspace')
        self.assertTrue(result['locked'])
        self.assertFalse(result['dirty'])

    def test_missing_branch_not_created(self):
        before = self.git('worktree', 'list', '--porcelain', '-z')
        with self.assertRaises(WorkspaceError):
            inspect_workspace(self.repo, 'feat/missing')
        self.assertEqual(self.git('worktree', 'list', '--porcelain', '-z'), before)

    def test_other_branch_not_selected(self):
        self.add_worktree('feat/other')
        result = inspect_workspace(self.repo, 'main')
        self.assertEqual(Path(result['workspace']).resolve(), self.repo.resolve())

    def test_path_whitespace_and_newline_preserved(self):
        raw = b'worktree /tmp/path with space \n\0HEAD abc\0branch refs/heads/feat/a\0\0'
        self.assertEqual(parse_worktrees(raw)[0]['worktree'], '/tmp/path with space \n')

    def test_malformed_records_rejected(self):
        for raw in (b'HEAD abc\0\0', b'worktree /tmp/a\0worktree /tmp/b\0\0', b'worktree /tmp/a'):
            with self.subTest(raw=raw), self.assertRaises(WorkspaceError):
                parse_worktrees(raw)

    def test_installed_workspace_helper_preserves_whitespace_path(self):
        import json, sys
        from install import install
        path=self.add_worktree(name='trailing space ')
        install(self.repo)
        script=self.repo/'.engineering/bin/workspace.py'
        result=subprocess.run([sys.executable,str(script),'--repo',str(self.repo),'--branch','feat/6-workspace'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['workspace'],str(path.resolve()))

    def test_invalid_branch_rejected(self):
        with self.assertRaises(WorkspaceError):
            inspect_workspace(self.repo, '--all')


if __name__ == '__main__':
    unittest.main()
