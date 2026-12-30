"""Explicit, fail-closed task operations on trusted repositories."""
import json, re, subprocess, uuid
from pathlib import Path
from eng import (git, checked_branch, resolve, claim_ref, remote_sha, make_record,
                 fetch_commit, WorkflowError, claim, start)
from protocol import REGISTRY, registry_read, check_registry, register, read_record

PREFIXES=('feat','fix','test','docs','chore','refactor','perf','ci','build')

def choose_version(config, version):
    if version is None:
        if len(config['versions'])!=1: raise WorkflowError('Specify version; no unique active version')
        version=next(iter(config['versions']))
    if version not in config['versions']: raise WorkflowError('Unknown version')
    return version

def atomic_push(repo, updates):
    # All updates must be real changes: a no-op can bypass Git lease checks.
    if any(old==new for _,old,new in updates): raise WorkflowError('Ref transaction requires actual changes')
    args=['push','--atomic','--no-follow-tags']
    args += [f'--force-with-lease={ref}:{old or ""}' for ref,old,new in updates]
    args += ['origin']+[f'{new or ""}:{ref}' for ref,old,new in updates]
    git(repo,*args)
    if any(remote_sha(repo,ref)!=new for ref,old,new in updates):
        raise WorkflowError('Remote transaction outcome changed; inspect before retry')

def version_create(repo, version, source, branch=None):
    revision,config=registry_read(repo)
    branch=branch or f'version/{version}'
    if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.-]+)?',version): raise WorkflowError('Invalid version ID')
    checked_branch(repo,branch)
    if not branch.startswith('version/'): raise WorkflowError('Version branch must start with version/')
    if source not in config['protected'] and source not in config['versions'].values(): raise WorkflowError('Source must be a registered version or protected branch')
    if version in config['versions'] or branch in config['versions'].values() or branch in config['protected']: raise WorkflowError('Version/branch already registered')
    if any(t['branch']==branch for t in config['tasks'].values()): raise WorkflowError('Branch already belongs to task')
    ref='refs/heads/'+branch
    if remote_sha(repo,ref): raise WorkflowError('Version branch already exists; migration required')
    source_ref='refs/heads/'+source; sha=remote_sha(repo,source_ref)
    if not sha: raise WorkflowError('Source branch missing')
    fetch_commit(repo,source_ref,sha)
    config['versions'][version]=branch
    # Distinct contenders must produce distinct commit IDs, even in the same
    # second. Otherwise Git treats an identical target as a no-op and skips leases.
    new=make_record(repo,{'schema':1,'config':config,'nonce':uuid.uuid4().hex},parent=revision)
    atomic_push(repo,[(REGISTRY,revision,new),(ref,None,sha)])
    return {'version':version,'branch':branch,'source':source,'source_sha':sha,'registry_sha':new}

def claim_status(repo, issue):
    _,config=registry_read(repo); plan=resolve(repo,config,issue=str(issue)); ref=claim_ref(issue)
    if not remote_sha(repo,ref): return {**plan,'claimed':False}
    sha,record=read_record(repo,ref)
    if record.get('issue')!=str(issue): raise WorkflowError('Invalid claim record')
    return {**plan,'claimed':True,'claim_sha':sha,'record':record}

def current_claim(repo, issue, sha):
    status=claim_status(repo,issue)
    if not status['claimed'] or status['claim_sha']!=sha: raise WorkflowError('Claim missing or changed')
    return status

def is_ancestor(repo,a,b):
    p=subprocess.run(['git','-C',str(repo),'merge-base','--is-ancestor',a,b],capture_output=True)
    if p.returncode not in (0,1): raise WorkflowError('Cannot determine ancestry')
    return p.returncode==0

