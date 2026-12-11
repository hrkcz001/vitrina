"""Exercise the real scroll runner reporting/cleanup tail without launching Firefox."""
import ast
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).with_name('native-bookmark-scroll.py')


class ScrollReceiptTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'
        self.temp = tempfile.TemporaryDirectory(prefix='vitrina-receipt-', dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        for name in ('browser', 'profile'):
            (self.output / name).mkdir()
        tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        self.runner = next(n for n in main.body if isinstance(n, ast.Try) and n.finalbody)
        self.receipt = {'passed': False}
        self.snapshot = SimpleNamespace(verify_unchanged=Mock())

    def finish(self, behavior_succeeded=True):
        # Use the actual success publication and finally statements, rather than
        # a duplicated model of the runner's reporting decisions.
        session = self.runner.body[0]
        assert isinstance(session, ast.With)
        body = ([session.body[-1]] if behavior_succeeded else []) + self.runner.finalbody
        module = ast.fix_missing_locations(ast.Module(body=body, type_ignores=[]))
        env = {'receipt': self.receipt, 'snapshot': self.snapshot, 'desktop': None,
               'args': SimpleNamespace(output=self.output), 'json': json, 'shutil': shutil}
        exec(compile(module, str(SOURCE), 'exec'), env)

    def test_isolation_failure_is_persisted_as_failure(self):
        self.snapshot.verify_unchanged.side_effect = RuntimeError('fixture registration changed')
        with self.assertRaisesRegex(RuntimeError, 'fixture registration changed'):
            self.finish()
        saved = json.loads((self.output / 'receipt.json').read_text(encoding='utf-8'))
        self.assertFalse(saved['passed'])
        self.assertIn('fixture registration changed', saved['isolationError'])

    def test_success_requires_behavior_and_isolation(self):
        self.finish()
        saved = json.loads((self.output / 'receipt.json').read_text(encoding='utf-8'))
        self.assertTrue(saved['passed'])
        self.assertTrue(saved['globalStateUnchanged'])

    def test_behavior_failure_is_not_overwritten_by_clean_isolation(self):
        self.finish(behavior_succeeded=False)
        saved = json.loads((self.output / 'receipt.json').read_text(encoding='utf-8'))
        self.assertFalse(saved['passed'])
        self.assertTrue(saved['globalStateUnchanged'])


if __name__ == '__main__':
    unittest.main()
