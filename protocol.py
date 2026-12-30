"""Remote registry and cooperative handoff; no GitHub API or server enforcement."""
import json, re, uuid
from eng import git, remote_sha, checked_branch, resolve, WorkflowError, claim_ref, make_record, cas_push, fetch_commit

REGISTRY = 'refs/heads/eng-meta/registry'

def read_record(repo, ref):
    sha = remote_sha(repo, ref)
    if sha is None:
        raise WorkflowError(f'Remote record missing: {ref}')
    fetch_commit(repo, ref, sha)
    try:
        value = json.loads(git(repo, 'show', '-s', '--format=%B', sha))
    except ValueError as exc:
        raise WorkflowError('Malformed remote record') from exc
    if not isinstance(value, dict):
        raise WorkflowError('Malformed remote record')
    return sha, value

def check_registry(repo, config):
    if not isinstance(config, dict) or set(config) != {'protected','versions','tasks'}:
        raise WorkflowError('Registry requires protected, versions and tasks')
    if not isinstance(config['protected'], list) or not isinstance(config['versions'], dict) or not isinstance(config['tasks'], dict):
        raise WorkflowError('Malformed registry')
    protected = set(checked_branch(repo,b) for b in config['protected'])
    bases = [checked_branch(repo,b) for b in config['versions'].values()]
    if len(set(bases)) != len(bases) or set(bases)&protected:
        raise WorkflowError('Version branches must be distinct from protected branches')
    for version, branch in config['versions'].items():
        if not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.-]+)?',version) or not branch.startswith('version/'):
            raise WorkflowError('V0.2 requires semantic version IDs and version/ branches')
        if not remote_sha(repo,'refs/heads/'+branch):
            raise WorkflowError(f'Missing remote version branch: {branch}')
    for task in config['tasks']:
        plan = resolve(repo,config,issue=task)
        if not plan['branch'].startswith(('feat/','fix/','test/','docs/','chore/','refactor/','perf/','ci/','build/')):
            raise WorkflowError('Task branch prefix is not allowed')
    return config

def registry_init(repo, config):
    check_registry(repo,config)
    if remote_sha(repo,REGISTRY): raise WorkflowError('Registry already initialized')
    sha = make_record(repo,{'schema':1,'config':config,'nonce':uuid.uuid4().hex})
    cas_push(repo,REGISTRY,None,sha)
    return {'registry_sha':sha}

def registry_read(repo):
    sha, record = read_record(repo,REGISTRY)
    if record.get('schema') != 1: raise WorkflowError('Unsupported registry schema')
    return sha, check_registry(repo,record['config'])

def register(repo, issue, version, branch, *, existing_head=None):
    issue=str(issue)
    sha, config=registry_read(repo)
    desired={'version':version,'branch':branch}
    already=issue in config['tasks']
    if already and config['tasks'][issue]!=desired:
        raise WorkflowError('Existing task mapping cannot be changed')
    if already and existing_head is None:
        return {'registry_sha':sha,'task':issue,'unchanged':True}
    config['tasks'][issue]=desired
    check_registry(repo,config)
    ref='refs/heads/'+branch
    head=remote_sha(repo,ref)
    if existing_head is None:
        if head: raise WorkflowError('Existing unregistered branch requires explicit migration')
    else:
        if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',existing_head) or head!=existing_head:
            raise WorkflowError('Existing branch HEAD differs from explicit migration SHA')
        base_ref='refs/heads/'+config['versions'][version]
        base=remote_sha(repo,base_ref)
        if not base: raise WorkflowError('Version base missing')
        fetch_commit(repo,base_ref,base)
        fetch_commit(repo,ref,head)
        # Conservative migration: the selected version's current head must
        # already be in the branch history. Never merge/rebase automatically.
        from workflow import is_ancestor
        if not is_ancestor(repo,base,head):
            raise WorkflowError('Existing branch must contain current version HEAD; reconcile manually')
        if remote_sha(repo,base_ref)!=base or remote_sha(repo,ref)!=head:
            raise WorkflowError('Migration inputs changed; inspect and retry')
    if already:
        if remote_sha(repo,REGISTRY)!=sha: raise WorkflowError('Registry changed; inspect and retry')
        return {'registry_sha':sha,'task':issue,'unchanged':True,'migration_head':head}
    payload={'schema':1,'config':config,'nonce':uuid.uuid4().hex}
    if existing_head is not None:
        payload['migration']={'issue':issue,'branch':branch,'head':head,'base':base}
    new=make_record(repo,payload,parent=sha)
    cas_push(repo,REGISTRY,sha,new)
    if existing_head is not None and (remote_sha(repo,ref)!=head or remote_sha(repo,base_ref)!=base):
        raise WorkflowError('Registry migration committed but refs changed; inspect mapping before proceeding')
    return {'registry_sha':new,'task':issue,'unchanged':False,**({'migration_head':head} if existing_head is not None else {})}

