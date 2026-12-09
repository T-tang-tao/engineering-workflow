"""Regression tests for cooperative claim checkpoint preservation."""
from pathlib import Path
from unittest.mock import patch
from test_eng import Integration as BaseFixture
from eng import claim, release, resolve, start, git, WorkflowError, remote_sha, claim_ref
from protocol import handoff, cas_push
from workflow import publish, claim_status

class ClaimSafety(BaseFixture):
    def published(self):
        self.init_registry()
        c=claim(self.a,101,'machine-a')
        plan=resolve(self.a,self.config,issue='101')
        w=Path(start(self.a,plan,self.root/'work',c['claim_sha'])['workspace'])
        (w/'file.txt').write_text('published')
        git(w,'commit','-am','feat: publish')
        p=publish(w,101,c['claim_sha'])
        return plan,w,p

    def test_release_preserves_published_checkpoint(self):
        plan,w,p=self.published()
        with self.assertRaisesRegex(WorkflowError,'Preserve published/handoff'):
            release(self.a,101,p['claim_sha'])
        self.assertEqual(claim_status(self.b,101)['record']['published']['head'],p['head_sha'])

    def test_release_preserves_handoff_only_checkpoint(self):
        self.init_registry()
        c=claim(self.a,101,'machine-a')
        plan=resolve(self.a,self.config,issue='101')
        w=Path(start(self.a,plan,self.root/'work',c['claim_sha'])['workspace'])
        git(w,'push','origin','HEAD:refs/heads/'+plan['branch'])
        h=handoff(w,101,c['claim_sha'],'machine-b','resume')
        with self.assertRaisesRegex(WorkflowError,'Preserve published/handoff'):
            release(self.b,101,h['claim_sha'])
        self.assertEqual(claim_status(self.b,101)['claim_sha'],h['claim_sha'])

    def test_repeated_publish_detects_handoff_race(self):
        plan,w,p=self.published()
        task_ref='refs/heads/'+plan['branch']
        changed=False
        def raced(repo,ref):
            nonlocal changed
            if ref==task_ref and not changed:
                changed=True
                handoff(w,101,p['claim_sha'],'machine-b','resume')
            return remote_sha(repo,ref)
        with patch('workflow.remote_sha',side_effect=raced):
            with self.assertRaisesRegex(WorkflowError,'Claim or task branch changed'):
                publish(w,101,p['claim_sha'])
        self.assertTrue(changed)
        self.assertEqual(claim_status(self.b,101)['record']['owner'],'machine-b')

    def test_handoff_detects_out_of_band_checkpoint_change(self):
        plan,w,p=self.published()
        task_ref='refs/heads/'+plan['branch']
        def raced(repo,ref,old,new):
            cas_push(repo,ref,old,new)
            (w/'file.txt').write_text('out of band')
            git(w,'commit','-am','fix: direct push')
            git(w,'push','origin','HEAD:'+task_ref)
        with patch('protocol.cas_push',side_effect=raced):
            with self.assertRaisesRegex(WorkflowError,'Handoff record updated'):
                handoff(w,101,p['claim_sha'],'machine-b','resume')
        self.assertEqual(claim_status(self.b,101)['record']['owner'],'machine-b')
        self.assertNotEqual(remote_sha(self.b,task_ref),p['head_sha'])

for name in dir(BaseFixture):
    if name.startswith('test_'): setattr(ClaimSafety,name,None)
del BaseFixture
