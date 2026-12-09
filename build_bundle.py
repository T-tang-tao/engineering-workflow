#!/usr/bin/env python3
"""Build a deterministic, unsigned candidate installer from one reviewed Git commit."""
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from eng import WorkflowError, git
from release_plan import exact_sha

REQUIRED = (
    'eng.py','protocol.py','workflow.py','gate.py','workspace.py',
    'install.py','release_plan.py','upstream_verify.py','upstream-lock.json',
    'PILOT-GUIDE.md','QUICKSTART-ZH.md','README.md',
    'examples/project.json','templates/AGENTS.fragment.md',
    'templates/release-policy.json','templates/task-route.yml',
    'skills/engineering-workflow/SKILL.md',
)
OPTIONAL = ('LICENSE','CHANGELOG.md','RELEASE-PLANNING.md',
            'LOCAL-PROMOTION-ZH.md','RECOVERY-ZH.md','ACCEPTANCE-ZH.md','UPSTREAM.md')
MAX_FILE = 2 * 1024 * 1024


def raw_git(repo,*args):
    p=subprocess.run(['git','-C',str(repo),*args],capture_output=True)
    if p.returncode:
        raise WorkflowError('Cannot read reviewed Git object: '+p.stderr.decode(errors='replace').strip())
    return p.stdout


def read_blob(repo,sha,path,required):
    entries=raw_git(repo,'ls-tree','-z',sha,'--',path)
    if not entries:
        if required: raise WorkflowError('Missing distribution file: '+path)
        return None
    if not entries.endswith(b'\0') or entries.count(b'\0')!=1:
        raise WorkflowError('Unexpected distribution tree entry: '+path)
    meta,sep,name=entries[:-1].partition(b'\t')
    fields=meta.split()
    if not sep or name!=path.encode() or len(fields)!=3 or fields[0] not in (b'100644',b'100755') or fields[1]!=b'blob':
        raise WorkflowError('Distribution requires regular files: '+path)
    blob=fields[2].decode()
    if int(git(repo,'cat-file','-s',blob))>MAX_FILE:
        raise WorkflowError('Distribution file too large: '+path)
    return raw_git(repo,'cat-file','blob',blob)


def build_bundle(repo,version,sha,output):
    sha=exact_sha(sha)
    if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?',version):
        raise WorkflowError('Invalid candidate version')
    if git(repo,'rev-parse','--verify',sha+'^{commit}')!=sha:
        raise WorkflowError('Expected exact commit object')
    output=Path(output)
    if output.suffix!='.zip':
        raise WorkflowError('Output must be a .zip file')
    files={}
    for path in (*REQUIRED,*OPTIONAL):
        data=read_blob(repo,sha,path,path in REQUIRED)
        if data is not None: files[path]=data
    checksums={p:hashlib.sha256(data).hexdigest() for p,data in sorted(files.items())}
    manifest={'schema':1,'version':version,'source_sha':sha,'files':checksums,
              'authorization':'none','license_file_present':'LICENSE' in files}
    files['BUNDLE-MANIFEST.json']=(json.dumps(manifest,sort_keys=True,indent=2)+'\n').encode()
    result=io.BytesIO()
    with zipfile.ZipFile(result,'w',compression=zipfile.ZIP_STORED) as archive:
        for path,data in sorted(files.items()):
            entry=zipfile.ZipInfo(path,date_time=(1980,1,1,0,0,0))
            entry.create_system=3
            entry.external_attr=0o100644 << 16
            archive.writestr(entry,data)
    bundle=result.getvalue()
    # Exclusive creation; do not replace an existing candidate package.
    with output.open('xb') as f: f.write(bundle)
    return {'version':version,'source_sha':sha,'path':str(output),
            'sha256':hashlib.sha256(bundle).hexdigest(),'files':len(files),
            'license_file_present':manifest['license_file_present'],
            'authorization':'none','note':'Unsigned candidate only; verify reviewed source, license, CI and approval before release.'}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo',default='.'); p.add_argument('--version',required=True)
    p.add_argument('--head-sha',required=True); p.add_argument('--output',required=True)
    a=p.parse_args()
    try:
        print(json.dumps(build_bundle(a.repo,a.version,a.head_sha,a.output),indent=2))
        return 0
    except (WorkflowError,OSError,ValueError) as exc:
        print(str(exc),file=sys.stderr)
        return 1


if __name__=='__main__': sys.exit(main())
