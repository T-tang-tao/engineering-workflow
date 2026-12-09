import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import install
from eng import WorkflowError


class InstallLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'repo'; self.root.mkdir()
        subprocess.run(['git','init','-q',str(self.root)],check=True)
        self.name='.engineering/bin/eng.py'
        self.dest=self.root/self.name
        self.source=Path(self.tmp.name)/'replacement'; self.source.write_text('updated\n')

    def changed_sources(self):
        return {**install.sources(),self.name:self.source}

    def test_upgrade_requires_explicit_opt_in_and_dry_run(self):
        install.install(self.root); before=self.dest.read_bytes()
        with patch('install.sources',return_value=self.changed_sources()):
            with self.assertRaises(WorkflowError): install.install(self.root)
            self.assertEqual(install.install(self.root,upgrade=True,dry_run=True)['updated'],[self.name])
            self.assertEqual(self.dest.read_bytes(),before)
            self.assertEqual(install.install(self.root,upgrade=True)['updated'],[self.name])
            self.assertEqual(install.install(self.root,upgrade=True)['updated'],[])
        self.assertEqual(self.dest.read_text(),'updated\n')

    def test_modified_file_blocks_upgrade_before_other_changes(self):
        install.install(self.root); self.dest.write_text('user edits')
        with patch('install.sources',return_value=self.changed_sources()):
            with self.assertRaises(WorkflowError): install.install(self.root,upgrade=True,ci=True)
        self.assertEqual(self.dest.read_text(),'user edits')
        self.assertFalse((self.root/'.github').exists())

    def test_identical_preexisting_file_is_not_adopted(self):
        self.dest.parent.mkdir(parents=True)
        self.dest.write_bytes(install.sources()[self.name].read_bytes())
        self.assertIn(self.name,install.install(self.root)['unmanaged'])
        with patch('install.sources',return_value=self.changed_sources()):
            with self.assertRaises(WorkflowError): install.install(self.root,upgrade=True)
        self.assertNotIn(self.name,json.loads((self.root/install.MANIFEST).read_text())['files'])

    def test_dry_run_does_not_create_files(self):
        self.assertTrue(install.install(self.root,dry_run=True)['created'])
        self.assertFalse((self.root/'.engineering').exists())

    def test_malformed_manifest_blocks_writes(self):
        path=self.root/install.MANIFEST; path.parent.mkdir(); path.write_text('{"schema":1,"files":{"../escape":"x"}}')
        with self.assertRaises(WorkflowError): install.install(self.root,upgrade=True)
        self.assertFalse(self.dest.exists())

    def test_missing_managed_file_is_not_silently_recreated(self):
        install.install(self.root); self.dest.unlink()
        with self.assertRaises(WorkflowError): install.install(self.root,upgrade=True)
        self.assertFalse(self.dest.exists())