def handoff(repo, issue, claim_sha, recipient, notes):
    _, config=registry_read(repo); plan=resolve(repo,config,issue=str(issue))
    ref=claim_ref(issue); current, record=read_record(repo,ref)
    if current!=claim_sha or record.get('issue')!=str(issue): raise WorkflowError('Claim changed or invalid')
    if not recipient.strip() or recipient==record.get('owner') or not notes.strip(): raise WorkflowError('Distinct recipient and handoff notes required')
    if git(repo,'branch','--show-current')!=plan['branch']: raise WorkflowError('Run handoff from the task worktree')
    if git(repo,'status','--porcelain','--untracked-files=all'): raise WorkflowError('Uncommitted or untracked files prevent handoff')
    head=git(repo,'rev-parse','HEAD')
    if remote_sha(repo,'refs/heads/'+plan['branch'])!=head: raise WorkflowError('Push the exact task HEAD before handoff')
    if record.get('published') and record['published']['head']!=head: raise WorkflowError('Publish current HEAD through eng before handoff')
    payload={'issue':str(issue),'owner':recipient,'nonce':uuid.uuid4().hex,'handoff':{'from':record['owner'],'checkpoint':head,'notes':notes,'previous_claim':current}}
    if record.get('published'): payload['published']=record['published']
    new=make_record(repo,payload,parent=current)
    cas_push(repo,ref,current,new)
    # Handoff cannot lease an unchanged task ref. Detect an out-of-band
    # change without rolling back a potentially completed ownership transfer.
    if remote_sha(repo,'refs/heads/'+plan['branch'])!=head:
        raise WorkflowError('Handoff record updated but task checkpoint changed; inspect status before recovery')
    return {'claim_sha':new,**payload}

def validate_pr(repo, issue, head, base, claim_sha):
    revision, config=registry_read(repo); plan=resolve(repo,config,issue=str(issue))
    if head!=plan['branch'] or base!=plan['pr_target']: raise WorkflowError('PR head or target differs from remote task mapping')
    current, record=read_record(repo,claim_ref(issue))
    if current!=claim_sha or record.get('issue')!=str(issue): raise WorkflowError('Claim changed or invalid')
    head_sha=remote_sha(repo,'refs/heads/'+head)
    if head_sha is None: raise WorkflowError('PR head has not been pushed')
    if remote_sha(repo,REGISTRY)!=revision or remote_sha(repo,claim_ref(issue))!=current:
        raise WorkflowError('Registry or claim changed; revalidate')
    return {'valid':True,'task':str(issue),'head':head,'head_sha':head_sha,'base':base,'registry_sha':revision,'claim_sha':current,'enforcement':'advisory-only'}


def recover_claim(repo, issue, claim_sha, checkpoint, recipient, notes, *, confirmed=False):
    """Explicit operator recovery from a reviewed remote checkpoint, no old host needed."""
    if not confirmed:
        raise WorkflowError('Confirm old executor has stopped and accept loss of unpublished work')
    for value in (claim_sha, checkpoint):
        if not isinstance(value,str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',value):
            raise WorkflowError('Full claim and checkpoint SHA required')
    rev,config=registry_read(repo)
    plan=resolve(repo,config,issue=str(issue))
    ref=claim_ref(issue)
    current,record=read_record(repo,ref)
    if current!=claim_sha or record.get('issue')!=str(issue):
        raise WorkflowError('Claim changed or invalid')
    owner=record.get('owner')
    if not isinstance(owner,str) or not owner.strip() or not recipient.strip() or recipient==owner or not notes.strip():
        raise WorkflowError('Distinct recipient and recovery notes required')
    published=record.get('published')
    handoff_record=record.get('handoff')
    known=(published or {}).get('head') or (handoff_record or {}).get('checkpoint')
    if known!=checkpoint or (published and published.get('base')!=plan['base']):
        raise WorkflowError('Checkpoint differs from authorized remote record')
    task_ref='refs/heads/'+plan['branch']
    if remote_sha(repo,task_ref)!=checkpoint:
        raise WorkflowError('Remote task differs from reviewed checkpoint')
    fetch_commit(repo,task_ref,checkpoint)
    if (remote_sha(repo,REGISTRY)!=rev or remote_sha(repo,task_ref)!=checkpoint or
            remote_sha(repo,ref)!=current):
        raise WorkflowError('Recovery snapshot changed; inspect before retry')
    payload={**record,'owner':recipient,'nonce':uuid.uuid4().hex,
             'handoff':{'from':owner,'checkpoint':checkpoint,'notes':notes,
                        'previous_claim':current,'kind':'operator-recovery'}}
    new=make_record(repo,payload,parent=current)
    cas_push(repo,ref,current,new)
    if (remote_sha(repo,task_ref)!=checkpoint or remote_sha(repo,REGISTRY)!=rev or
            remote_sha(repo,ref)!=new):
        raise WorkflowError('Recovery claim updated but remote snapshot changed; inspect status')
    return {'claim_sha':new,**payload}
