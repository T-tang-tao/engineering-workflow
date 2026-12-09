import concurrent.futures, json, subprocess, tempfile, threading, unittest
from pathlib import Path
from protocol import registry_init, registry_read, register, handoff, validate_pr, REGISTRY
from eng import claim, release, resolve, start, git, WorkflowError, remote_sha, claim_ref

class Integration(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.origin=self.root/'remote.git'; self.a=self.root/'a'; self.b=self.root/'b'
        subprocess.run(['git','init','--bare','--initial-branch=master',str(self.origin)],check=True,capture_output=True)
        subprocess.run(['git','clone',str(self.origin),str(self.a)],check=True,capture_output=True)
        git(self.a,'config','user.name','Test'); git(self.a,'config','user.email','test@example.invalid')
        (self.a/'file.txt').write_text('initial'); git(self.a,'add','file.txt'); git(self.a,'commit','-m','init'); git(self.a,'push','origin','master')
        git(self.a,'push','origin','HEAD:refs/heads/version/v0.6.0')
        (self.a/'file.txt').write_text('patch'); git(self.a,'commit','-am','patch'); git(self.a,'push','origin','HEAD:refs/heads/version/v0.5.1')
        subprocess.run(['git','clone',str(self.origin),str(self.b)],check=True,capture_output=True)
        self.config=json.loads((Path(__file__).parent.parent/'examples/project.json').read_text())
    def test_version_routing(self):
        p=resolve(self.a,self.config,issue='101'); self.assertEqual(p['pr_target'],'version/v0.6.0')
        self.assertEqual(resolve(self.b,self.config,branch='fix/102-layout')['base'],'version/v0.5.1')
    def test_ambiguous_local(self):
        with self.assertRaises(WorkflowError): resolve(self.a,self.config,local='experiment')
        p=resolve(self.a,self.config,local='experiment',version='v0.5.1'); self.assertIsNone(p['pr_target'])
    def test_conflicting_version(self):
        with self.assertRaises(WorkflowError): resolve(self.a,self.config,issue='101',version='v0.5.1')
    def test_protected_branch(self):
        self.config['tasks']['101']['branch']='master'
        with self.assertRaises(WorkflowError): resolve(self.a,self.config,issue='101')
    def test_parallel_claim(self):
        barrier=threading.Barrier(2)
        def run(repo):
            barrier.wait()
            try: return claim(repo,101,repo.name)
            except WorkflowError: return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool: results=list(pool.map(run,[self.a,self.b]))
        self.assertEqual(sum(r is not None for r in results),1)
        winner=next(r for r in results if r); self.assertEqual(remote_sha(self.a,claim_ref(101)),winner['claim_sha'])
    def test_stale_release(self):
        first=claim(self.a,101,'a'); release(self.a,101,first['claim_sha']); second=claim(self.b,101,'b')
        with self.assertRaises(WorkflowError): release(self.a,101,first['claim_sha'])
        self.assertEqual(remote_sha(self.a,claim_ref(101)),second['claim_sha'])
    def test_isolated_worktrees(self):
        (self.a/'file.txt').write_text('dirty')
        for i in (101,102):
            c=claim(self.a,i,'a'); p=resolve(self.a,self.config,issue=str(i)); w=start(self.a,p,self.root/f'w{i}',c['claim_sha'])
            self.assertEqual(git(w['workspace'],'branch','--show-current'),p['branch'])
            self.assertEqual(w['start_sha'],remote_sha(self.a,'refs/heads/'+p['base']))
        self.assertEqual((self.a/'file.txt').read_text(),'dirty')
    def test_missing_claim(self):
        with self.assertRaises(WorkflowError): start(self.a,resolve(self.a,self.config,issue='101'),self.root/'w')
    def test_existing_remote_resume(self):
        git(self.a,'push','origin','HEAD:refs/heads/feat/101-agent-center')
        c=claim(self.b,101,'b'); p=resolve(self.b,self.config,issue='101'); w=start(self.b,p,self.root/'resume',c['claim_sha'])
        self.assertTrue(w['existing_remote_branch']); self.assertEqual(w['start_sha'],remote_sha(self.b,'refs/heads/'+p['branch']))
    def test_existing_path(self):
        c=claim(self.a,101,'a'); p=resolve(self.a,self.config,issue='101')
        with self.assertRaises(WorkflowError): start(self.a,p,self.b,c['claim_sha'])
        self.assertTrue((self.b/'file.txt').exists())

    def init_registry(self):
        registry_init(self.a,self.config)
    def test_remote_registration(self):
        self.init_registry()
        register(self.a,'103','v0.6.0','feat/103-search')
        sha, config=registry_read(self.b)
        self.assertEqual(resolve(self.b,config,issue='103')['pr_target'],'version/v0.6.0')
        self.assertTrue(register(self.b,'103','v0.6.0','feat/103-search')['unchanged'])
        with self.assertRaises(WorkflowError): register(self.b,'103','v0.5.1','fix/103-search')
    def test_registry_no_overwrite(self):
        self.init_registry()
        with self.assertRaises(WorkflowError): registry_init(self.b,self.config)
    def test_concurrent_conflicting_registration(self):
        self.init_registry(); barrier=threading.Barrier(2)
        def run(pair):
            repo, branch=pair; barrier.wait()
            try: return register(repo,'103','v0.6.0',branch)
            except WorkflowError: return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results=list(pool.map(run,[(self.a,'feat/103-a'),(self.b,'feat/103-b')]))
        self.assertEqual(sum(x is not None for x in results),1)
        self.assertIn(registry_read(self.a)[1]['tasks']['103']['branch'],('feat/103-a','feat/103-b'))
    def test_duplicate_branch_registration(self):
        self.init_registry()
        with self.assertRaises(WorkflowError): register(self.a,'103','v0.6.0','feat/101-agent-center')
    def test_unregistered_existing_branch(self):
        self.init_registry(); git(self.a,'push','origin','HEAD:refs/heads/feat/103-existing')
        with self.assertRaises(WorkflowError): register(self.a,'103','v0.6.0','feat/103-existing')
    def prepare_handoff(self):
        self.init_registry(); c=claim(self.a,101,'machine-a/session-a'); p=resolve(self.a,self.config,issue='101')
        w=Path(start(self.a,p,self.root/'w101',c['claim_sha'])['workspace'])
        git(w,'push','origin','HEAD:refs/heads/'+p['branch']); return c,p,w
    def test_cross_machine_handoff(self):
        c,p,w=self.prepare_handoff()
        h=handoff(w,101,c['claim_sha'],'machine-b/session-b','Tests passed; implement remaining UI')
        self.assertEqual(h['handoff']['checkpoint'],git(w,'rev-parse','HEAD'))
        with self.assertRaises(WorkflowError): release(self.a,101,c['claim_sha'])
        with self.assertRaises(WorkflowError): start(self.b,p,self.root/'wrong',c['claim_sha'])
        restored=start(self.b,p,self.root/'restored',h['claim_sha'])
        self.assertEqual(restored['start_sha'],h['handoff']['checkpoint'])
    def test_dirty_handoff(self):
        c,p,w=self.prepare_handoff(); (w/'untracked').write_text('not synced')
        with self.assertRaises(WorkflowError): handoff(w,101,c['claim_sha'],'b','notes')
        self.assertEqual(remote_sha(self.a,claim_ref(101)),c['claim_sha'])
    def test_unpushed_handoff(self):
        c,p,w=self.prepare_handoff(); (w/'file.txt').write_text('new')
        git(w,'commit','-am','feat: update')
        with self.assertRaises(WorkflowError): handoff(w,101,c['claim_sha'],'b','notes')
    def test_handoff_checkpoint_mismatch(self):
        c,p,w=self.prepare_handoff(); h=handoff(w,101,c['claim_sha'],'b','notes')
        (w/'file.txt').write_text('late edit'); git(w,'commit','-am','late'); git(w,'push','origin','HEAD:refs/heads/'+p['branch'])
        with self.assertRaises(WorkflowError): start(self.b,p,self.root/'restored',h['claim_sha'])
    def test_pr_target_validation(self):
        c,p,w=self.prepare_handoff()
        valid=validate_pr(self.b,101,p['branch'],p['base'],c['claim_sha'])
        self.assertTrue(valid['valid']); self.assertEqual(valid['enforcement'],'advisory-only')
        for base in ('master','dev','version/v0.5.1'):
            with self.assertRaises(WorkflowError): validate_pr(self.b,101,p['branch'],base,c['claim_sha'])
        with self.assertRaises(WorkflowError): validate_pr(self.b,101,'fix/102-layout',p['base'],c['claim_sha'])
    def test_pr_stale_claim(self):
        c,p,w=self.prepare_handoff(); handoff(w,101,c['claim_sha'],'b','notes')
        with self.assertRaises(WorkflowError): validate_pr(self.a,101,p['branch'],p['base'],c['claim_sha'])
    def test_cli_remote_resolution(self):
        self.init_registry(); script=Path(__file__).parent.parent/'eng.py'
        run=subprocess.run(['python',str(script),'--repo',str(self.b),'resolve','--issue','101'],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr); self.assertEqual(json.loads(run.stdout)['pr_target'],'version/v0.6.0')
        run=subprocess.run(['python',str(script),'--repo',str(self.b),'claim','--issue','999','--owner','b'],capture_output=True,text=True)
        self.assertEqual(run.returncode,1); self.assertIsNone(remote_sha(self.b,claim_ref(999)))

if __name__=='__main__': unittest.main()
