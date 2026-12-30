"""Explicit experiment-to-task promotion in disposable Git clones."""
from pathlib import Path
from test_eng import Integration as Fixture
from eng import claim, resolve, start, git, remote_sha, WorkflowError
from workflow import promote_local, publish

class LocalPromotion(Fixture):
    def experiment(self):
        self.init_registry()
        plan=resolve(self.a,self.config,local='prototype',version='v0.6.0')
        w=Path(start(self.a,plan,self.root/'experiment')['workspace'])
        (w/'file.txt').write_text('experiment result')
        git(w,'commit','-am','feat: experiment')
        head=git(w,'rev-parse','HEAD')
        marker=claim(self.a,101,'fixture')['claim_sha']
        return plan,w,head,marker

    def test_promote_preserves_experiment_and_publishes_separately(self):
        exp,w,head,marker=self.experiment()
        result=promote_local(w,101,'v0.6.0',marker,head,self.root/'formal')
        self.assertFalse(result['published'])
        self.assertEqual(git(w,'branch','--show-current'),exp['branch'])
        self.assertEqual(git(w,'rev-parse','HEAD'),head)
        self.assertIsNone(remote_sha(self.b,'refs/heads/'+result['branch']))
        formal=Path(result['workspace'])
        self.assertEqual((formal/'file.txt').read_text(),'experiment result')
        self.assertEqual(publish(formal,101,marker)['head_sha'],head)
        self.assertEqual(git(w,'rev-parse','HEAD'),head)

    def test_reject_wrong_version_stale_head_and_dirty_experiment(self):
        exp,w,head,marker=self.experiment()
        dest=self.root/'formal'
        for version,sha in [('v0.5.1',head),('v0.6.0','0'*40)]:
            with self.assertRaises(WorkflowError):
                promote_local(w,101,version,marker,sha,dest)
        (w/'scratch').write_text('untracked')
        with self.assertRaises(WorkflowError):
            promote_local(w,101,'v0.6.0',marker,head,dest)
        self.assertFalse(dest.exists())
        self.assertTrue((w/'scratch').exists())

    def test_reject_existing_remote_task(self):
        exp,w,head,marker=self.experiment()
        git(w,'push','origin','HEAD:refs/heads/feat/101-agent-center')
        with self.assertRaisesRegex(WorkflowError,'Existing formal task'):
            promote_local(w,101,'v0.6.0',marker,head,self.root/'formal')
        self.assertFalse((self.root/'formal').exists())

    def test_reject_advanced_version(self):
        exp,w,head,marker=self.experiment()
        git(self.a,'commit','--allow-empty','-m','chore: advance version')
        git(self.a,'push','origin','HEAD:refs/heads/version/v0.6.0')
        with self.assertRaisesRegex(WorkflowError,'current version HEAD'):
            promote_local(w,101,'v0.6.0',marker,head,self.root/'formal')
        self.assertFalse((self.root/'formal').exists())

for name in dir(Fixture):
    if name.startswith('test_'): setattr(LocalPromotion,name,None)
del Fixture
