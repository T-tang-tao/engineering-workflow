import subprocess
import tempfile
import unittest
from pathlib import Path

import integration_preview


class IntegrationSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.legacy = self.commit('legacy')
        self.task = self.commit('task')
        self.baseline = self.commit('integrated')
        self.candidate = self.commit('acceptance')
        self.spec = {'base': self.legacy, 'integration_base': self.baseline,
                     'tasks': [{'number': 11, 'sha': self.task}]}

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args],
                                       text=True).strip()

    def commit(self, title):
        self.git('commit', '--allow-empty', '-qm', title)
        return self.git('rev-parse', 'HEAD')

    def select(self, actual, candidate, spec=None):
        self.assertTrue(hasattr(integration_preview, 'select_integration_base'),
                        'preview must recognize the pinned integrated version')
        return integration_preview.select_integration_base(
            self.repo, self.spec if spec is None else spec, actual, candidate)

    def test_pinned_integrated_base(self):
        self.assertEqual(self.select(self.baseline, self.candidate), self.baseline)

    def test_current_merged_version_can_be_rechecked(self):
        self.assertEqual(self.select(self.candidate, self.candidate), self.candidate)

    def test_moved_version_rejected_until_reviewed(self):
        later = self.commit('unreviewed')
        with self.assertRaisesRegex(RuntimeError, 'Version base changed'):
            self.select(later, self.candidate)

    def test_unintegrated_task_rejected(self):
        spec = dict(self.spec, tasks=[{'number': 99, 'sha': self.candidate}])
        with self.assertRaisesRegex(RuntimeError, 'not integrated'):
            self.select(self.baseline, self.candidate, spec)


if __name__ == '__main__':
    unittest.main()
