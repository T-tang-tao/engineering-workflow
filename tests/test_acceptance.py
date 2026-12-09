"""Installed CLI end-to-end acceptance against disposable local Git only.

No GitHub credentials, network calls, Agent hosts or production refs are used.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from eng import git, remote_sha

SOURCE = Path(__file__).resolve().parents[1]


class InstalledAcceptance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.origin = self.root / 'origin.git'
        self.a = self.root / 'machine-a'
        self.b = self.root / 'machine-b'
        self.run_process('git', 'init', '--bare', '--initial-branch=main', self.origin)
        self.run_process('git', 'clone', self.origin, self.a)
        self.identity(self.a, 'A')
        (self.a / 'README.md').write_text('fixture\n', encoding='utf-8')
        git(self.a, 'add', 'README.md')
        git(self.a, 'commit', '-m', 'chore: seed fixture')
        git(self.a, 'push', 'origin', 'main')
        for v in ('v1.0.0', 'v0.9.1'):
            git(self.a, 'push', 'origin', 'HEAD:refs/heads/version/' + v)
        self.run_process('git', 'clone', self.origin, self.b)
        self.identity(self.b, 'B')
        for clone in (self.a, self.b):
            self.run_process(sys.executable, SOURCE / 'install.py', '--repo', clone, '--with-ci')
            for folder in ('.agents/skills', '.claude/skills'):
                self.assertTrue((clone / folder / 'engineering-workflow/SKILL.md').is_file())
            self.assertTrue((clone / '.github/workflows/engineering-task-route.yml').is_file())
        self.config = self.root / 'project.json'
        self.config.write_text(json.dumps({
            'protected': ['main'],
            'versions': {'v1.0.0': 'version/v1.0.0', 'v0.9.1': 'version/v0.9.1'},
            'tasks': {
                '101': {'version': 'v1.0.0', 'branch': 'feat/101-alpha'},
                '102': {'version': 'v1.0.0', 'branch': 'feat/102-beta'},
                '103': {'version': 'v0.9.1', 'branch': 'fix/103-patch'},
            },
        }), encoding='utf-8')
        self.cli(self.a, self.a, 'registry-init', '--config', self.config)

    def run_process(self, *args, expected=0):
        result = subprocess.run([str(a) for a in args], capture_output=True,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def cli(self, installation, work, *args, expected=0):
        result = self.run_process(sys.executable, installation / '.engineering/bin/eng.py',
                                  '--repo', work, *args, expected=expected)
        return json.loads(result.stdout) if expected == 0 else result

    def identity(self, repo, label):
        git(repo, 'config', 'user.name', 'Fixture ' + label)
        git(repo, 'config', 'user.email', label + '@example.invalid')
        git(repo, 'config', 'commit.gpgsign', 'false')

    def task(self, clone, issue, path):
        claim = self.cli(clone, clone, 'claim', '--issue', issue, '--owner', clone.name)
        return self.cli(clone, clone, 'start', '--issue', issue, '--path', path,
                        '--claim-sha', claim['claim_sha']), claim['claim_sha']

    def commit_and_publish(self, clone, work, issue, marker, name):
        self.identity(work, clone.name)
        (work / (name + '.txt')).write_text(name + '\n', encoding='utf-8')
        git(work, 'add', name + '.txt')
        git(work, 'commit', '-m', 'feat: ' + name)
        return self.cli(clone, work, 'publish', '--issue', issue, '--claim-sha', marker)

    def merge_fixture(self, version, branch, expected_head):
        # Simulate an authorized maintainer merge only in the disposable bare origin.
        ref = 'refs/heads/' + version
        base = remote_sha(self.a, ref)
        git(self.a, 'fetch', 'origin', 'refs/heads/' + branch)
        self.assertEqual(git(self.a, 'rev-parse', 'FETCH_HEAD'), expected_head)
        work = self.root / ('merge-' + branch.split('/')[-1])
        git(self.a, 'fetch', 'origin', ref)
        self.assertEqual(git(self.a, 'rev-parse', 'FETCH_HEAD'), base)
        git(self.a, 'worktree', 'add', '--detach', str(work), base)
        git(work, 'merge', '--no-ff', '--no-edit', expected_head)
        merge = git(work, 'rev-parse', 'HEAD')
        self.assertEqual(git(work, 'rev-list', '--parents', '-n', '1', merge).split(),
                         [merge, base, expected_head])
        git(work, 'push', 'origin', 'HEAD:' + ref)
        return merge

    def test_installed_cli_parallel_versions_handoff_and_integration(self):
        stable = remote_sha(self.a, 'refs/heads/main')
        self.cli(self.a, self.a, 'resolve', '--local', 'experiment', expected=1)
        local = self.cli(self.a, self.a, 'resolve', '--local', 'experiment', '--version', 'v1.0.0')
        self.assertIsNone(local['pr_target'])
        self.assertEqual(self.cli(self.b, self.b, 'resolve', '--branch', 'fix/103-patch')['version'], 'v0.9.1')
        a1, c1 = self.task(self.a, '101', self.root / 'a1')
        a2, c2 = self.task(self.a, '102', self.root / 'a2')
        b3, c3 = self.task(self.b, '103', self.root / 'b3')
        self.cli(self.b, self.b, 'claim', '--issue', '101', '--owner', 'duplicate', expected=1)
        w1, w2, w3 = map(Path, (a1['workspace'], a2['workspace'], b3['workspace']))
        p1 = self.commit_and_publish(self.a, w1, '101', c1, 'alpha')
        h = self.cli(self.a, w1, 'handoff', '--issue', '101', '--claim-sha', p1['claim_sha'],
                     '--recipient', 'machine-b', '--notes', 'continue alpha', '--confirm-stopped')
        self.cli(self.a, w1, 'publish', '--issue', '101', '--claim-sha', p1['claim_sha'], expected=1)
        restored = self.cli(self.b, self.b, 'start', '--issue', '101',
                            '--path', self.root / 'restored', '--claim-sha', h['claim_sha'])
        self.assertEqual(restored['start_sha'], p1['head_sha'])
        p1 = self.commit_and_publish(self.b, Path(restored['workspace']), '101', h['claim_sha'], 'continued')
        p2 = self.commit_and_publish(self.a, w2, '102', c2, 'beta')
        p3 = self.commit_and_publish(self.b, w3, '103', c3, 'patch')
        self.assertFalse((w2 / 'alpha.txt').exists())
        self.assertFalse((w3 / 'beta.txt').exists())
        self.cli(self.a, self.a, 'version-verify', '--version', 'v1.0.0', expected=1)
        self.merge_fixture(a1['base'], a1['branch'], p1['head_sha'])
        self.cli(self.a, self.a, 'version-verify', '--version', 'v1.0.0', expected=1)
        self.merge_fixture(a2['base'], a2['branch'], p2['head_sha'])
        verified = self.cli(self.b, self.b, 'version-verify', '--version', 'v1.0.0')
        self.assertTrue(verified['all_integrated'])
        self.assertEqual({t['issue'] for t in verified['tasks']}, {'101', '102'})
        self.cli(self.b, self.b, 'version-verify', '--version', 'v0.9.1', expected=1)
        self.merge_fixture(b3['base'], b3['branch'], p3['head_sha'])
        self.assertTrue(self.cli(self.a, self.a, 'version-verify', '--version', 'v0.9.1')['all_integrated'])
        self.assertEqual(remote_sha(self.b, 'refs/heads/main'), stable)
        self.assertEqual(git(self.a, 'branch', '--show-current'), 'main')
        self.assertEqual(git(self.b, 'branch', '--show-current'), 'main')
        self.assertEqual((self.a / 'README.md').read_text(encoding='utf-8'), 'fixture\n')


if __name__ == '__main__':
    unittest.main()
