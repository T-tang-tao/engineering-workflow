import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from eng import git, WorkflowError
from build_bundle import build_bundle, REQUIRED

class BundleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name); self.repo=self.root/'repo'; self.repo.mkdir()
        git(self.repo,'init','--initial-branch=main')
        git(self.repo,'config','user.name','Fixture')
        git(self.repo,'config','user.email','fixture@example.invalid')
        for name in REQUIRED:
            path=self.repo/name; path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text('fixture: '+name+'\n')
        (self.repo/'private.txt').write_text('not distributed')
        git(self.repo,'add','.')
        git(self.repo,'commit','-m','fixture')
        self.sha=git(self.repo,'rev-parse','HEAD')

    def test_reproducible_pinned_bundle_ignores_dirty_and_unlisted_files(self):
        a=self.root/'a.zip'; b=self.root/'b.zip'
        result=build_bundle(self.repo,'v1.0.0',self.sha,a)
        (self.repo/'eng.py').write_text('dirty')
        build_bundle(self.repo,'v1.0.0',self.sha,b)
        self.assertEqual(a.read_bytes(),b.read_bytes())
        self.assertEqual(result['sha256'],hashlib.sha256(a.read_bytes()).hexdigest())
        with zipfile.ZipFile(a) as z:
            manifest=json.loads(z.read('BUNDLE-MANIFEST.json'))
            self.assertEqual(manifest['source_sha'],self.sha)
            self.assertEqual(set(z.namelist()),set(REQUIRED)|{'BUNDLE-MANIFEST.json'})
            self.assertFalse(manifest['license_file_present'])
            self.assertEqual(manifest['authorization'],'none')
            for name,sha in manifest['files'].items():
                self.assertEqual(hashlib.sha256(z.read(name)).hexdigest(),sha)
        with self.assertRaises(FileExistsError):
            build_bundle(self.repo,'v1.0.0',self.sha,a)

    def test_missing_file_and_symlink_fail_without_creating_bundle(self):
        path=self.repo/'eng.py'; path.unlink()
        git(self.repo,'add','-u'); git(self.repo,'commit','-m','missing')
        out=self.root/'bad.zip'
        with self.assertRaisesRegex(WorkflowError,'Missing distribution'):
            build_bundle(self.repo,'v1.0.0',git(self.repo,'rev-parse','HEAD'),out)
        path.symlink_to('private.txt')
        git(self.repo,'add','eng.py'); git(self.repo,'commit','-m','symlink')
        with self.assertRaisesRegex(WorkflowError,'regular files'):
            build_bundle(self.repo,'v1.0.0',git(self.repo,'rev-parse','HEAD'),out)
        self.assertFalse(out.exists())
