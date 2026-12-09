#!/usr/bin/env python3
"""Read-only verification of reviewed upstream Git snapshots; never execute their code."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

def git_read(repo, *args):
    return subprocess.check_output(['git','--no-replace-objects','-C',str(repo),*args], stderr=subprocess.PIPE)

def verify(entry, repo):
    revision=entry['revision']
    expected=entry['license_blob']
    path=entry['license_path']
    if not all(isinstance(v,str) and re.fullmatch(r'[0-9a-f]{40}',v) for v in (revision,expected)):
        raise ValueError('Expected pinned SHA-1 commit and license blob')
    if not isinstance(path,str) or not re.fullmatch(r'[A-Za-z0-9_.-]+',path) or path in ('.','..'):
        raise ValueError('Invalid license path')
    if entry.get('execution')!='disabled':
        raise ValueError('Execution is not approved')
    if git_read(repo,'cat-file','-t',revision).strip()!=b'commit':
        raise ValueError('Pinned object is not a commit')
    # A symlink also has a blob SHA but contains a path, not license text.
    tree=git_read(repo,'ls-tree','-z',revision,'--',path)
    entries=tree.split(b'\0')
    if len(entries)!=2 or entries[1]!=b'':
        raise ValueError('License path must identify one regular file')
    metadata,sep,name=entries[0].partition(b'\t')
    fields=metadata.split()
    if not sep or name!=path.encode() or len(fields)!=3 or fields[0] not in (b'100644',b'100755') or fields[1]!=b'blob':
        raise ValueError('License path must identify one regular file')
    actual=fields[2].decode()
    if actual!=expected:
        raise ValueError('License blob differs from pin')
    data=git_read(repo,'cat-file','blob',actual)
    digest=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
    if digest!=expected:
        raise ValueError('License content differs from pin')
    return {'repository':entry['repository'],'revision':revision,'license':entry['license'],
            'license_sha256':hashlib.sha256(data).hexdigest(),'execution':'disabled'}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',required=True)
    p.add_argument('--checkout',required=True,type=Path)
    a=p.parse_args()
    try:
        lock=json.loads(Path(__file__).with_name('upstream-lock.json').read_text())
        if lock['schema']!=1: raise ValueError('Unknown lock schema')
        matches=[e for e in lock['sources'] if e['repository']==a.source]
        if len(matches)!=1: raise ValueError('Unknown or ambiguous source')
        print(json.dumps(verify(matches[0],a.checkout),indent=2))
        return 0
    except (ValueError,KeyError,OSError,subprocess.CalledProcessError) as e:
        p.exit(1,str(e)+'\n')
if __name__=='__main__': raise SystemExit(main())
