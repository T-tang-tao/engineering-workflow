"""Read-only validation of a same-repository task PR from trusted base code.
Does not authorize merges, authenticate claim owners, or run PR code.
"""
import argparse, json, re, sys
from pathlib import Path
from eng import WorkflowError, remote_sha, resolve, claim_ref, checked_branch, fetch_commit, git
from protocol import REGISTRY, registry_read, read_record

def verify_remote_snapshot(repo, expected):
    """Re-read all relevant refs in one advertisement before returning."""
    raw=git(repo,'ls-remote','--refs','origin',*expected)
    actual={}
    for line in raw.splitlines():
        sha, sep, ref=line.partition('\t')
        if not sep or ref not in expected or ref in actual:
            raise WorkflowError('Unexpected remote snapshot result')
        actual[ref]=sha
    if actual!=expected:
        raise WorkflowError('Remote snapshot changed during validation; rerun gate')


def verify_live_pr(event, live):
    """Fail closed if the current API PR no longer matches the event route."""
    number=event['number']
    if type(number) is not int or number <= 0 or live['number']!=number or live['state']!='open':
        raise WorkflowError('Live PR is not the same open pull request')
    pr=event['pull_request']
    identity=event['repository']['full_name']
    for side in ('head','base'):
        expected=pr[side]
        actual=live[side]
        if (expected['repo']['full_name']!=identity or
                actual['repo']['full_name']!=identity or
                actual['ref']!=expected['ref'] or actual['sha']!=expected['sha']):
            raise WorkflowError(f'Live PR {side} changed; rerun gate')

def check_event(repo,event,release_policy=None):
    pr=event['pull_request']; identity=event['repository']['full_name']
    if pr['head']['repo']['full_name']!=identity or pr['base']['repo']['full_name']!=identity:
        raise WorkflowError('Cross-repository PR unsupported by pilot gate')
    head=pr['head']['ref']; base=pr['base']['ref']; sha=pr['head']['sha']
    base_sha=pr['base'].get('sha')
    for label, value in (('head',sha),('base',base_sha)):
        if not isinstance(value,str) or not re.fullmatch(r'(?:[a-f0-9]{40}|[a-f0-9]{64})',value):
            raise WorkflowError(f'Invalid event {label} SHA')
    checked_branch(repo,head); checked_branch(repo,base)
    base_ref='refs/heads/'+base
    if remote_sha(repo,base_ref)!=base_sha: raise WorkflowError('Event base is stale')
    rev,config=registry_read(repo)
    versions=[v for v,b in config['versions'].items() if b==head]
    if versions:
        version=versions[0]
        allowed=(release_policy or {}).get('release_targets',{})
        if not isinstance(allowed,dict) or allowed.get(version)!=base or base not in config['protected']:
            raise WorkflowError('Version promotion requires explicit trusted base release policy')
        from workflow import verify_version, is_ancestor
        status=verify_version(repo,version)
        if not status['all_integrated'] or status['version_sha']!=sha or remote_sha(repo,REGISTRY)!=rev:
            raise WorkflowError('Version incomplete, stale or registry changed')
        # A newer stable hotfix must be reconciled into the candidate before
        # promotion; task ancestry alone does not prove stable ancestry.
        fetch_commit(repo,base_ref,base_sha)
        if not is_ancestor(repo,base_sha,sha):
            raise WorkflowError('Stable target has unreconciled commits; update version first')
        if remote_sha(repo,'refs/heads/'+head)!=sha or remote_sha(repo,REGISTRY)!=rev:
            raise WorkflowError('Version or registry changed during validation')
        verify_remote_snapshot(repo,{base_ref:base_sha,'refs/heads/'+head:sha,REGISTRY:rev})
        return {'valid':True,'type':'version','version':version,'head':sha,'base':base,'base_sha':base_sha,'note':'Ancestry only; human acceptance and tests still required'}
    plan=resolve(repo,config,branch=head)
    if base!=plan['pr_target']: raise WorkflowError('Wrong target branch')
    claim_sha,record=read_record(repo,claim_ref(plan['task']))
    if record.get('issue')!=plan['task'] or record.get('published',{}).get('head')!=sha or record['published'].get('base')!=base:
        raise WorkflowError('Head lacks matching published checkpoint')
    if remote_sha(repo,'refs/heads/'+head)!=sha: raise WorkflowError('Event head is stale')
    if remote_sha(repo,REGISTRY)!=rev or remote_sha(repo,claim_ref(plan['task']))!=claim_sha: raise WorkflowError('Registry or claim changed')
    verify_remote_snapshot(repo,{base_ref:base_sha,'refs/heads/'+head:sha,
                                 REGISTRY:rev,claim_ref(plan['task']):claim_sha})
    return {'valid':True,'issue':plan['task'],'head':sha,'base':base,'base_sha':base_sha,'claim_sha':claim_sha,'registry_sha':rev}

def main():
    p=argparse.ArgumentParser(); p.add_argument('--repo',default='.'); p.add_argument('--event',required=True); p.add_argument('--release-policy'); p.add_argument('--live-pr',help='Only verify fresh API PR metadata against the event'); a=p.parse_args()
    try:
        if a.live_pr:
            verify_live_pr(json.loads(Path(a.event).read_text()),json.loads(Path(a.live_pr).read_text()))
            return 0
        policy=json.loads(Path(a.release_policy).read_text()) if a.release_policy else None
        print(json.dumps(check_event(a.repo,json.loads(Path(a.event).read_text()),policy))); return 0
    except (WorkflowError,KeyError,TypeError,ValueError,OSError) as e: print(f'Engineering gate: {e}',file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
