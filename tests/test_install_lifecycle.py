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

    def test_upgrade_requires_ci_opt_in_if_managed_gate_changed(self):
        install.install(self.root,ci=True)
        gate=install.CI_FILES[0]
        replacement=Path(self.tmp.name)/'new-workflow'; replacement.write_text('new workflow\\n')
        sources={**self.changed_sources(),gate:replacement}
        before=self.dest.read_bytes(); gate_before=(self.root/gate).read_bytes()
        manifest=self.root/install.MANIFEST; manifest_before=manifest.read_bytes()
        with patch('install.sources',return_value=sources):
            for dry in (True,False):
                with self.assertRaisesRegex(WorkflowError,'Managed CI update required'):
                    install.install(self.root,upgrade=True,dry_run=dry)
            self.assertEqual(self.dest.read_bytes(),before)
            self.assertEqual((self.root/gate).read_bytes(),gate_before)
            self.assertEqual(manifest.read_bytes(),manifest_before)
            preview=install.install(self.root,ci=True,upgrade=True,dry_run=True)
            self.assertEqual(set(preview['updated']),{self.name,gate})
            result=install.install(self.root,ci=True,upgrade=True)
            self.assertEqual(set(result['updated']),{self.name,gate})
        self.assertEqual((self.root/gate).read_bytes(),replacement.read_bytes())

    def test_upgrade_blocks_modified_managed_ci_even_when_omitted(self):
        install.install(self.root,ci=True)
        gate=self.root/install.CI_FILES[0]; gate.write_text('custom workflow')
        before=self.dest.read_bytes()
        with patch('install.sources',return_value=self.changed_sources()):
            with self.assertRaisesRegex(WorkflowError,'Managed CI file missing or modified'):
                install.install(self.root,upgrade=True)
        self.assertEqual(self.dest.read_bytes(),before)
        self.assertEqual(gate.read_text(),'custom workflow')

    def test_upgrade_without_ci_still_works_if_managed_ci_unchanged(self):
        install.install(self.root,ci=True)
        with patch('install.sources',return_value=self.changed_sources()):
            self.assertEqual(install.install(self.root,upgrade=True)['updated'],[self.name])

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

    def test_complete_extension_bundle_is_installed_and_manifest_owned(self):
        src=Path(self.tmp.name)/'distribution'; src.mkdir()
        for name,source in install.sources().items():
            relative=source.relative_to(install.SRC)
            dest=src/relative; dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(source.read_bytes())
        for group in install.EXTENSION_GROUPS:
            for name in group:
                (src/name).write_text('fixture')
        with patch('install.SRC',src):
            result=install.install(self.root)
            self.assertTrue(install.EXTENSION_TARGETS.issubset(result['created']))
            manifest=json.loads((self.root/install.MANIFEST).read_text())
            self.assertTrue(install.EXTENSION_TARGETS.issubset(manifest['files']))
            (src/'release_plan.py').unlink()
            with self.assertRaisesRegex(WorkflowError,'extension missing'):
                install.install(self.root,upgrade=True)
            self.assertTrue((self.root/'.engineering/bin/release_plan.py').exists())
            self.assertTrue(install.EXTENSION_TARGETS.issubset(install.uninstall(self.root)['removed']))

    def test_partial_extension_bundle_rejected(self):
        src=Path(self.tmp.name)/'partial'; src.mkdir()
        (src/'upstream_verify.py').write_text('fixture')
        with self.assertRaisesRegex(WorkflowError,'Incomplete'):
            install.sources(src)

    def test_dry_run_does_not_create_files(self):
        self.assertTrue(install.install(self.root,dry_run=True)['created'])
        self.assertFalse((self.root/'.engineering').exists())

    def test_malformed_manifest_blocks_writes(self):
        path=self.root/install.MANIFEST; path.parent.mkdir(); path.write_text('{"schema":1,"files":{"../escape":"x"}}')
        with self.assertRaises(WorkflowError): install.install(self.root,upgrade=True)
        self.assertFalse(self.dest.exists())

    def test_ambiguous_manifest_blocks_upgrade_and_uninstall(self):
        install.install(self.root)
        path=self.root/install.MANIFEST
        before=self.dest.read_bytes()
        checksum=install.digest(before)
        entries=json.dumps({self.name:checksum})
        duplicate_entry=json.dumps(self.name)+':'+json.dumps(checksum)
        cases=[
            '{"schema":2,"schema":1,"files":'+entries+'}',
            '{"schema":1,"files":{},"files":'+entries+'}',
            '{"schema":1,"files":{'+duplicate_entry+','+duplicate_entry+'}}',
            '{"schema":1,"files":'+entries+',"unknown":true}',
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                path.write_text(raw)
                for action in (lambda:install.install(self.root,upgrade=True),
                               lambda:install.uninstall(self.root)):
                    with self.assertRaisesRegex(WorkflowError,'Invalid installation manifest'):
                        action()
                    self.assertEqual(self.dest.read_bytes(),before)
                    self.assertEqual(path.read_text(),raw)

    def test_missing_managed_file_is_not_silently_recreated(self):
        install.install(self.root); self.dest.unlink()
        with self.assertRaises(WorkflowError): install.install(self.root,upgrade=True)
        self.assertFalse(self.dest.exists())

    def test_uninstall_dry_run_and_idempotent(self):
        install.install(self.root,ci=True)
        manifest=self.root/install.MANIFEST
        owned=json.loads(manifest.read_text())['files']
        preview=install.uninstall(self.root,dry_run=True)
        self.assertEqual(set(preview['removed']),set(owned))
        self.assertTrue(manifest.exists())
        self.assertTrue(all((self.root/name).exists() for name in owned))
        result=install.uninstall(self.root)
        self.assertEqual(set(result['removed']),set(owned))
        self.assertFalse(manifest.exists())
        self.assertTrue(all(not (self.root/name).exists() for name in owned))
        self.assertTrue(self.dest.parent.is_dir())
        self.assertEqual(install.uninstall(self.root)['removed'],[])
        self.assertTrue(install.install(self.root)['created'])

    def test_uninstall_preserves_unmanaged_files_and_git(self):
        self.dest.parent.mkdir(parents=True)
        self.dest.write_bytes(install.sources()[self.name].read_bytes())
        install.install(self.root)
        extra=self.root/'.engineering/user-notes.txt'; extra.write_text('keep')
        agents=self.root/'AGENTS.md'; agents.write_text('user instructions')
        install.uninstall(self.root)
        self.assertTrue(self.dest.exists())
        self.assertEqual(extra.read_text(),'keep')
        self.assertEqual(agents.read_text(),'user instructions')
        self.assertTrue((self.root/'.git').is_dir())

    def test_uninstall_modified_file_blocks_all_removals(self):
        install.install(self.root,ci=True); self.dest.write_text('user change')
        manifest=self.root/install.MANIFEST; before=manifest.read_bytes()
        with self.assertRaises(WorkflowError): install.uninstall(self.root)
        self.assertEqual(self.dest.read_text(),'user change')
        self.assertEqual(manifest.read_bytes(),before)
        self.assertTrue(all((self.root/name).exists() for name in json.loads(before)['files']))

    def test_uninstall_missing_managed_file_blocks_all_removals(self):
        install.install(self.root); self.dest.unlink()
        manifest=self.root/install.MANIFEST; before=manifest.read_bytes()
        with self.assertRaises(WorkflowError): install.uninstall(self.root)
        self.assertEqual(manifest.read_bytes(),before)
        self.assertTrue(all((self.root/name).exists() for name in json.loads(before)['files'] if name!=self.name))

    def test_uninstall_rejects_malformed_manifest_and_symlink(self):
        install.install(self.root)
        manifest=self.root/install.MANIFEST; before=manifest.read_bytes()
        manifest.write_text(json.dumps({'schema':1,'files':{'../escape':'0'*64}}))
        with self.assertRaises(WorkflowError): install.uninstall(self.root)
        self.assertTrue(self.dest.exists())
        manifest.write_bytes(before)
        outside=Path(self.tmp.name)/'outside'; outside.write_bytes(self.dest.read_bytes())
        self.dest.unlink(); self.dest.symlink_to(outside)
        with self.assertRaises(WorkflowError): install.uninstall(self.root)
        self.assertTrue(self.dest.is_symlink())
        self.assertTrue(outside.exists())
        self.assertEqual(manifest.read_bytes(),before)

    def legacy_checkout(self):
        legacy=Path(self.tmp.name)/'legacy'; legacy.mkdir()
        for name,source in install.sources(legacy).items():
            source.parent.mkdir(parents=True,exist_ok=True)
            source.write_bytes(install.sources()[name].read_bytes())
        return legacy

    def test_adopt_legacy_explicit_then_upgrade(self):
        legacy=self.legacy_checkout()
        self.dest.parent.mkdir(parents=True)
        self.dest.write_bytes(install.sources(legacy)[self.name].read_bytes())
        manifest=self.root/install.MANIFEST
        self.assertEqual(install.adopt_legacy(self.root,legacy,[self.name],dry_run=True)['adopted'],[self.name])
        self.assertFalse(manifest.exists())
        self.assertEqual(install.adopt_legacy(self.root,legacy,[self.name])['adopted'],[self.name])
        self.assertEqual(install.adopt_legacy(self.root,legacy,[self.name])['unchanged'],[self.name])
        with patch('install.sources',return_value=self.changed_sources()):
            self.assertEqual(install.install(self.root,upgrade=True)['updated'],[self.name])

    def test_adoption_rejects_modified_missing_unknown_files(self):
        legacy=self.legacy_checkout()
        self.dest.parent.mkdir(parents=True); self.dest.write_bytes(install.sources()[self.name].read_bytes())
        manifest=self.root/install.MANIFEST
        for names in ([self.name,'.engineering/bin/gate.py'],[self.name,'../escape'],[self.name,self.name]):
            with self.assertRaises(WorkflowError): install.adopt_legacy(self.root,legacy,names)
            self.assertFalse(manifest.exists())
        self.dest.write_text('user modifications')
        with self.assertRaises(WorkflowError): install.adopt_legacy(self.root,legacy,[self.name])
        self.assertFalse(manifest.exists())

    def test_adoption_never_claims_other_identical_files(self):
        legacy=self.legacy_checkout()
        other='.engineering/bin/gate.py'
        for name in (self.name,other):
            target=self.root/name; target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(install.sources()[name].read_bytes())
        install.adopt_legacy(self.root,legacy,[self.name])
        install.uninstall(self.root)
        self.assertFalse(self.dest.exists())
        self.assertTrue((self.root/other).exists())