def resume(repo, issue, sha):
    plan=current_claim(repo,issue,sha)
    from workspace import inspect_workspace, WorkspaceError
    try:
        local=inspect_workspace(repo,plan['branch'])
    except WorkspaceError as exc:
        raise WorkflowError(str(exc)) from exc
    path=local['workspace']; head=local['head']
    ref='refs/heads/'+plan['branch']; remote=remote_sha(repo,ref)
    checkpoint=plan['record'].get('published',{}).get('head') or plan['record'].get('handoff',{}).get('checkpoint')
    if checkpoint and remote!=checkpoint: raise WorkflowError('Remote differs from last authorized checkpoint; inspect manually')
    if remote:
        fetch_commit(repo,ref,remote)
        if not is_ancestor(repo,remote,head): raise WorkflowError('Existing worktree behind or diverged; reconcile explicitly')
    if remote_sha(repo,claim_ref(issue))!=sha or remote_sha(repo,ref)!=remote:
        raise WorkflowError('Claim or remote task changed during resume; inspect status')
    try:
        final=inspect_workspace(repo,plan['branch'])
    except WorkspaceError as exc:
        raise WorkflowError(str(exc)) from exc
    if final!=local:
        raise WorkflowError('Worktree changed during resume; retry')
    return {**plan,'workspace':path,'head':head,'dirty':final['dirty'],'locked':final['locked']}

def publish(repo, issue, claim_sha):
    plan=current_claim(repo,issue,claim_sha); ref='refs/heads/'+plan['branch']
    if git(repo,'branch','--show-current')!=plan['branch']: raise WorkflowError('Publish from registered task worktree')
    if git(repo,'status','--porcelain','--untracked-files=all'): raise WorkflowError('Commit or preserve all changes before publish')
    head=git(repo,'rev-parse','HEAD'); old=remote_sha(repo,ref)
    base_ref='refs/heads/'+plan['base']; base=remote_sha(repo,base_ref)
    if not base: raise WorkflowError('Missing base branch')
    fetch_commit(repo,base_ref,base)
    if not git(repo,'merge-base',head,base): raise WorkflowError('Task and version have no common ancestor')
    if old:
        fetch_commit(repo,ref,old)
        if not is_ancestor(repo,old,head): raise WorkflowError('Non-fast-forward task publish forbidden')
    record=plan['record']; checkpoint=record.get('published',{}).get('head') or record.get('handoff',{}).get('checkpoint')
    if checkpoint and old!=checkpoint: raise WorkflowError('Remote changed outside authorized publication')
    if old==head and record.get('published',{}).get('head')==head:
        # Idempotent does not mean a stale executor may report success.
        if remote_sha(repo,ref)!=head or remote_sha(repo,claim_ref(issue))!=claim_sha:
            raise WorkflowError('Claim or task branch changed during repeated publish; inspect status')
        return {'unchanged':True,'head_sha':head,'claim_sha':claim_sha,'branch':plan['branch']}
    # A no-change publication can attest an already-pushed checkpoint only by updating claim.
    # Post-check the ref; arbitrary direct writes remain outside cooperative protocol.
    record={**record,'nonce':uuid.uuid4().hex,'published':{'head':head,'base':plan['base']}}
    new=make_record(repo,record,parent=claim_sha)
    updates=[(claim_ref(issue),claim_sha,new)]
    if old!=head: updates.append((ref,old,head))
    atomic_push(repo,updates)
    if remote_sha(repo,ref)!=head: raise WorkflowError('Remote task branch changed; inspect')
    return {'head_sha':head,'claim_sha':new,'branch':plan['branch'],'unchanged':False}

