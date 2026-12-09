#!/usr/bin/env python3
"""Explicit project installation with opt-in, hash-checked upgrades."""
import argparse, hashlib, json, os, re, sys, tempfile
from pathlib import Path
from eng import git, WorkflowError
SRC=Path(__file__).resolve().parent
FILES=('eng.py','protocol.py','workflow.py','gate.py')
MANIFEST='.engineering/install-manifest.json'
CI_FILES=('.github/workflows/engineering-task-route.yml','.engineering/release-policy.json')


def sources():
    targets={f'.engineering/bin/{name}':SRC/name for name in FILES}
    for parent in ('.agents/skills','.claude/skills'):
        targets[f'{parent}/engineering-workflow/SKILL.md']=SRC/'skills/engineering-workflow/SKILL.md'
    targets['.engineering/README.md']=SRC/'PILOT-GUIDE.md'
    targets['.engineering/project.example.json']=SRC/'examples/project.json'
    targets['.engineering/AGENTS.fragment.md']=SRC/'templates/AGENTS.fragment.md'
    targets[CI_FILES[0]]=SRC/'templates/task-route.yml'
    targets[CI_FILES[1]]=SRC/'templates/release-policy.json'
    return targets


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_target(root,name):
    dest=root/name
    for part in [dest,*dest.parents]:
        if part==root: break
        if part.is_symlink(): raise WorkflowError(f'Symlink target not allowed: {part}')
        if part.exists() and not (part.is_file() if part==dest else part.is_dir()):
            raise WorkflowError(f'Unexpected file type: {part}')
    return dest.read_bytes() if dest.exists() else None


def write_target(root,name,data,expected):
    dest=root/name
    if read_target(root,name)!=expected:
        raise WorkflowError(f'File changed during installation: {name}')
    dest.parent.mkdir(parents=True,exist_ok=True)
    if expected is None:
        with dest.open('xb') as f: f.write(data)
    else:
        # Replace rather than modifying an existing inode (including hard links).
        fd,path=tempfile.mkstemp(dir=dest.parent); tmp=Path(path)
        try:
            with os.fdopen(fd,'wb') as f: f.write(data)
            tmp.chmod(dest.stat().st_mode & 0o777)
            if read_target(root,name)!=expected:
                raise WorkflowError(f'File changed during installation: {name}')
            os.replace(tmp,dest)
        finally:
            tmp.unlink(missing_ok=True)


def load_manifest(root):
    raw=read_target(root,MANIFEST)
    if raw is None:
        return None,{}
    try:
        manifest=json.loads(raw)
        owned=manifest['files']
        if type(manifest['schema']) is not int or manifest['schema']!=1 or not isinstance(owned,dict) or any(
            name not in sources() or not isinstance(value,str) or
            re.fullmatch(r'[0-9a-f]{64}',value) is None for name,value in owned.items()
        ): raise ValueError('invalid manifest')
    except (ValueError,TypeError,KeyError) as e:
        raise WorkflowError('Invalid installation manifest; repair manually') from e
    return raw,owned


def install(repo,ci=False,*,upgrade=False,dry_run=False):
    root=Path(git(repo,'rev-parse','--show-toplevel')).resolve()
    all_targets=sources()
    old_manifest,owned=load_manifest(root)
    targets={name:source for name,source in all_targets.items() if ci or name not in CI_FILES}
    changes=[]; created=[]; updated=[]; unmanaged=[]
    for name,source in targets.items():
        data=source.read_bytes(); current=read_target(root,name)
        if name in owned and (current is None or digest(current)!=owned[name]):
            raise WorkflowError(f'Managed file missing or modified; resolve manually: {name}')
        if current is None:
            changes.append((name,data,None)); created.append(name); owned[name]=digest(data)
        elif current!=data:
            if not upgrade or name not in owned:
                raise WorkflowError(f'Existing file differs, merge manually: {name}')
            changes.append((name,data,current)); updated.append(name); owned[name]=digest(data)
        elif name not in owned:
            # Identical pre-existing files are not evidence of installer ownership.
            unmanaged.append(name)
    new_manifest=(json.dumps({'schema':1,'files':owned},sort_keys=True,indent=2)+'\n').encode()
    if not dry_run:
        for name,data,expected in changes: write_target(root,name,data,expected)
        if new_manifest!=old_manifest: write_target(root,MANIFEST,new_manifest,old_manifest)
    return {'root':str(root),'created':created,'updated':updated,'unmanaged':unmanaged,'dry_run':dry_run,
            'note':'Review and commit installation; merge AGENTS fragment manually; no hooks or rules changed.'}


def uninstall(repo,*,dry_run=False):
    """Remove only unchanged files explicitly owned by a valid manifest."""
    root=Path(git(repo,'rev-parse','--show-toplevel')).resolve()
    raw,owned=load_manifest(root)
    if raw is None:
        return {'root':str(root),'removed':[],'dry_run':dry_run,
                'note':'No installation manifest; no files removed.'}
    changes=[]
    # Preflight every file before deleting anything. Never recursively remove
    # directories, including empty ones; they may belong to the project.
    for name,expected in sorted(owned.items()):
        current=read_target(root,name)
        if current is None or digest(current)!=expected:
            raise WorkflowError(f'Managed file missing or modified; resolve manually: {name}')
        changes.append((name,current))
    if not dry_run:
        if read_target(root,MANIFEST)!=raw:
            raise WorkflowError('Installation manifest changed; inspect manually')
        for name,current in changes:
            if read_target(root,name)!=current:
                raise WorkflowError(f'File changed during uninstall: {name}')
            (root/name).unlink()
        if read_target(root,MANIFEST)!=raw:
            raise WorkflowError('Installation manifest changed; inspect manually')
        (root/MANIFEST).unlink()
    return {'root':str(root),'removed':[name for name,_ in changes],
            'dry_run':dry_run,'note':'Directories, unmanaged files and Git state preserved. Review changes.'}


def main():
    p=argparse.ArgumentParser(); p.add_argument('--repo',required=True); p.add_argument('--with-ci',action='store_true')
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--upgrade',action='store_true')
    mode.add_argument('--uninstall',action='store_true')
    p.add_argument('--dry-run',action='store_true'); a=p.parse_args()
    if a.uninstall and a.with_ci:
        p.error('--with-ci cannot be used with --uninstall')
    try:
        result=uninstall(a.repo,dry_run=a.dry_run) if a.uninstall else install(a.repo,a.with_ci,upgrade=a.upgrade,dry_run=a.dry_run)
        print(json.dumps(result,indent=2)); return 0
    except (WorkflowError,OSError) as e: print(e,file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
