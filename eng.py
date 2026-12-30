#!/usr/bin/env python3
"""Experimental task resolution and cooperative Git claim protocol."""
import argparse, json, os, re, subprocess, sys, uuid
from pathlib import Path

class WorkflowError(Exception): pass

def git(repo, *args, input=None, env=None):
    p = subprocess.run(['git','-C',str(repo),*args], input=input, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if p.returncode: raise WorkflowError(f'git {args[0]} failed: {p.stderr.strip()}')
    return p.stdout.strip()

def checked_branch(repo, branch):
    if not isinstance(branch,str) or branch.startswith('-') or not branch:
        raise WorkflowError('Invalid branch name')
    git(repo,'check-ref-format','refs/heads/'+branch)
    return branch

def resolve(repo, config, *, issue=None, branch=None, version=None, local=None):
    versions=config['versions']; tasks=config['tasks']
    if sum(x is not None for x in (issue,branch,local)) != 1:
        raise WorkflowError('Choose exactly one of issue, branch, local')
    if local is not None:
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',local):
            raise WorkflowError('Local task slug must be lower-case kebab-case')
        if version is None:
            if len(versions)!=1: raise WorkflowError('Multiple or no active versions: specify version')
            version=next(iter(versions))
        task_id='local-'+uuid.uuid4().hex[:12]
        task={'version':version,'branch':f'experiment/{task_id}-{local}'}
    else:
        if issue is not None:
            task_id=str(issue)
            if task_id not in tasks: raise WorkflowError('Task not registered')
            task=tasks[task_id]
        else:
            matches=[(k,v) for k,v in tasks.items() if v['branch']==branch]
            if len(matches)!=1: raise WorkflowError('Branch mapping missing or ambiguous')
            task_id,task=matches[0]
        if version is not None and version!=task['version']:
            raise WorkflowError('Requested version conflicts with task registry')
        version=task['version']
    if version not in versions: raise WorkflowError('Version is not active')
    base=checked_branch(repo,versions[version]); target=checked_branch(repo,task['branch'])
    protected=set(config['protected'])|set(versions.values())
    if target in protected or (local is None and target.startswith(('eng-claims/','eng-meta/','experiment/'))):
        raise WorkflowError('Task branch is protected or reserved')
    if local is None:
        if not re.fullmatch(r'[1-9][0-9]*',task_id): raise WorkflowError('Invalid issue ID')
        if sum(t['branch']==target for t in tasks.values())!=1: raise WorkflowError('Duplicate branch mapping')
    return {'task':task_id,'version':version,'base':base,'branch':target,
            'pr_target':None if local is not None else base,'mode':'local' if local is not None else 'registered'}

def claim_ref(issue):
    if not re.fullmatch(r'[1-9][0-9]*',str(issue)): raise WorkflowError('Invalid issue ID')
    return 'refs/heads/eng-claims/issue-'+str(issue)

def remote_sha(repo, ref):
    out=git(repo,'ls-remote','--refs','origin',ref)
    if not out: return None
    lines=out.splitlines()
    if len(lines)!=1 or lines[0].split('\t')[1]!=ref: raise WorkflowError('Unexpected remote ref result')
    return lines[0].split('\t')[0]

def make_record(repo, payload, parent=None):
    tree=git(repo,'mktree',input='')
    env={**os.environ,'GIT_AUTHOR_NAME':'Engineering Workflow','GIT_AUTHOR_EMAIL':'engineering-workflow@example.invalid','GIT_COMMITTER_NAME':'Engineering Workflow','GIT_COMMITTER_EMAIL':'engineering-workflow@example.invalid'}
    args=['-c','commit.gpgsign=false','commit-tree',tree]
    if parent: args.extend(['-p',parent])
    return git(repo,*args,input=json.dumps(payload,ensure_ascii=False)+'\n',env=env)

def cas_push(repo, ref, expected, sha):
    git(repo,'push','--no-follow-tags',f'--force-with-lease={ref}:{expected or ""}','origin',f'{sha or ""}:{ref}')
    if remote_sha(repo,ref)!=sha: raise WorkflowError('Remote changed or response uncertain; inspect before retry')

def fetch_commit(repo, source_ref, expected):
    # A per-call ref avoids FETCH_HEAD races between worktrees of one clone.
    temp='refs/eng-local/fetch/'+uuid.uuid4().hex
    try:
        git(repo,'fetch','--no-tags','--no-write-fetch-head','origin',f'{source_ref}:{temp}')
        sha=git(repo,'rev-parse',temp)
        if sha!=expected: raise WorkflowError('Remote changed during fetch; retry resolution')
        return sha
    finally:
        git(repo,'update-ref','-d',temp)

def claim(repo, issue, owner):
    ref=claim_ref(issue)
    if not owner.strip(): raise WorkflowError('Owner required')
    if remote_sha(repo,ref): raise WorkflowError('Task already claimed; explicit handoff required')
    sha=make_record(repo,{'issue':str(issue),'owner':owner,'nonce':uuid.uuid4().hex})
    cas_push(repo,ref,None,sha)
    return {'issue':str(issue),'owner':owner,'claim_sha':sha,'ref':ref}

def release(repo, issue, sha):
    # The SHA is a compare-and-swap version, NOT an authentication secret.
    if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',sha): raise WorkflowError('Invalid claim SHA')
    ref=claim_ref(issue)
    from protocol import read_record
    current,record=read_record(repo,ref)
    if current!=sha or record.get('issue')!=str(issue): raise WorkflowError('Claim changed or invalid; refusing release')
    if 'published' in record or 'handoff' in record:
        raise WorkflowError('Preserve published/handoff checkpoint; use explicit handoff or maintainer recovery after acceptance')
    git(repo,'push','--no-follow-tags',f'--force-with-lease={ref}:{sha}','origin',f':{ref}')
    return {'released':ref}

def start(repo, plan, path, claim_sha=None):
    path=Path(path).resolve()
    if path.exists(): raise WorkflowError('Workspace path already exists; refusing overwrite')
    if plan['mode']=='registered':
        if not claim_sha or remote_sha(repo,claim_ref(plan['task']))!=claim_sha:
            raise WorkflowError('Valid current claim required')
    base_sha=remote_sha(repo,'refs/heads/'+plan['base'])
    if base_sha is None: raise WorkflowError('Remote base branch does not exist')
    # Fetch exact refs, never switch or reset the existing checkout.
    branch_sha=remote_sha(repo,'refs/heads/'+plan['branch'])
    source=plan['branch'] if branch_sha else plan['base']
    expected=branch_sha or base_sha
    sha=fetch_commit(repo,'refs/heads/'+source,expected)
    if plan['mode']=='registered' and remote_sha(repo,claim_ref(plan['task']))!=claim_sha:
        raise WorkflowError('Claim changed during fetch')
    if plan['mode']=='registered':
        from protocol import read_record
        current, record=read_record(repo,claim_ref(plan['task']))
        if current!=claim_sha or record.get('issue')!=plan['task']: raise WorkflowError('Claim changed or invalid before workspace creation')
        checkpoint=record.get('published',{}).get('head') or record.get('handoff',{}).get('checkpoint')
        if checkpoint and sha!=checkpoint: raise WorkflowError('Remote task branch differs from handoff checkpoint; inspect manually')
    # -b deliberately refuses existing local branches; recovery must be explicit.
    git(repo,'worktree','add','-b',plan['branch'],str(path),sha)
    return {**plan,'workspace':str(path),'start_sha':sha,'existing_remote_branch':bool(branch_sha)}

def main():
    from protocol import registry_init, registry_read, register, handoff, validate_pr
    from workflow import version_create, claim_status, resume, publish, register_issue, create_issue, open_pr, verify_version, migrate_issue, promote_local
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--repo',default='.')
    sub=p.add_subparsers(dest='cmd',required=True)
    for name in ('resolve','start'):
        a=sub.add_parser(name)
        group=a.add_mutually_exclusive_group(required=True)
        group.add_argument('--issue'); group.add_argument('--branch'); group.add_argument('--local')
        a.add_argument('--version')
        if name=='start': a.add_argument('--path',required=True); a.add_argument('--claim-sha')
    a=sub.add_parser('registry-init'); a.add_argument('--config',required=True)
    sub.add_parser('registry-show')
    a=sub.add_parser('register'); a.add_argument('--issue',required=True); a.add_argument('--version',required=True); a.add_argument('--branch',required=True)
    a=sub.add_parser('register-existing'); a.add_argument('--issue',required=True); a.add_argument('--version',required=True); a.add_argument('--branch',required=True); a.add_argument('--head-sha',required=True); a.add_argument('--confirm-stopped',action='store_true',required=True)
    a=sub.add_parser('promote-local'); a.add_argument('--issue',required=True); a.add_argument('--version',required=True); a.add_argument('--claim-sha',required=True); a.add_argument('--head-sha',required=True); a.add_argument('--path',required=True); a.add_argument('--confirm-stopped',action='store_true',required=True)
    a=sub.add_parser('claim'); a.add_argument('--issue',required=True); a.add_argument('--owner',required=True)
    a=sub.add_parser('release'); a.add_argument('--issue',required=True); a.add_argument('--claim-sha',required=True); a.add_argument('--confirm',action='store_true',required=True)
    a=sub.add_parser('handoff'); a.add_argument('--issue',required=True); a.add_argument('--claim-sha',required=True); a.add_argument('--recipient',required=True); a.add_argument('--notes',required=True); a.add_argument('--confirm-stopped',action='store_true',required=True)
    a=sub.add_parser('validate-pr'); a.add_argument('--issue',required=True); a.add_argument('--head',required=True); a.add_argument('--base',required=True); a.add_argument('--claim-sha',required=True)
    a=sub.add_parser('version-create'); a.add_argument('--version',required=True); a.add_argument('--source',required=True); a.add_argument('--branch')
    a=sub.add_parser('version-verify'); a.add_argument('--version',required=True)
    a=sub.add_parser('recover-claim'); a.add_argument('--issue',required=True); a.add_argument('--claim-sha',required=True); a.add_argument('--checkpoint',required=True); a.add_argument('--recipient',required=True); a.add_argument('--notes',required=True); a.add_argument('--confirm-stopped-and-unpublished-loss',action='store_true',required=True)
    a=sub.add_parser('status'); a.add_argument('--issue',required=True)
    for name in ('resume','publish','pr-open'):
        a=sub.add_parser(name); a.add_argument('--issue',required=True); a.add_argument('--claim-sha',required=True)
        if name=='pr-open': a.add_argument('--title',required=True); a.add_argument('--body',default='')
    for name in ('register-issue','issue-create'):
        a=sub.add_parser(name); a.add_argument('--version'); a.add_argument('--slug',required=True); a.add_argument('--kind',default='feat')
        if name=='register-issue': a.add_argument('--issue',required=True)
        else: a.add_argument('--title',required=True); a.add_argument('--body',required=True)
    args=p.parse_args(); r=args.repo
    try:
        if args.cmd=='registry-init': result=registry_init(r,json.loads(Path(args.config).read_text()))
        elif args.cmd=='registry-show':
            sha,config=registry_read(r); result={'registry_sha':sha,'config':config}
        elif args.cmd=='register': result=register(r,args.issue,args.version,args.branch)
        elif args.cmd in ('resolve','start'):
            _,config=registry_read(r)
            result=resolve(r,config,issue=args.issue,branch=args.branch,local=args.local,version=args.version)
            if args.cmd=='start': result=start(r,result,args.path,args.claim_sha)
        elif args.cmd=='register-existing': result=migrate_issue(r,args.issue,args.version,args.branch,args.head_sha)
        elif args.cmd=='promote-local': result=promote_local(r,args.issue,args.version,args.claim_sha,args.head_sha,args.path)
        elif args.cmd=='claim':
            _,config=registry_read(r); resolve(r,config,issue=args.issue); result=claim(r,args.issue,args.owner)
        elif args.cmd=='release': result=release(r,args.issue,args.claim_sha)
        elif args.cmd=='handoff': result=handoff(r,args.issue,args.claim_sha,args.recipient,args.notes)
        elif args.cmd=='version-create': result=version_create(r,args.version,args.source,args.branch)
        elif args.cmd=='version-verify':
            result=verify_version(r,args.version)
            if not result['all_integrated']:
                print(json.dumps(result,ensure_ascii=False,indent=2)); return 1
        elif args.cmd=='recover-claim':
            from protocol import recover_claim
            result=recover_claim(r,args.issue,args.claim_sha,args.checkpoint,args.recipient,args.notes,confirmed=args.confirm_stopped_and_unpublished_loss)
        elif args.cmd=='status': result=claim_status(r,args.issue)
        elif args.cmd=='resume': result=resume(r,args.issue,args.claim_sha)
        elif args.cmd=='publish': result=publish(r,args.issue,args.claim_sha)
        elif args.cmd=='pr-open': result=open_pr(r,args.issue,args.claim_sha,args.title,args.body)
        elif args.cmd=='register-issue': result=register_issue(r,args.issue,args.version,args.slug,args.kind)
        elif args.cmd=='issue-create': result=create_issue(r,args.title,args.body,args.version,args.slug,args.kind)
        else: result=validate_pr(r,args.issue,args.head,args.base,args.claim_sha)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (WorkflowError,OSError,ValueError,KeyError,TypeError) as e:
        print(str(e),file=sys.stderr); return 1
    return 0

if __name__=='__main__':
    sys.modules['eng']=sys.modules[__name__]
    sys.exit(main())
