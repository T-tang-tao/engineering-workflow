import tempfile
import unittest
from pathlib import Path
from eng import git
from upstream_verify import verify

class UpstreamVerification(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.repo=Path(t.name)
        git(self.repo,'init')
        git(self.repo,'config','user.name','Test')
        git(self.repo,'config','user.email','test@example.invalid')
        (self.repo/'LICENSE').write_text('fixture license')
        git(self.repo,'add','LICENSE')
        git(self.repo,'commit','-m','test: fixture')
        self.entry={'repository':'example/source','revision':git(self.repo,'rev-parse','HEAD'),
                    'license':'MIT','license_path':'LICENSE','license_blob':git(self.repo,'rev-parse','HEAD:LICENSE'),
                    'execution':'disabled'}
    def test_pinned_blob(self):
        result=verify(self.entry,self.repo)
        self.assertEqual(len(result['license_sha256']),64)
        self.assertEqual(result['execution'],'disabled')
    def test_reject_changed_pin(self):
        with self.assertRaises(ValueError):
            verify({**self.entry,'license_blob':'0'*40},self.repo)
    def test_reject_unpinned_revision(self):
        with self.assertRaises(ValueError):
            verify({**self.entry,'revision':'HEAD'},self.repo)
    def test_reject_execution(self):
        with self.assertRaises(ValueError):
            verify({**self.entry,'execution':'enabled'},self.repo)

    def test_reject_symlink_even_with_matching_blob_pin(self):
        (self.repo/'LICENSE').unlink()
        (self.repo/'LICENSE').symlink_to('elsewhere')
        git(self.repo,'add','LICENSE')
        git(self.repo,'commit','-m','test: symlink license')
        entry={**self.entry,'revision':git(self.repo,'rev-parse','HEAD'),
               'license_blob':git(self.repo,'rev-parse','HEAD:LICENSE')}
        with self.assertRaisesRegex(ValueError,'regular file'):
            verify(entry,self.repo)
