"""Inspect worktrees and run explicitly selected foreground commands."""
import argparse
import hashlib
import re
import socket
import json
import os
import subprocess
import sys
import stat
import signal
import math
import select
import time
from pathlib import Path


class WorkspaceError(Exception):
    pass


def _git(repo, *args):
    result = subprocess.run(['git', '--no-optional-locks', '-C', str(repo), *args],
                            capture_output=True, check=False)
    if result.returncode:
        raise WorkspaceError(f'git {args[0]} failed: {os.fsdecode(result.stderr).strip()}')
    return result.stdout


def _line(repo, *args):
    # Remove the output terminator only; path whitespace is meaningful.
    return os.fsdecode(_git(repo, *args).removesuffix(b'\n'))


def parse_worktrees(raw):
    records = []
    record = {}
    for item in raw.split(b'\0'):
        if not item:
            if record:
                if not record.get('worktree'):
                    raise WorkspaceError('Malformed worktree record')
                records.append(record)
                record = {}
            continue
        key, _, value = item.partition(b' ')
        key, value = os.fsdecode(key), os.fsdecode(value)
        if key in record:
            raise WorkspaceError('Duplicate worktree field')
        record[key] = value
    if record:
        raise WorkspaceError('Incomplete worktree record')
    return records


def inspect_workspace(repo, branch):
    if not isinstance(branch, str) or not branch or branch.startswith('-'):
        raise WorkspaceError('Expected a branch name')
    ref = 'refs/heads/' + branch
    _git(repo, 'check-ref-format', ref)
    records = parse_worktrees(_git(repo, 'worktree', 'list', '--porcelain', '-z'))
    matches = [r for r in records if r.get('branch') == ref]
    if len(matches) != 1:
        raise WorkspaceError('No unique worktree for branch; inspect before creating or reusing')
    record = matches[0]
    if any(flag in record for flag in ('bare', 'detached', 'prunable')):
        raise WorkspaceError('Worktree is unavailable; do not prune or recreate automatically')
    path = Path(record['worktree'])
    if not path.is_dir():
        raise WorkspaceError('Worktree directory missing; inspect manually')
    common = Path(_line(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()
    actual_common = Path(_line(path, 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve()
    actual_root = Path(_line(path, 'rev-parse', '--show-toplevel')).resolve()
    if common != actual_common or actual_root != path.resolve():
        raise WorkspaceError('Worktree repository or root mismatch')
    head = _line(path, 'rev-parse', 'HEAD')
    if _line(path, 'symbolic-ref', 'HEAD') != ref or record.get('HEAD') != head:
        raise WorkspaceError('Worktree changed during inspection; retry')
    dirty = bool(_git(path, 'status', '--porcelain=v1', '-z', '--untracked-files=all'))
    if _line(path, 'symbolic-ref', 'HEAD') != ref or _line(path, 'rev-parse', 'HEAD') != head:
        raise WorkspaceError('Worktree changed during inspection; retry')
    return {'branch': branch, 'workspace': str(path), 'head': head,
            'dirty': dirty, 'locked': 'locked' in record,
            'note': 'Read-only snapshot; not proof of ownership or authorization to modify or clean up.'}


def plan_runtime(repo, branch, ports=()):
    """Plan opt-in, host-local resources; never create or delete them."""
    snapshot = inspect_workspace(repo, branch)
    path = Path(snapshot['workspace']).resolve()
    gitdir = Path(_line(path, 'rev-parse', '--absolute-git-dir')).resolve()
    runtime = gitdir / 'engineering-runtime'
    database = runtime / 'app.sqlite3'
    for candidate in (runtime, database):
        if candidate.is_symlink():
            raise WorkspaceError('Runtime path is a symlink; inspect manually')
    if runtime.exists() and not runtime.is_dir():
        raise WorkspaceError('Runtime directory path is occupied')
    try:
        database_stat = database.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(database_stat.st_mode):
            raise WorkspaceError('Database path is not a regular file')
        if database_stat.st_nlink != 1:
            raise WorkspaceError('Database path has hard links; inspect manually')
    namespace = hashlib.sha256(os.fsencode(str(gitdir))).hexdigest()[:24]
    env = {'EW_RUNTIME_DIR': str(runtime),
           'EW_DATABASE_PATH': str(database),
           'EW_PROCESS_NAMESPACE': 'ew-' + namespace}
    seen = set()
    sockets = []
    try:
        for spec in ports:
            name, sep, number = spec.partition('=')
            if not sep or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,31}', name) or not re.fullmatch(r'[0-9]{1,5}', number):
                raise WorkspaceError('Expected port NAME=NUMBER (uppercase name)')
            port = int(number)
            key = 'EW_PORT_' + name
            if not 1 <= port <= 65535 or key in env or port in seen:
                raise WorkspaceError('Invalid or duplicate runtime port')
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sockets.append(sock)
            try:
                sock.bind(('127.0.0.1', port))
            except OSError as exc:
                raise WorkspaceError(f'IPv4 loopback TCP port {port} is unavailable: {exc}') from exc
            seen.add(port)
            env[key] = str(port)
        final = inspect_workspace(repo, branch)
        if final['workspace'] != snapshot['workspace'] or final['head'] != snapshot['head']:
            raise WorkspaceError('Worktree changed during runtime planning; retry')
    finally:
        for sock in sockets:
            sock.close()
    return {'workspace': snapshot['workspace'], 'head': snapshot['head'],
            'env': env, 'port_scope': 'IPv4 loopback TCP only',
            'note': 'Read-only plan; ports are not reserved. Applications must explicitly consume these variables. No process, database or directory is created or deleted.'}


def runtime_status(repo, branch):
    """Probe the cooperative foreground lock without creating or removing files."""
    try:
        import fcntl
    except ImportError as exc:
        raise WorkspaceError('Runtime status requires POSIX flock support') from exc
    plan = plan_runtime(repo, branch)
    runtime = Path(plan['env']['EW_RUNTIME_DIR'])
    state = 'not_initialized'
    try:
        directory = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        directory = None
    if directory is not None:
        try:
            try:
                lock = os.open('foreground.lock', os.O_RDONLY | os.O_NOFOLLOW |
                               os.O_NONBLOCK, dir_fd=directory)
            except FileNotFoundError:
                lock = None
            if lock is not None:
                try:
                    info = os.fstat(lock)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                        raise WorkspaceError('Runtime lock is not an owned regular file')
                    try:
                        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        state = 'idle'
                    except BlockingIOError:
                        state = 'busy'
                    live = os.stat('foreground.lock', dir_fd=directory, follow_symlinks=False)
                    if (info.st_dev, info.st_ino) != (live.st_dev, live.st_ino):
                        raise WorkspaceError('Runtime lock changed during status probe')
                finally:
                    os.close(lock)
            directory_stat = os.fstat(directory)
            live_dir = runtime.stat(follow_symlinks=False)
            if (directory_stat.st_dev, directory_stat.st_ino) != (live_dir.st_dev, live_dir.st_ino):
                raise WorkspaceError('Runtime directory changed during status probe')
        finally:
            os.close(directory)
    if plan_runtime(repo, branch) != plan:
        raise WorkspaceError('Runtime plan changed during status probe; retry')
    return {'workspace': plan['workspace'], 'head': plan['head'],
            'foreground_lock': state,
            'note': 'Cooperative lock snapshot only; not proof that all processes have stopped, or authorization to remove resources.'}


def _group_has_live_members(pgid):
    """Inspect only the owned process group while its leader is unreaped."""
    try:
        output = subprocess.check_output(['/bin/ps', '-axo', 'pgid=,stat='], text=True)
        members = []
        for line in output.splitlines():
            fields = line.split()
            if len(fields) != 2 or not fields[0].isdigit():
                raise ValueError('Unexpected process table row')
            if int(fields[0]) == pgid:
                members.append(fields[1])
        if not output.strip():
            raise ValueError('Empty process table')
        return any(not state.startswith('Z') for state in members)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise WorkspaceError(f'Cannot inspect runtime process group: {exc}') from exc


def _signal_group(pgid, sig):
    """Signal a process group whose leader has not been reaped by its owner."""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return
    except PermissionError as exc:
        # Darwin may return EPERM for a group containing only zombies.
        if sys.platform == 'darwin':
            try:
                if not _group_has_live_members(pgid):
                    return
            except WorkspaceError:
                pass
        raise WorkspaceError(f'Cannot signal runtime process group with {sig.name}: {exc}') from exc


_FOREGROUND_SUPERVISOR = '''
import os, subprocess, sys
lock, status = map(int, sys.argv[1:3])
try:
    result = subprocess.call(sys.argv[3:], shell=False, pass_fds=(lock,))
except OSError as exc:
    print(str(exc), file=sys.stderr)
    result = 1
os.write(status, str(result).encode('ascii'))
'''


def _wait_command(command, cwd, env, lock, timeout):
    # A private supervisor owns the process group and reports the actual
    # command's exit status without requiring us to reap the group leader.
    # This also works on macOS Python versions without os.waitid/WNOWAIT.
    if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        raise WorkspaceError('Runtime requires exclusive child reaping (default SIGCHLD)')
    read_fd, write_fd = os.pipe()
    try:
        try:
            child = subprocess.Popen(
                [sys.executable, '-I', '-S', '-c', _FOREGROUND_SUPERVISOR,
                 str(lock), str(write_fd), *command], cwd=cwd, env=env,
                shell=False, pass_fds=(lock, write_fd), start_new_session=True)
        finally:
            os.close(write_fd)
        result = None
        try:
            ready, _, _ = select.select([read_fd], [], [], timeout)
            if not ready:
                result = 124
            else:
                payload = os.read(read_fd, 64)
                if payload:
                    result = int(payload.decode('ascii'))
        except KeyboardInterrupt:
            result = 130
        finally:
            # The supervisor is still our unreaped child, even on normal
            # command exit or pipe EOF. Do not poll/wait before signalling.
            _signal_group(child.pid, signal.SIGTERM)
            time.sleep(0.5)
            _signal_group(child.pid, signal.SIGKILL)
            # killpg returns before the kernel finishes closing every
            # descendant's descriptors. Keep the leader unreaped during
            # this bounded check, so the group ID cannot be reused.
            try:
                deadline = time.monotonic() + 3
                while _group_has_live_members(child.pid):
                    if time.monotonic() >= deadline:
                        raise WorkspaceError('Runtime process group did not quiesce after SIGKILL')
                    time.sleep(0.02)
            finally:
                supervisor_status = child.wait()
        return supervisor_status if result is None else result
    finally:
        os.close(read_fd)


def run_runtime(repo, branch, ports, command, timeout=None):
    """Run an explicit foreground command under a cooperative workspace lock."""
    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise WorkspaceError('Timeout must be positive and finite')
    if not command or not command[0]:
        raise WorkspaceError('Expected a foreground command')
    try:
        import fcntl
    except ImportError as exc:
        raise WorkspaceError('Runtime execution requires POSIX flock support') from exc
    plan = plan_runtime(repo, branch, ports)
    runtime = Path(plan['env']['EW_RUNTIME_DIR'])
    runtime.mkdir(mode=0o700, exist_ok=True)
    directory = os.open(runtime, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        lock = os.open('foreground.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW |
                       os.O_NONBLOCK, 0o600, dir_fd=directory)
        try:
            info = os.fstat(lock)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                raise WorkspaceError('Runtime lock is not an owned regular file')
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise WorkspaceError('Workspace already has a foreground runtime') from exc
            current = plan_runtime(repo, branch, ports)
            if current != plan:
                raise WorkspaceError('Runtime plan changed before startup; retry')
            directory_stat = os.fstat(directory)
            path_stat = runtime.stat(follow_symlinks=False)
            if (directory_stat.st_dev, directory_stat.st_ino) != (path_stat.st_dev, path_stat.st_ino):
                raise WorkspaceError('Runtime directory changed before startup')
            # Refuse a replaced or unlinked lock: the flock would otherwise
            # protect a different inode from the one another runner can open.
            live_lock = os.stat('foreground.lock', dir_fd=directory, follow_symlinks=False)
            held_lock = os.fstat(lock)
            if (held_lock.st_dev, held_lock.st_ino) != (live_lock.st_dev, live_lock.st_ino) or (
                not stat.S_ISREG(live_lock.st_mode) or held_lock.st_nlink != 1 or
                held_lock.st_uid != os.getuid()
            ):
                raise WorkspaceError('Runtime lock changed before startup')
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith('EW_PORT_')}
            env.update(plan['env'])
            # Even an unlimited foreground run must own its process group:
            # Ctrl-C should cancel its descendants rather than orphan them.
            result = _wait_command(command, plan['workspace'], env, lock, timeout)
            return result if result >= 0 else 128 - result
        finally:
            # Do not unlink the persistent lock file, which could split lock ownership.
            os.close(lock)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', default='.')
    parser.add_argument('--branch', required=True)
    parser.add_argument('--runtime', action='store_true', help='Plan isolated local runtime paths')
    parser.add_argument('--runtime-status', action='store_true', help='Probe the existing foreground lock without writing')
    parser.add_argument('--port', action='append', default=[], metavar='NAME=NUMBER')
    parser.add_argument('--timeout', type=float, help='Optional foreground process-group timeout in seconds')
    parser.add_argument('--run', nargs=argparse.REMAINDER, metavar='COMMAND',
                        help='Run a trusted foreground command; this option must be last')
    args = parser.parse_args()
    if args.timeout is not None and args.run is None:
        parser.error('--timeout requires --run')
    if args.runtime_status and (args.runtime or args.port or args.run is not None):
        parser.error('--runtime-status is a standalone read-only operation')
    if args.run is not None and not args.runtime:
        parser.error('--run requires --runtime')
    if args.port and not args.runtime:
        parser.error('--port requires --runtime')
    try:
        if args.run is not None:
            return run_runtime(args.repo, args.branch, args.port, args.run, args.timeout)
        if args.runtime_status:
            print(json.dumps(runtime_status(args.repo, args.branch), indent=2))
            return 0
        result = (plan_runtime(args.repo, args.branch, args.port) if args.runtime
                  else inspect_workspace(args.repo, args.branch))
        print(json.dumps(result, indent=2))
    except (WorkspaceError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