def gh(repo,*args):
    # No shell, no automatic installation/authentication; gh uses current repo and user credentials.
    url=git(repo,'remote','get-url','origin')
    match=re.fullmatch(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?',url)
    if not match: raise WorkflowError('GitHub.com origin required for gh operations')
    try: p=subprocess.run(['gh',*args,'--repo',match.group(1)],cwd=repo,capture_output=True,text=True)
    except FileNotFoundError as e: raise WorkflowError('Install and authenticate GitHub CLI (gh) explicitly') from e
    if p.returncode: raise WorkflowError('gh operation failed; inspect GitHub before retry: '+p.stderr.strip())
    return p.stdout.strip()

def register_issue(repo,issue,version,slug,kind):
    if not re.fullmatch(r'[1-9][0-9]*',str(issue)): raise WorkflowError('Invalid issue number')
    if kind not in PREFIXES or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',slug): raise WorkflowError('Invalid kind or slug')
    _,config=registry_read(repo)
    issue=str(issue); branch=f'{kind}/{issue}-{slug}'
    if issue in config['tasks']:
        # A registered task is authoritative even with multiple active versions.
        # Retrying must never silently change its version or branch.
        plan=resolve(repo,config,issue=issue,version=version)
        if plan['branch']!=branch:
            raise WorkflowError('Requested branch conflicts with task registry')
        version=plan['version']
    else:
        version=choose_version(config,version)
    info=json.loads(gh(repo,'issue','view',issue,'--json','number,state,url'))
    if info.get('number')!=int(issue) or info.get('state')!='OPEN': raise WorkflowError('Issue missing or not open')
    return {**register(repo,issue,version,branch),'issue_url':info['url']}

def migrate_issue(repo,issue,version,branch,head):
    if not re.fullmatch(r'[1-9][0-9]*',str(issue)): raise WorkflowError('Invalid issue number')
    info=json.loads(gh(repo,'issue','view',str(issue),'--json','number,state,url'))
    if info.get('number')!=int(issue) or info.get('state')!='OPEN': raise WorkflowError('Issue missing or not open')
    return {**register(repo,issue,version,branch,existing_head=head),'issue_url':info['url']}

def create_issue(repo,title,body,version,slug,kind):
    if kind not in PREFIXES or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',slug) or not title.strip(): raise WorkflowError('Invalid issue title, kind or slug')
    _,config=registry_read(repo); version=choose_version(config,version)
    # Explicit call only. GitHub issue creation is not atomic with registry update.
    url=gh(repo,'issue','create','--title',title,'--body',body+'\n\nTarget version: '+version+'\n')
    match=re.search(r'/issues/([1-9][0-9]*)$',url)
    if not match: raise WorkflowError('Issue may have been created; inspect before retry: '+url)
    issue=match.group(1)
    try: result=register_issue(repo,issue,version,slug,kind)
    except (WorkflowError,ValueError,KeyError) as e: raise WorkflowError(f'Issue created at {url}; repair via register-issue, do not recreate: {e}') from e
    return result

def promote_local(repo, issue, version, claim_sha, expected_head, path):
    """Copy an explicitly reviewed experiment HEAD to a new claimed task worktree.

    The experiment ref, files and original checkout are retained. Publication
    remains a separate explicit atomic operation. No remote ref is written here.
    """
    if not isinstance(expected_head,str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',expected_head):
        raise WorkflowError('Full experiment HEAD SHA required')
    plan=current_claim(repo,issue,claim_sha)
    if plan['version']!=version:
        raise WorkflowError('Explicit version differs from registered task')
    source=git(repo,'branch','--show-current')
    if not re.fullmatch(r'experiment/local-[0-9a-f]{12}-[a-z0-9]+(?:-[a-z0-9]+)*',source):
        raise WorkflowError('Run promotion from a local experiment worktree')
    def check_source():
        if git(repo,'branch','--show-current')!=source or git(repo,'rev-parse','HEAD')!=expected_head:
            raise WorkflowError('Experiment HEAD changed; review before promotion')
        if git(repo,'status','--porcelain','--untracked-files=all'):
            raise WorkflowError('Commit or preserve all experiment changes first')
    check_source()
    path=Path(path).resolve()
    if path.exists():
        raise WorkflowError('Workspace path already exists; refusing overwrite')
    task_ref='refs/heads/'+plan['branch']
    if remote_sha(repo,task_ref) or plan['record'].get('published') or plan['record'].get('handoff'):
        raise WorkflowError('Existing formal task checkpoint; resume or reconcile instead')
    base_ref='refs/heads/'+plan['base']; base=remote_sha(repo,base_ref)
    if not base:
        raise WorkflowError('Version base missing')
    fetch_commit(repo,base_ref,base)
    if not is_ancestor(repo,base,expected_head):
        raise WorkflowError('Experiment must contain current version HEAD; reconcile explicitly')
    check_source()
    if (remote_sha(repo,base_ref)!=base or remote_sha(repo,task_ref) is not None or
            remote_sha(repo,claim_ref(issue))!=claim_sha):
        raise WorkflowError('Promotion snapshot changed; inspect and retry')
    git(repo,'worktree','add','-b',plan['branch'],str(path),expected_head)
    # A completed local creation is never rolled back over another executor.
    if (remote_sha(repo,claim_ref(issue))!=claim_sha or remote_sha(repo,task_ref) is not None or
            remote_sha(repo,base_ref)!=base):
        raise WorkflowError('Worktree created but remote snapshot changed; preserve and inspect before publishing')
    return {'task':str(issue),'version':version,'branch':plan['branch'],'base':plan['base'],
            'workspace':str(path),'head_sha':expected_head,'experiment':source,
            'claim_sha':claim_sha,'published':False}

def open_pr(repo,issue,claim_sha,title,body):
    plan=current_claim(repo,issue,claim_sha)
    head=remote_sha(repo,'refs/heads/'+plan['branch'])
    if not head or plan['record'].get('published',{}).get('head')!=head: raise WorkflowError('Publish using eng publish before opening PR')
    existing=json.loads(gh(repo,'pr','list','--state','open','--head',plan['branch'],'--json','url,headRefName,baseRefName,headRefOid,isCrossRepository'))
    if existing:
        if len(existing)==1 and existing[0]['baseRefName']==plan['base'] and existing[0]['headRefOid']==head and not existing[0]['isCrossRepository']:
            return {'url':existing[0]['url'],'unchanged':True}
        raise WorkflowError('Existing PR route/head conflict; inspect')
    url=gh(repo,'pr','create','--head',plan['branch'],'--base',plan['base'],'--title',title,'--body',body+'\n\nEngineering task: #'+str(issue)+'\n')
    return {'url':url,'head_sha':head,'base':plan['base']}

def verify_version(repo,version):
    revision,config=registry_read(repo); version=choose_version(config,version); base=config['versions'][version]
    base_ref='refs/heads/'+base; target=remote_sha(repo,base_ref)
    if not target: raise WorkflowError('Version branch missing')
    fetch_commit(repo,base_ref,target)
    tasks=[]
    for issue,task in config['tasks'].items():
        if task['version']!=version: continue
        try:
            claim_sha,rec=read_record(repo,claim_ref(issue)); head=rec.get('published',{}).get('head')
            if not head: raise WorkflowError('No published checkpoint')
            # A deleted task branch cannot be fetched; require preservation until version verification.
            ref='refs/heads/'+task['branch']; current=remote_sha(repo,ref)
            if current!=head: raise WorkflowError('Task ref differs from published checkpoint')
            fetch_commit(repo,ref,head)
            integrated=is_ancestor(repo,head,target)
            if remote_sha(repo,claim_ref(issue))!=claim_sha: raise WorkflowError('Claim changed during verification')
            tasks.append({'issue':issue,'head':head,'integrated':integrated})
        except WorkflowError as e: tasks.append({'issue':issue,'integrated':False,'reason':str(e)})
    if remote_sha(repo,REGISTRY)!=revision or remote_sha(repo,base_ref)!=target: raise WorkflowError('Version or registry changed during verification')
    return {'version':version,'version_sha':target,'all_integrated':bool(tasks) and all(x['integrated'] for x in tasks),'tasks':tasks,'note':'Ancestry only; merge-commit strategy; still require CI and human acceptance'}
