#!/usr/bin/env python3
"""Explicit project installation with opt-in, hash-checked upgrades."""
import argparse, hashlib, json, os, re, sys, tempfile
from pathlib import Path
from eng import git, WorkflowError
SRC=Path(__file__).resolve().parent
FILES=('eng.py','protocol.py','workflow.py','gate.py','workspace.py')
EXTENSION_GROUPS=(('release_plan.py',),('upstream_verify.py','upstream-lock.json'))
EXTENSION_TARGETS={f'.engineering/bin/{name}' for group in EXTENSION_GROUPS for name in group}
MANIFEST='.engineering/install-manifest.json'
CI_FILES=('.github/workflows/engineering-task-route.yml','.engineering/release-policy.json')


def sources(root=None):
    root=SRC if root is None else Path(root)
    targets={f'.engineering/bin/{name}':root/name for name in FILES}
    # Feature branches can omit not-yet-integrated extensions. A partially
    # present extension bundle is an invalid distribution, not an opt-out.
    for group in EXTENSION_GROUPS:
        present=[(root/name).exists() or (root/name).is_symlink() for name in group]
        if any(present):
            if not all(present) or any((root/name).is_symlink() or not (root/name).is_file()
                                       for name in group):
                raise WorkflowError(f'Incomplete or unsafe extension bundle: {group}')
            targets.update({f'.engineering/bin/{name}':root/name for name in group})
    for parent in ('.agents/skills','.claude/skills'):
        targets[f'{parent}/engineering-workflow/SKILL.md']=root/'skills/engineering-workflow/SKILL.md'
    targets['.engineering/README.md']=root/'PILOT-GUIDE.md'
    targets['.engineering/project.example.json']=root/'examples/project.json'
    targets['.engineering/AGENTS.fragment.md']=root/'templates/AGENTS.fragment.md'
    targets[CI_FILES[0]]=root/'templates/task-route.yml'
    targets[CI_FILES[1]]=root/'templates/release-policy.json'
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


def unique_json_object(pairs):
    """Reject ambiguous ownership declarations at every JSON object level."""
    result={}
    for key,value in pairs:
        if key in result:
            raise ValueError('duplicate manifest key')
        result[key]=value
    return result


def load_manifest(root):
    raw=read_target(root,MANIFEST)
    if raw is None:
        return None,{}
    try:
        manifest=json.loads(raw,object_pairs_hook=unique_json_object)
        if not isinstance(manifest,dict) or set(manifest)!={'schema','files'}:
            raise ValueError('invalid manifest shape')
        owned=manifest['files']
        if type(manifest['schema']) is not int or manifest['schema']!=1 or not isinstance(owned,dict) or any(
            name not in (set(sources()) | EXTENSION_TARGETS) or not isinstance(value,str) or
            re.fullmatch(r'[0-9a-f]{64}',value) is None for name,value in owned.items()
        ): raise ValueError('invalid manifest')
    except (ValueError,TypeError,KeyError) as e:
        raise WorkflowError('Invalid installation manifest; repair manually') from e
    return raw,owned


def install(repo,ci=False,*,upgrade=False,dry_run=False):
    root=Path(git(repo,'rev-parse','--show-toplevel')).resolve()
    all_targets=sources()
    old_manifest,owned=load_manifest(root)
    if set(owned)-set(all_targets):
        raise WorkflowError('Installed extension missing from distribution; use the complete source bundle')
    targets={name:source for name,source in all_targets.items() if ci or name not in CI_FILES}
    # CI templates and core CLI form one distribution. Do not silently leave
    # an installed managed gate at a different revision during an upgrade.
    if upgrade and not ci:
        for name in CI_FILES:
            if name not in owned:
                continue
            current=read_target(root,name)
            if current is None or digest(current)!=owned[name]:
                raise WorkflowError(f'Managed CI file missing or modified; resolve manually: {name}')
            if current!=all_targets[name].read_bytes():
                raise WorkflowError(f'Managed CI update required; retry with --upgrade --with-ci: {name}')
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


def adopt_legacy(repo,legacy_root,names,*,dry_run=False):
    """Explicitly attest ownership of selected byte-identical legacy files."""
    root=Path(git(repo,'rev-parse','--show-toplevel')).resolve()
    legacy_root=Path(legacy_root).resolve()
    if not legacy_root.is_dir() or legacy_root==root:
        raise WorkflowError('Use a separate trusted legacy source checkout')
    raw,owned=load_manifest(root)
    current_sources=sources()
    old_sources=sources(legacy_root)
    if not names or len(set(names))!=len(names):
        raise WorkflowError('Specify distinct --adopt-file paths explicitly')
    adopted=[]; unchanged=[]; verified=[]
    for name in names:
        if name not in current_sources or name not in old_sources:
            raise WorkflowError(f'Unknown installation target: {name}')
        source=old_sources[name].relative_to(legacy_root).as_posix()
        expected=read_target(legacy_root,source)
        current=read_target(root,name)
        if expected is None or current is None or current!=expected:
            raise WorkflowError(f'Legacy file missing or differs; reconcile manually: {name}')
        checksum=digest(current)
        if name in owned:
            if owned[name]!=checksum:
                raise WorkflowError(f'Managed file modified: {name}')
            unchanged.append(name)
        else:
            adopted.append(name); owned[name]=checksum
        verified.append((name,current))
    if not dry_run and adopted:
        for name,current in verified:
            if read_target(root,name)!=current:
                raise WorkflowError(f'File changed during migration: {name}')
        data=(json.dumps({'schema':1,'files':owned},sort_keys=True,indent=2)+'\n').encode()
        write_target(root,MANIFEST,data,raw)
    return {'root':str(root),'adopted':adopted,'unchanged':unchanged,'dry_run':dry_run,
            'note':'Explicit ownership attestation only; no installed file changed. Review manifest before upgrade.'}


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
    mode.add_argument('--adopt-legacy',metavar='TRUSTED_SOURCE_DIR')
    p.add_argument('--adopt-file',action='append',default=[])
    p.add_argument('--dry-run',action='store_true'); a=p.parse_args()
    if (a.uninstall or a.adopt_legacy) and a.with_ci:
        p.error('--with-ci cannot be used with uninstall or adoption')
    if bool(a.adopt_legacy)!=bool(a.adopt_file):
        p.error('--adopt-legacy and one or more --adopt-file paths are required together')
    try:
        if a.adopt_legacy: result=adopt_legacy(a.repo,a.adopt_legacy,a.adopt_file,dry_run=a.dry_run)
        elif a.uninstall: result=uninstall(a.repo,dry_run=a.dry_run)
        else: result=install(a.repo,a.with_ci,upgrade=a.upgrade,dry_run=a.dry_run)
        print(json.dumps(result,indent=2)); return 0
    except (WorkflowError,OSError) as e: print(e,file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
