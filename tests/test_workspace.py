import socket
import sys
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from workspace import WorkspaceError, inspect_workspace, parse_worktrees, plan_runtime, run_runtime, runtime_status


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

    def test_runtime_paths_distinct_and_read_only(self):
        self.add_worktree()
        a = plan_runtime(self.repo, 'main')['env']
        b = plan_runtime(self.repo, 'feat/6-workspace')['env']
        for key in ('EW_RUNTIME_DIR', 'EW_DATABASE_PATH', 'EW_PROCESS_NAMESPACE'):
            self.assertNotEqual(a[key], b[key])
        self.assertFalse(Path(a['EW_RUNTIME_DIR']).exists())
        self.assertFalse(Path(b['EW_RUNTIME_DIR']).exists())
        self.assertEqual(a, plan_runtime(self.repo, 'main')['env'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_runtime_rejects_shared_database_hardlinks(self):
        self.add_worktree()
        first = Path(plan_runtime(self.repo, 'main')['env']['EW_DATABASE_PATH'])
        second = Path(plan_runtime(self.repo, 'feat/6-workspace')['env']['EW_DATABASE_PATH'])
        first.parent.mkdir()
        second.parent.mkdir()
        first.write_bytes(b'preserve original database')
        os.link(first, second)
        for branch in ('main', 'feat/6-workspace'):
            with self.subTest(branch=branch):
                with self.assertRaisesRegex(WorkspaceError, 'hard links'):
                    plan_runtime(self.repo, branch)
                with self.assertRaisesRegex(WorkspaceError, 'hard links'):
                    run_runtime(self.repo, branch, [], [sys.executable, '-c', 'raise SystemExit(99)'])
        self.assertEqual(first.read_bytes(), b'preserve original database')
        self.assertEqual(second.read_bytes(), first.read_bytes())
        self.assertTrue(first.samefile(second))
        self.assertFalse((first.parent / 'foreground.lock').exists())
        self.assertFalse((second.parent / 'foreground.lock').exists())
        second.unlink()  # Test fixture only; the runtime never removes user files.
        self.assertEqual(plan_runtime(self.repo, 'main')['env']['EW_DATABASE_PATH'], str(first))
        self.assertEqual(first.read_bytes(), b'preserve original database')

    def test_runtime_port_conflict_and_validation(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(('127.0.0.1', 0))
            sock.listen()
            with self.assertRaisesRegex(WorkspaceError, 'unavailable'):
                plan_runtime(self.repo, 'main', [f"APP={sock.getsockname()[1]}"])
        for spec in ('APP=0', 'APP=65536', 'bad=42', 'APP=-1'):
            with self.subTest(spec=spec), self.assertRaises(WorkspaceError):
                plan_runtime(self.repo, 'main', [spec])

    def test_runtime_rejects_symlink_without_touching_target(self):
        env = plan_runtime(self.repo, 'main')['env']
        target = self.root / 'external'
        target.mkdir()
        (target / 'keep').write_text('untouched')
        Path(env['EW_RUNTIME_DIR']).symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(WorkspaceError, 'symlink'):
            plan_runtime(self.repo, 'main')
        self.assertEqual((target / 'keep').read_text(), 'untouched')

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_foreground_runtime_env_exit_and_reuse(self):
        path = self.add_worktree()
        code = ("import os, pathlib, sys; "
                "assert pathlib.Path.cwd() == pathlib.Path(sys.argv[1]); "
                "assert pathlib.Path(os.environ['EW_RUNTIME_DIR']).is_dir(); "
                "assert pathlib.Path(os.environ['EW_DATABASE_PATH']).parent == "
                "pathlib.Path(os.environ['EW_RUNTIME_DIR']); sys.exit(7)")
        branch = 'feat/6-workspace'
        self.assertEqual(run_runtime(self.repo, branch, [], [sys.executable, '-c', code,
                                                            str(path.resolve())]), 7)
        self.assertEqual(run_runtime(self.repo, branch, [], [sys.executable, '-c', 'pass']), 0)
        self.assertTrue((Path(plan_runtime(self.repo, branch)['env']['EW_RUNTIME_DIR']) /
                         'foreground.lock').is_file())

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_foreground_lock_conflict_preserves_existing_owner(self):
        import fcntl
        runtime = Path(plan_runtime(self.repo, 'main')['env']['EW_RUNTIME_DIR'])
        runtime.mkdir()
        lock = runtime / 'foreground.lock'
        with lock.open('w') as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(WorkspaceError, 'already has'):
                run_runtime(self.repo, 'main', [], [sys.executable, '-c', 'raise SystemExit(99)'])
        self.assertTrue(lock.is_file())
        self.assertEqual(run_runtime(self.repo, 'main', [], [sys.executable, '-c', 'pass']), 0)

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_foreground_lock_replacement_before_spawn_rejected(self):
        from unittest.mock import patch
        runtime = Path(plan_runtime(self.repo, 'main')['env']['EW_RUNTIME_DIR'])
        lock_path = runtime / 'foreground.lock'
        calls = 0

        def replace_after_acquisition(*args, **kwargs):
            nonlocal calls
            result = plan_runtime(*args, **kwargs)
            calls += 1
            if calls == 2:
                lock_path.rename(runtime / 'displaced.lock')
                lock_path.write_text('replacement')
            return result

        marker = self.root / 'unexpected-child'
        code = 'from pathlib import Path; import sys; Path(sys.argv[1]).touch()'
        with patch('workspace.plan_runtime', side_effect=replace_after_acquisition):
            with self.assertRaisesRegex(WorkspaceError, 'Runtime lock changed'):
                run_runtime(self.repo, 'main', [], [sys.executable, '-c', code, str(marker)])
        self.assertFalse(marker.exists())
        self.assertEqual(lock_path.read_text(), 'replacement')
        self.assertTrue((runtime / 'displaced.lock').is_file())

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_foreground_lock_symlink_rejected(self):
        runtime = Path(plan_runtime(self.repo, 'main')['env']['EW_RUNTIME_DIR'])
        runtime.mkdir()
        target = self.root / 'keep'
        target.write_text('unchanged')
        (runtime / 'foreground.lock').symlink_to(target)
        with self.assertRaises(OSError):
            run_runtime(self.repo, 'main', [], [sys.executable, '-c', 'pass'])
        self.assertEqual(target.read_text(), 'unchanged')

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_runtime_status_missing_busy_idle(self):
        import fcntl
        runtime = Path(plan_runtime(self.repo, 'main')['env']['EW_RUNTIME_DIR'])
        self.assertEqual(runtime_status(self.repo, 'main')['foreground_lock'], 'not_initialized')
        self.assertFalse(runtime.exists())
        runtime.mkdir()
        self.assertEqual(runtime_status(self.repo, 'main')['foreground_lock'], 'not_initialized')
        lock = runtime / 'foreground.lock'
        self.assertFalse(lock.exists())
        with lock.open('w') as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(runtime_status(self.repo, 'main')['foreground_lock'], 'busy')
        self.assertEqual(runtime_status(self.repo, 'main')['foreground_lock'], 'idle')
        self.assertTrue(lock.exists())

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_runtime_status_refuses_symlink_lock(self):
        runtime = Path(plan_runtime(self.repo, 'main')['env']['EW_RUNTIME_DIR'])
        runtime.mkdir()
        target = self.root / 'keep-status'
        target.write_text('unchanged')
        (runtime / 'foreground.lock').symlink_to(target)
        with self.assertRaises(OSError):
            runtime_status(self.repo, 'main')
        self.assertEqual(target.read_text(), 'unchanged')

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_normal_exit_cleans_descendants_and_preserves_exit_status(self):
        import time
        parent_code = (
            "import pathlib, subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', sys.argv[1], *sys.argv[2:]], "
            "close_fds=False); "
            "deadline = time.monotonic() + 5; "
            "exec('while not pathlib.Path(sys.argv[2]).exists() and "
            "time.monotonic() < deadline: time.sleep(0.02)'); "
            "sys.exit(7 if pathlib.Path(sys.argv[2]).exists() else 99)"
        )
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                     start_new_session=True)
        try:
            for ignore_term in (False, True):
                with self.subTest(ignore_term=ignore_term):
                    ready = self.root / f'normal-exit-ready-{ignore_term}'
                    stopped = self.root / f'normal-exit-stopped-{ignore_term}'
                    handler = ('signal.SIG_IGN' if ignore_term else
                               'lambda *_: (pathlib.Path(sys.argv[2]).touch(), sys.exit(0))')
                    child_code = (
                        "import pathlib, signal, sys, time; "
                        f"signal.signal(signal.SIGTERM, {handler}); "
                        "pathlib.Path(sys.argv[1]).touch(); time.sleep(8)"
                    )
                    self.assertEqual(run_runtime(self.repo, 'main', [],
                                                 [sys.executable, '-c', parent_code,
                                                  child_code, str(ready), str(stopped)]), 7)
                    self.assertEqual(stopped.exists(), not ignore_term)
                    self.assertEqual(runtime_status(self.repo, 'main')['foreground_lock'], 'idle')
                    self.assertIsNone(unrelated.poll(), 'unrelated session was terminated')
                    self.assertEqual(run_runtime(self.repo, 'main', [],
                                                 [sys.executable, '-c', 'pass']), 0)
            self.assertEqual(run_runtime(self.repo, 'main', [],
                                         [sys.executable, '-c',
                                          'import os, signal; os.kill(os.getpid(), signal.SIGTERM)']), 143)
        finally:
            unrelated.terminate()
            unrelated.wait(timeout=5)

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_timeout_terminates_foreground_and_releases_lock(self):
        code = "import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)"
        self.assertEqual(run_runtime(self.repo,'main',[],[sys.executable,'-c',code],timeout=0.2),124)
        self.assertEqual(runtime_status(self.repo,'main')['foreground_lock'],'idle')
        self.assertEqual(run_runtime(self.repo,'main',[],[sys.executable,'-c','pass'],timeout=5),0)

    @unittest.skipUnless(os.name == 'posix', 'POSIX runtime only')
    def test_unlimited_foreground_interrupt_cleans_process_group(self):
        import signal
        import time
        from workspace import __file__ as workspace_script

        ready = self.root / 'child-ready'
        stopped = self.root / 'child-stopped'
        child_code = (
            "import pathlib, signal, sys, time\n"
            "def stop(*_):\n"
            "    pathlib.Path(sys.argv[2]).touch()\n"
            "    raise SystemExit(0)\n"
            "signal.signal(signal.SIGTERM, stop)\n"
            "pathlib.Path(sys.argv[1]).touch()\n"
            "time.sleep(60)\n"
        )
        # A separate runner receives SIGINT; its child must receive SIGTERM
        # even though the caller did not supply --timeout.
        runner = subprocess.Popen(
            [sys.executable, workspace_script, '--repo', str(self.repo),
             '--branch', 'main', '--runtime', '--run', sys.executable,
             '-c', child_code, str(ready), str(stopped)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and runner.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            if runner.poll() is not None:
                self.fail(f'runner exited before readiness: {runner.communicate()}')
            self.assertTrue(ready.exists(), 'child never became ready')
            self.assertEqual(runtime_status(self.repo, 'main')['foreground_lock'], 'busy')
            runner.send_signal(signal.SIGINT)
            stdout, stderr = runner.communicate(timeout=10)
            self.assertEqual(runner.returncode, 130, (stdout, stderr))
            self.assertTrue(stopped.exists(), 'child did not receive termination')
            self.assertEqual(runtime_status(self.repo, 'main')['foreground_lock'], 'idle')
            self.assertEqual(run_runtime(self.repo, 'main', [], [sys.executable, '-c', 'pass']), 0)
        finally:
            if runner.poll() is None:
                runner.send_signal(signal.SIGINT)
                try:
                    runner.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    runner.kill()
                    runner.communicate(timeout=65)
            runner.stdout.close()
            runner.stderr.close()

    def test_darwin_zombie_group_permission_error_is_not_cleanup_failure(self):
        import signal
        from unittest.mock import patch
        from workspace import _signal_group

        for table in ('123 Z\n456 S\n', '123 ZN\n123 Z+\n', '456 R\n'):
            with self.subTest(table=table), patch('workspace.sys.platform', 'darwin'), \
                    patch('workspace.os.killpg', side_effect=PermissionError(1, 'denied')), \
                    patch('workspace.subprocess.check_output', return_value=table):
                _signal_group(123, signal.SIGKILL)

    def test_signal_permission_errors_fail_closed_for_live_or_unknown_members(self):
        import signal
        from unittest.mock import patch
        from workspace import _signal_group

        for platform, table in (('darwin', '123 Z\n123 S\n'), ('darwin', ''),
                                ('darwin', 'unexpected row\n'), ('linux', '123 Z\n')):
            with self.subTest(platform=platform, table=table), \
                    patch('workspace.sys.platform', platform), \
                    patch('workspace.os.killpg', side_effect=PermissionError(1, 'denied')), \
                    patch('workspace.subprocess.check_output', return_value=table), \
                    self.assertRaisesRegex(WorkspaceError, 'Cannot signal runtime process group'):
                _signal_group(123, signal.SIGKILL)

    def test_invalid_timeout_does_not_initialize_runtime(self):
        for timeout in (0,-1,float('inf'),float('nan')):
            with self.assertRaisesRegex(WorkspaceError,'positive and finite'):
                run_runtime(self.repo,'main',[],[sys.executable,'-c','pass'],timeout=timeout)
        self.assertEqual(runtime_status(self.repo,'main')['foreground_lock'],'not_initialized')

    def test_invalid_branch_rejected(self):
        with self.assertRaises(WorkspaceError):
            inspect_workspace(self.repo, '--all')


if __name__ == '__main__':
    unittest.main()
