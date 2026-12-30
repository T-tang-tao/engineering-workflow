import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eng import git, WorkflowError, remote_sha
from protocol import registry_init, registry_read
from release_plan import hotfix_plan, release_plan


class ReleasePlanning(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        root=Path(tmp.name); self.repo=root/'repo'; self.repo.mkdir()
        remote=root/'remote.git'; remote.mkdir()
        git(remote,'init','--bare')
        git(self.repo,'init','--initial-branch=master')
        git(self.repo,'config','user.name','Test'); git(self.repo,'config','user.email','test@example.invalid')
        git(self.repo,'commit','--allow-empty','-m','initial')
        git(self.repo,'remote','add','origin',str(remote))
        git(self.repo,'push','origin','HEAD:refs/heads/master','HEAD:refs/heads/version/v1.0.0','HEAD:refs/heads/version/v2.0.0')
        registry_init(self.repo,{'protected':['master'],'versions':{'v1.0.0':'version/v1.0.0','v2.0.0':'version/v2.0.0'},'tasks':{}})
        git(self.repo,'commit','--allow-empty','-m','hotfix')
        self.hotfix=git(self.repo,'rev-parse','HEAD')
        git(self.repo,'push','origin','HEAD:refs/heads/master','HEAD:refs/heads/version/v2.0.0')
        self.policy={'release_targets':{'v2.0.0':'master'}}

    def test_hotfix_reports_per_version_without_mutation(self):
        before=registry_read(self.repo)[0]
        result=hotfix_plan(self.repo,'master',self.hotfix)
        self.assertEqual([t['status'] for t in result['targets']],['review_backport','integrated_by_ancestry'])
        self.assertEqual(registry_read(self.repo)[0],before)
        self.assertNotEqual(remote_sha(self.repo,'refs/heads/version/v1.0.0'),self.hotfix)

    def test_hotfix_rejects_non_stable_or_unpublished_commit(self):
        git(self.repo,'commit','--allow-empty','-m','local only')
        with self.assertRaises(WorkflowError): hotfix_plan(self.repo,'master',git(self.repo,'rev-parse','HEAD'))
        with self.assertRaises(WorkflowError): hotfix_plan(self.repo,'version/v2.0.0',self.hotfix)

    def test_release_requires_exact_sha_policy_and_tasks(self):
        with self.assertRaises(WorkflowError): release_plan(self.repo,'v2.0.0','master','0'*40,self.policy)
        with self.assertRaises(WorkflowError): release_plan(self.repo,'v2.0.0','master',self.hotfix,{})
        with self.assertRaises(WorkflowError): release_plan(self.repo,'v2.0.0','master',self.hotfix,self.policy)

    def test_release_plan_is_evidence_not_authorization(self):
        status={'version_sha':self.hotfix,'all_integrated':True,'tasks':[{'issue':'101','integrated':True}]}
        with patch('release_plan.verify_version',return_value=status):
            result=release_plan(self.repo,'v2.0.0','master',self.hotfix,self.policy)
        self.assertEqual(result['authorization'],'none')
        self.assertTrue(result['already_in_target'])
        self.assertEqual(result['base_sha'],self.hotfix)

    def test_release_plan_with_real_registered_published_task(self):
        from eng import claim, resolve, start
        from protocol import register
        from workflow import publish
        register(self.repo,101,'v2.0.0','feat/101-release')
        marker=claim(self.repo,101,'fixture')['claim_sha']
        _,config=registry_read(self.repo)
        plan=resolve(self.repo,config,issue='101')
        work=Path(start(self.repo,plan,self.repo.parent/'task',marker)['workspace'])
        git(work,'commit','--allow-empty','-m','feat: task')
        published=publish(work,101,marker)
        with self.assertRaisesRegex(WorkflowError,'not all integrated'):
            release_plan(self.repo,'v2.0.0','master',self.hotfix,self.policy)
        merge= self.repo.parent/'merge'
        git(self.repo,'worktree','add','--detach',str(merge),self.hotfix)
        git(merge,'merge','--no-ff','--no-edit',published['head_sha'])
        head=git(merge,'rev-parse','HEAD')
        git(merge,'push','origin','HEAD:refs/heads/version/v2.0.0')
        result=release_plan(self.repo,'v2.0.0','master',head,self.policy)
        self.assertEqual(result['tasks'][0]['head'],published['head_sha'])
        self.assertEqual(result['authorization'],'none')
        self.assertFalse(result['already_in_target'])
        self.assertEqual(remote_sha(self.repo,'refs/heads/master'),self.hotfix)

    def test_release_rejects_unreconciled_stable_hotfix(self):
        head=remote_sha(self.repo,'refs/heads/version/v1.0.0')
        with patch('release_plan.verify_version',return_value={'version_sha':head,'all_integrated':True,'tasks':[]}):
            with self.assertRaises(WorkflowError):
                release_plan(self.repo,'v1.0.0','master',head,{'release_targets':{'v1.0.0':'master'}})
