#!/usr/bin/env python3
"""Read-only release and hotfix planning against explicit remote snapshots."""
import argparse
import json
import re
import sys
from pathlib import Path

from eng import WorkflowError, remote_sha, fetch_commit, checked_branch
from protocol import REGISTRY, registry_read
from workflow import is_ancestor, verify_version


def exact_sha(value):
    if not isinstance(value,str) or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})',value):
        raise WorkflowError('Full commit SHA required')
    return value


def snapshot_ref(repo, branch):
    checked_branch(repo,branch)
    ref='refs/heads/'+branch
    head=remote_sha(repo,ref)
    if not head:
        raise WorkflowError(f'Remote branch missing: {branch}')
    fetch_commit(repo,ref,head)
    return ref,head


def check_snapshot(repo, registry, refs):
    if remote_sha(repo,REGISTRY)!=registry or any(remote_sha(repo,ref)!=sha for ref,sha in refs):
        raise WorkflowError('Remote snapshot changed; regenerate plan')


def hotfix_plan(repo, stable, commit):
    commit=exact_sha(commit)
    registry, config=registry_read(repo)
    if stable not in config['protected']:
        raise WorkflowError('Hotfix source must be a configured protected branch')
    source= snapshot_ref(repo,stable)
    # A locally present object is insufficient: it must be in stable history.
    if not is_ancestor(repo,commit,source[1]):
        raise WorkflowError('Hotfix commit not integrated in selected stable branch')
    refs=[source]; targets=[]
    for version,branch in sorted(config['versions'].items()):
        ref,head=snapshot_ref(repo,branch)
        refs.append((ref,head))
        integrated=is_ancestor(repo,commit,head)
        targets.append({'version':version,'branch':branch,'head':head,
                        'status':'integrated_by_ancestry' if integrated else 'review_backport'})
    check_snapshot(repo,registry,refs)
    return {'stable':stable,'stable_sha':source[1],'hotfix_sha':commit,'registry_sha':registry,
            'targets':targets,'note':'Ancestry only; cherry-pick equivalence requires review. No refs, issues or worktrees changed.'}


def release_plan(repo, version, target, expected_head, policy):
    expected_head=exact_sha(expected_head)
    registry,config=registry_read(repo)
    branch=config['versions'].get(version)
    allowed=policy.get('release_targets',{}) if isinstance(policy,dict) else {}
    if not branch or target not in config['protected'] or not isinstance(allowed,dict) or allowed.get(version)!=target:
        raise WorkflowError('Explicit trusted release policy and registered version required')
    version_ref=snapshot_ref(repo,branch); stable_ref=snapshot_ref(repo,target)
    if version_ref[1]!=expected_head:
        raise WorkflowError('Accepted candidate SHA is stale; regenerate review')
    status=verify_version(repo,version)
    if status['version_sha']!=expected_head or not status['all_integrated']:
        raise WorkflowError('Registered tasks are not all integrated')
    if not is_ancestor(repo,stable_ref[1],expected_head):
        raise WorkflowError('Stable target is not contained in candidate; reconcile hotfixes first')
    check_snapshot(repo,registry,[version_ref,stable_ref])
    return {'version':version,'head_branch':branch,'head_sha':expected_head,'base_branch':target,
            'base_sha':stable_ref[1],'registry_sha':registry,'tasks':status['tasks'],
            'already_in_target':stable_ref[1]==expected_head,
            'authorization':'none','note':'Read-only candidate evidence, not approval. Require current CI, independent review, real acceptance and fresh validation before release.'}


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--repo',default='.')
    sub=p.add_subparsers(dest='command',required=True)
    a=sub.add_parser('hotfix'); a.add_argument('--stable',required=True); a.add_argument('--commit',required=True)
    a=sub.add_parser('release'); a.add_argument('--version',required=True); a.add_argument('--target',required=True)
    a.add_argument('--head-sha',required=True); a.add_argument('--policy',required=True)
    args=p.parse_args()
    try:
        if args.command=='hotfix': result=hotfix_plan(args.repo,args.stable,args.commit)
        else: result=release_plan(args.repo,args.version,args.target,args.head_sha,json.loads(Path(args.policy).read_text()))
        print(json.dumps(result,indent=2)); return 0
    except (WorkflowError,ValueError,KeyError,TypeError,OSError) as e:
        print(str(e),file=sys.stderr); return 1


if __name__=='__main__': sys.exit(main())
