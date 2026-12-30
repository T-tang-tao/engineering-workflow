import concurrent.futures, json, threading, tempfile, unittest, subprocess, sys, os
from pathlib import Path
from unittest.mock import patch
from test_eng import Integration
from eng import claim, start, resolve, git, WorkflowError, remote_sha, claim_ref
from protocol import registry_read, register, handoff, REGISTRY
from workflow import (version_create, claim_status, resume, publish, verify_version,
                      register_issue, create_issue, open_pr)
from gate import check_event, verify_live_pr
from install import install

class Pilot(Integration):
    # Inherited regression cases are suppressed below to avoid counting twice.
    def published_task(self):
        self.init_registry()
        c=claim(self.a,101,'machine-a/session-a')
        plan=resolve(self.a,self.config,issue='101')
        w=Path(start(self.a,plan,self.root/'work',c['claim_sha'])['workspace'])
        (w/'file.txt').write_text('task change'); git(w,'commit','-am','feat: update')
        p=publish(w,101,c['claim_sha'])
        return c,plan,w,p
    def test_pilot_atomic_version_creation(self):
        self.init_registry(); v=version_create(self.a,'v0.7.0','master')
        self.assertEqual(registry_read(self.b)[1]['versions']['v0.7.0'],v['branch'])
        self.assertEqual(remote_sha(self.b,'refs/heads/'+v['branch']),v['source_sha'])
    def test_pilot_concurrent_version_creation(self):
        self.init_registry(); barrier=threading.Barrier(2)
        def run(repo):
            barrier.wait()
            try: return version_create(repo,'v0.7.0','master')
            except WorkflowError: return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool: result=list(pool.map(run,[self.a,self.b]))
        self.assertEqual(sum(x is not None for x in result),1)
    def test_pilot_version_creation_identical_timestamp_race(self):
        from workflow import atomic_push
        self.init_registry()
        barrier=threading.Barrier(2)
        candidates=[]
        def collide(repo,updates):
            candidates.append(updates[0][2])
            barrier.wait(timeout=30)
            return atomic_push(repo,updates)
        def run(repo):
            try: return version_create(repo,'v0.7.0','master')
            except WorkflowError: return None
        # Force both contenders to prepare their commits before either pushes,
        # with identical Git timestamps to reproduce the former no-op race.
        with patch.dict(os.environ,{'GIT_AUTHOR_DATE':'2025-01-01T00:00:00+00:00',
                                    'GIT_COMMITTER_DATE':'2025-01-01T00:00:00+00:00'}):
            with patch('workflow.atomic_push',side_effect=collide):
                with concurrent.futures.ThreadPoolExecutor(2) as pool:
                    results=list(pool.map(run,[self.a,self.b]))
        self.assertEqual(len(set(candidates)),2)
        winners=[x for x in results if x is not None]
        self.assertEqual(len(winners),1)
        self.assertEqual(registry_read(self.b)[0],winners[0]['registry_sha'])
        self.assertEqual(remote_sha(self.b,'refs/heads/version/v0.7.0'),winners[0]['source_sha'])
    def test_pilot_explicit_existing_branch_migration(self):
        self.init_registry()
        branch='feat/301-legacy'
        git(self.a,'push','origin','HEAD:refs/heads/'+branch)
        head=remote_sha(self.a,'refs/heads/'+branch)
        with self.assertRaises(WorkflowError):
            register(self.a,301,'v0.6.0',branch)
        from workflow import migrate_issue
        with patch('workflow.gh',return_value=json.dumps({'number':301,'state':'OPEN','url':'https://github.com/test/test/issues/301'})):
            result=migrate_issue(self.b,301,'v0.6.0',branch,head)
            self.assertFalse(result['unchanged'])
            self.assertTrue(migrate_issue(self.a,301,'v0.6.0',branch,head)['unchanged'])
        self.assertEqual(resolve(self.a,registry_read(self.a)[1],issue='301')['branch'],branch)
        self.assertEqual(remote_sha(self.a,'refs/heads/'+branch),head)

    def test_pilot_migration_rejects_stale_sha_and_wrong_base(self):
        self.init_registry()
        branch='feat/302-legacy'
        git(self.a,'push','origin','HEAD~1:refs/heads/'+branch)
        head=remote_sha(self.a,'refs/heads/'+branch)
        before=registry_read(self.a)[0]
        with self.assertRaises(WorkflowError):
            register(self.a,302,'v0.6.0',branch,existing_head='0'*40)
        with self.assertRaises(WorkflowError):
            register(self.a,302,'v0.5.1',branch,existing_head=head)
        self.assertEqual(registry_read(self.a)[0],before)
        self.assertEqual(remote_sha(self.a,'refs/heads/'+branch),head)

    def test_pilot_migration_rejects_duplicate_mapping(self):
        self.init_registry()
        branch='feat/101-agent-center'
        git(self.a,'push','origin','HEAD:refs/heads/'+branch)
        before=registry_read(self.a)[0]
        with self.assertRaises(WorkflowError):
            register(self.b,303,'v0.6.0',branch,existing_head=remote_sha(self.b,'refs/heads/'+branch))
        self.assertEqual(registry_read(self.a)[0],before)

    def test_pilot_publish_rotates_claim(self):
        c,plan,w,p=self.published_task()
        self.assertNotEqual(c['claim_sha'],p['claim_sha'])
        self.assertEqual(remote_sha(self.b,'refs/heads/'+plan['branch']),p['head_sha'])
        self.assertEqual(claim_status(self.b,101)['record']['published']['head'],p['head_sha'])
        with self.assertRaises(WorkflowError): publish(w,101,c['claim_sha'])
        self.assertTrue(publish(w,101,p['claim_sha'])['unchanged'])
    def test_pilot_stale_executor_after_handoff(self):
        c,plan,w,p=self.published_task()
        h=handoff(w,101,p['claim_sha'],'machine-b/session-b','Tests and remaining tasks')
        (w/'file.txt').write_text('stale change'); git(w,'commit','-am','fix: stale')
        with self.assertRaises(WorkflowError): publish(w,101,p['claim_sha'])
        self.assertEqual(remote_sha(self.b,'refs/heads/'+plan['branch']),p['head_sha'])
        w2=Path(start(self.b,plan,self.root/'restored',h['claim_sha'])['workspace'])
        (w2/'file.txt').write_text('continued'); git(w2,'config','user.name','Test'); git(w2,'config','user.email','test@example.invalid'); git(w2,'commit','-am','feat: continue')
        p2=publish(w2,101,h['claim_sha']); self.assertNotEqual(p2['head_sha'],p['head_sha'])
        self.assertEqual(resume(w2,101,p2['claim_sha'])['head'],p2['head_sha'])
    def test_pilot_resume_preserves_dirty(self):
        c,plan,w,p=self.published_task(); (w/'scratch.txt').write_text('local only')
        result=resume(self.a,101,p['claim_sha']); self.assertTrue(result['dirty']); self.assertEqual(Path(result['workspace']),w)
        self.assertEqual((w/'scratch.txt').read_text(),'local only')
        with self.assertRaises(WorkflowError): publish(w,101,p['claim_sha'])
    def test_pilot_out_of_band_push(self):
        c,plan,w,p=self.published_task(); (w/'file.txt').write_text('out of band'); git(w,'commit','-am','fix: direct push'); git(w,'push','origin','HEAD:refs/heads/'+plan['branch'])
        with self.assertRaises(WorkflowError): publish(w,101,p['claim_sha'])
        with self.assertRaises(WorkflowError): resume(w,101,p['claim_sha'])
    def event(self,plan,p):
        return {'repository':{'full_name':'example/repo'},'pull_request':{'head':{'repo':{'full_name':'example/repo'},'ref':plan['branch'],'sha':p['head_sha']},'base':{'repo':{'full_name':'example/repo'},'ref':plan['base'],'sha':remote_sha(self.b,'refs/heads/'+plan['base'])}}}
    def test_pilot_gate_actual_event(self):
        c,plan,w,p=self.published_task(); event=self.event(plan,p)
        self.assertTrue(check_event(self.b,event)['valid'])
        for base in ['master','version/v0.5.1']:
            event['pull_request']['base']['ref']=base
            with self.assertRaises(WorkflowError): check_event(self.b,event)
    def test_pilot_gate_rejects_live_pr_changes(self):
        import copy
        c,plan,w,p=self.published_task()
        event=self.event(plan,p)
        event['number']=101
        live=copy.deepcopy(event['pull_request'])
        live.update(number=101,state='open')
        verify_live_pr(event,live)
        for side,key,value in (
                ('base','ref','master'),
                ('base','sha','0'*40),
                ('head','ref','feat/other'),
                ('head','sha','0'*40),
                ('head','repo',{'full_name':'other/fork'})):
            changed=copy.deepcopy(live)
            changed[side][key]=value
            with self.subTest(side=side,key=key):
                with self.assertRaisesRegex(WorkflowError,'Live PR .* changed'):
                    verify_live_pr(event,changed)
        for key,value in (('state','closed'),('number',102)):
            changed=copy.deepcopy(live)
            changed[key]=value
            with self.assertRaisesRegex(WorkflowError,'same open pull request'):
                verify_live_pr(event,changed)
    def test_pilot_gate_stale_base(self):
        c,plan,w,p=self.published_task(); event=self.event(plan,p)
        original=event['pull_request']['base']['sha']
        self.assertEqual(check_event(self.b,event)['base_sha'],original)
        git(w,'push','origin','HEAD:refs/heads/'+plan['base'])
        with self.assertRaisesRegex(WorkflowError,'Event base is stale'): check_event(self.b,event)
        fresh=self.event(plan,p)
        self.assertEqual(check_event(self.b,fresh)['base_sha'],p['head_sha'])
    def test_pilot_gate_rejects_head_change_during_validation(self):
        from unittest.mock import patch
        c,plan,w,p=self.published_task()
        event=self.event(plan,p)
        task_ref='refs/heads/'+plan['branch']
        git(w,'commit','--allow-empty','-m','fix: concurrent update')
        changed=False
        def changing_remote(repo,ref):
            nonlocal changed
            sha=remote_sha(repo,ref)
            if ref==task_ref and not changed:
                changed=True
                git(w,'push','origin','HEAD:'+task_ref)
            return sha
        with patch('gate.remote_sha',side_effect=changing_remote):
            with self.assertRaisesRegex(WorkflowError,'Remote snapshot changed'):
                check_event(self.b,event)
        self.assertTrue(changed)

    def test_pilot_gate_missing_or_invalid_base_sha(self):
        c,plan,w,p=self.published_task(); event=self.event(plan,p)
        for invalid in (None,'bad',123):
            event['pull_request']['base']['sha']=invalid
            with self.assertRaisesRegex(WorkflowError,'Invalid event base SHA'): check_event(self.b,event)
        del event['pull_request']['base']['sha']
        with self.assertRaisesRegex(WorkflowError,'Invalid event base SHA'): check_event(self.b,event)
    def test_pilot_gate_fork_and_unpublished(self):
        c,plan,w,p=self.published_task(); event=self.event(plan,p); event['pull_request']['head']['repo']['full_name']='other/fork'
        with self.assertRaises(WorkflowError): check_event(self.b,event)
        event=self.event(plan,p); (w/'file.txt').write_text('unpublished'); git(w,'commit','-am','fix: direct'); git(w,'push','origin','HEAD:refs/heads/'+plan['branch']); event['pull_request']['head']['sha']=git(w,'rev-parse','HEAD')
        with self.assertRaises(WorkflowError): check_event(self.b,event)
    def test_pilot_version_ancestry(self):
        c,plan,w,p=self.published_task(); self.assertFalse(verify_version(self.b,'v0.6.0')['all_integrated'])
        # Simulate authorized integration by fast-forwarding the version ref in the disposable remote.
        git(w,'push','origin','HEAD:refs/heads/'+plan['base'])
        result=verify_version(self.b,'v0.6.0'); self.assertTrue(result['all_integrated']); self.assertEqual(result['version_sha'],p['head_sha'])
    def test_pilot_release_gate(self):
        c,plan,w,p=self.published_task(); event=self.event(plan,p)
        event['pull_request']['head']['ref']=plan['base']; event['pull_request']['base']['ref']='master'
        event['pull_request']['base']['sha']=remote_sha(self.b,'refs/heads/master')
        policy={'release_targets':{'v0.6.0':'master'}}
        with self.assertRaises(WorkflowError): check_event(self.b,event,policy)
        git(w,'push','origin','HEAD:refs/heads/'+plan['base'])
        with self.assertRaises(WorkflowError): check_event(self.b,event)
        self.assertEqual(check_event(self.b,event,policy)['type'],'version')
        event['pull_request']['base']['ref']='dev'
        with self.assertRaises(WorkflowError): check_event(self.b,event,policy)
    def test_pilot_release_gate_rejects_unreconciled_hotfix(self):
        c,plan,w,p=self.published_task()
        git(w,'push','origin','HEAD:refs/heads/'+plan['base'])
        event=self.event(plan,p)
        event['pull_request']['head']['ref']=plan['base']
        event['pull_request']['base']['ref']='master'
        event['pull_request']['base']['sha']=remote_sha(self.b,'refs/heads/master')
        policy={'release_targets':{'v0.6.0':'master'}}
        self.assertTrue(check_event(self.b,event,policy)['valid'])
        git(self.a,'commit','--allow-empty','-m','fix: stable hotfix')
        git(self.a,'push','origin','HEAD:refs/heads/master')
        event['pull_request']['base']['sha']=remote_sha(self.b,'refs/heads/master')
        with self.assertRaisesRegex(WorkflowError,'unreconciled commits'):
            check_event(self.b,event,policy)
        self.assertEqual(remote_sha(self.b,'refs/heads/'+plan['base']),p['head_sha'])

    def test_pilot_offline_fails_closed(self):
        c,plan,w,p=self.published_task()
        git(self.a,'remote','set-url','origin',str(self.root/'unreachable.git'))
        with self.assertRaises(WorkflowError): publish(w,101,p['claim_sha'])
        self.assertEqual(remote_sha(self.b,'refs/heads/'+plan['branch']),p['head_sha'])
    def test_pilot_concurrent_publish(self):
        c,plan,w,p=self.published_task()
        # Simulate two workers sharing an outdated marker; only one atomic update may succeed.
        w2=Path(start(self.b,plan,self.root/'second',p['claim_sha'])['workspace'])
        for work,value in ((w,'a change'),(w2,'b change')):
            git(work,'config','user.name','Test'); git(work,'config','user.email','test@example.invalid')
            (work/'file.txt').write_text(value); git(work,'commit','-am','feat: concurrent')
        barrier=threading.Barrier(2)
        def run(repo):
            barrier.wait()
            try: return publish(repo,101,p['claim_sha'])
            except WorkflowError: return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool: results=list(pool.map(run,[w,w2]))
        self.assertEqual(sum(x is not None for x in results),1)
        winner=next(x for x in results if x)
        self.assertEqual(remote_sha(self.b,'refs/heads/'+plan['branch']),winner['head_sha'])
        self.assertEqual(claim_status(self.b,101)['claim_sha'],winner['claim_sha'])
    def test_pilot_issue_adapter(self):
        self.init_registry()
        with patch('workflow.gh',return_value=json.dumps({'number':103,'state':'OPEN','url':'https://github.com/example/repo/issues/103'})):
            r=register_issue(self.a,'103','v0.6.0','cards','feat'); self.assertEqual(r['task'],'103')
        self.assertEqual(registry_read(self.b)[1]['tasks']['103']['branch'],'feat/103-cards')
    def test_pilot_registered_issue_retry_with_multiple_versions(self):
        self.init_registry()
        info=json.dumps({'number':103,'state':'OPEN','url':'https://github.com/example/repo/issues/103'})
        with patch('workflow.gh',return_value=info):
            first=register_issue(self.a,'103','v0.6.0','cards','feat')
            again=register_issue(self.b,'103',None,'cards','feat')
        self.assertTrue(again['unchanged'])
        self.assertEqual(again['registry_sha'],first['registry_sha'])
        self.assertEqual(registry_read(self.b)[1]['tasks']['103']['version'],'v0.6.0')
    def test_pilot_registered_issue_retry_rejects_conflicting_route(self):
        self.init_registry()
        info=json.dumps({'number':103,'state':'OPEN','url':'https://github.com/example/repo/issues/103'})
        with patch('workflow.gh',return_value=info):
            first=register_issue(self.a,'103','v0.6.0','cards','feat')
        with patch('workflow.gh') as mock:
            for version,slug,kind in [('v0.5.1','cards','feat'),(None,'other','feat'),(None,'cards','fix')]:
                with self.assertRaises(WorkflowError):
                    register_issue(self.b,'103',version,slug,kind)
            mock.assert_not_called()
        self.assertEqual(registry_read(self.b)[0],first['registry_sha'])
    def test_pilot_unregistered_issue_still_requires_explicit_version(self):
        self.init_registry()
        before=registry_read(self.a)[0]
        with patch('workflow.gh') as mock:
            with self.assertRaises(WorkflowError):
                register_issue(self.a,'103',None,'cards','feat')
            mock.assert_not_called()
        self.assertEqual(registry_read(self.b)[0],before)
    def test_pilot_registered_issue_retry_checks_open_state(self):
        self.init_registry()
        with patch('workflow.gh',return_value=json.dumps({'number':103,'state':'OPEN','url':'https://github.com/example/repo/issues/103'})):
            first=register_issue(self.a,'103','v0.6.0','cards','feat')
        with patch('workflow.gh',return_value=json.dumps({'number':103,'state':'CLOSED','url':'https://github.com/example/repo/issues/103'})):
            with self.assertRaises(WorkflowError):
                register_issue(self.b,'103',None,'cards','feat')
        self.assertEqual(registry_read(self.b)[0],first['registry_sha'])
    def test_pilot_issue_create_ambiguous_no_mutation(self):
        self.init_registry()
        with patch('workflow.gh') as mock:
            with self.assertRaises(WorkflowError): create_issue(self.a,'Title','Body',None,'cards','feat')
            mock.assert_not_called()
    def test_pilot_pr_adapter(self):
        c,plan,w,p=self.published_task()
        with patch('workflow.gh',side_effect=['[]','https://github.com/example/repo/pull/1']) as mock:
            r=open_pr(w,101,p['claim_sha'],'feat: cards','Tested'); self.assertEqual(r['base'],plan['base']); self.assertIn(plan['base'],mock.call_args.args)
        with patch('workflow.gh',return_value=json.dumps([{'baseRefName':'master','headRefOid':p['head_sha'],'isCrossRepository':False,'url':'https://github.com/example/repo/pull/2'}])):
            with self.assertRaises(WorkflowError): open_pr(w,101,p['claim_sha'],'feat: cards','Tested')
    def test_pilot_install_additive_idempotent(self):
        (self.a/'AGENTS.md').write_text('preserve existing')
        r=install(self.a,True); self.assertTrue(r['created']); self.assertEqual(install(self.a,True)['created'],[])
        self.assertEqual((self.a/'AGENTS.md').read_text(),'preserve existing')
        self.assertTrue((self.a/'.agents/skills/engineering-workflow/SKILL.md').exists())
        self.assertTrue((self.a/'.claude/skills/engineering-workflow/SKILL.md').exists())
        (self.a/'.engineering/bin/eng.py').write_text('custom')
        with self.assertRaises(WorkflowError): install(self.a,True)
        self.assertEqual((self.a/'.engineering/bin/eng.py').read_text(),'custom')
    def test_pilot_installed_cli(self):
        self.init_registry(); install(self.b)
        script=self.b/'.engineering/bin/eng.py'
        run=subprocess.run([sys.executable,str(script),'--repo',str(self.b),'resolve','--issue','101'],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr); self.assertEqual(json.loads(run.stdout)['pr_target'],'version/v0.6.0')
    def test_pilot_install_refuses_symlink(self):
        (self.a/'.engineering').symlink_to(self.b,target_is_directory=True)
        with self.assertRaises(WorkflowError): install(self.a)
        self.assertFalse((self.b/'bin').exists())

# Share setup/helpers without running inherited regression tests twice.
for _name in dir(Integration):
    if _name.startswith('test_'): setattr(Pilot,_name,None)
# unittest discovers imported TestCase names too; remove alias after class definition.
del Integration
