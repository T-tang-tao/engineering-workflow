"""Read-only inspection of a trusted repository's existing Git worktrees."""
import argparse
import hashlib
import re
import socket
import json
import os
import subprocess
import sys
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
    if database.exists() and not database.is_file():
        raise WorkspaceError('Database path is not a regular file')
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', default='.')
    parser.add_argument('--branch', required=True)
    parser.add_argument('--runtime', action='store_true', help='Plan isolated local runtime paths')
    parser.add_argument('--port', action='append', default=[], metavar='NAME=NUMBER')
    args = parser.parse_args()
    if args.port and not args.runtime:
        parser.error('--port requires --runtime')
    try:
        result = (plan_runtime(args.repo, args.branch, args.port) if args.runtime
                  else inspect_workspace(args.repo, args.branch))
        print(json.dumps(result, indent=2))
    except (WorkspaceError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
