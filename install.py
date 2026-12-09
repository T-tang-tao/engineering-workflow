#!/usr/bin/env python3
"""Explicit, additive project installation; never overwrite different files."""
import argparse, shutil, sys
from pathlib import Path
from eng import git, WorkflowError
SRC=Path(__file__).resolve().parent
FILES=('eng.py','protocol.py','workflow.py','gate.py','workspace.py')

def install(repo,ci=False):
    root=Path(git(repo,'rev-parse','--show-toplevel')).resolve()
    targets={root/'.engineering/bin'/name:SRC/name for name in FILES}
    for parent in ('.agents/skills','.claude/skills'):
        targets[root/parent/'engineering-workflow/SKILL.md']=SRC/'skills/engineering-workflow/SKILL.md'
    targets[root/'.engineering/README.md']=SRC/'PILOT-GUIDE.md'
    targets[root/'.engineering/project.example.json']=SRC/'examples/project.json'
    targets[root/'.engineering/AGENTS.fragment.md']=SRC/'templates/AGENTS.fragment.md'
    if ci:
        targets[root/'.github/workflows/engineering-task-route.yml']=SRC/'templates/task-route.yml'
        targets[root/'.engineering/release-policy.json']=SRC/'templates/release-policy.json'
    # Refuse symlink destinations, collisions and partial overwrite before writing.
    for dest,source in targets.items():
        for part in [dest,*dest.parents]:
            if part==root: break
            if part.is_symlink(): raise WorkflowError(f'Symlink target not allowed: {part}')
        if dest.exists() and (not dest.is_file() or dest.read_bytes()!=source.read_bytes()):
            raise WorkflowError(f'Existing file differs, merge manually: {dest}')
    created=[]
    for dest,source in targets.items():
        if dest.exists(): continue
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as f: f.write(source.read_bytes())
        created.append(str(dest.relative_to(root)))
    return {'root':str(root),'created':created,'note':'Review and commit installation; merge AGENTS fragment manually; no hooks or rules changed.'}

def main():
    import json
    p=argparse.ArgumentParser(); p.add_argument('--repo',required=True); p.add_argument('--with-ci',action='store_true'); a=p.parse_args()
    try: print(json.dumps(install(a.repo,a.with_ci),indent=2)); return 0
    except (WorkflowError,OSError) as e: print(e,file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
