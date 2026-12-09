"""Read-only inspection of a trusted repository's existing Git worktrees."""
import argparse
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', default='.')
    parser.add_argument('--branch', required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_workspace(args.repo, args.branch), indent=2))
    except (WorkspaceError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
