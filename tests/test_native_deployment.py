"""Regression tests for the native acceptance runner; never launch Firefox."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location(
    "native_deployment", Path(__file__).with_name("native-deployment.py")
)
assert SPEC and SPEC.loader
RUNNER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNNER)


class DistributionCopyTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(os.environ["LOCALAPPDATA"]) / "hermes/cache/scratch"
        self.temp = tempfile.TemporaryDirectory(prefix="vitrina-copy-", dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "application.ini").write_text("[App]\nVersion=163\n", encoding="utf-8")
        self.target = self.root / "target"

    def test_clean_distribution_gets_private_policy_directory(self):
        RUNNER.copy_distribution_with_hardlinks(self.source, self.target)
        self.assertTrue((self.target / "distribution").is_dir())
        policy = self.target / "distribution/policies.json"
        policy.write_text("{}", encoding="utf-8")
        self.assertFalse((self.source / "distribution").exists())
        self.assertEqual((self.target / "application.ini").read_bytes(),
                         (self.source / "application.ini").read_bytes())

    def test_existing_distribution_policy_is_not_inherited(self):
        (self.source / "distribution").mkdir()
        policy = self.source / "distribution/policies.json"
        policy.write_text('{"policies":{"Foreign":true}}', encoding="utf-8")
        RUNNER.copy_distribution_with_hardlinks(self.source, self.target)
        self.assertTrue((self.target / "distribution").is_dir())
        self.assertFalse((self.target / "distribution/policies.json").exists())
        self.assertEqual(policy.read_text(encoding="utf-8"), '{"policies":{"Foreign":true}}')


class NativeFirefoxConnectionTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(os.environ["LOCALAPPDATA"]) / "hermes/cache/scratch"
        self.temp = tempfile.TemporaryDirectory(prefix="vitrina-connection-", dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile = self.root / "profile"
        self.profile.mkdir()
        self.client = SimpleNamespace(
            start_session=Mock(), timeout=SimpleNamespace(script=None),
            set_context=Mock(), quit=Mock(), delete_session=Mock(),
        )
        module = ModuleType("marionette_driver.marionette")
        setattr(module, "Marionette", Mock(return_value=self.client))
        self.addCleanup(patch.stopall)
        patch.dict(sys.modules, {"marionette_driver.marionette": module}).start()
        self.process = SimpleNamespace(poll=Mock(return_value=None), wait=Mock())
        self.popen = patch.object(RUNNER.subprocess, "Popen", return_value=self.process).start()
        # Bound the old retry loop so a harness regression does not hang tests.
        patch.object(RUNNER.time, "monotonic", side_effect=[0, 0, 2]).start()
        patch.object(RUNNER.time, "sleep").start()

    def browser(self):
        return RUNNER.NativeFirefox(
            self.root / "firefox.exe", self.profile, self.root / "firefox.log", 1
        )

    def test_connects_using_current_timeout_api(self):
        with self.browser() as browser:
            self.assertIs(browser.marionette, self.client)
            self.assertEqual(self.client.timeout.script, 120)
        self.client.start_session.assert_called_once_with(timeout=1)
        self.client.set_context.assert_called_once_with("chrome")
        self.client.quit.assert_called_once()

    def test_configuration_error_does_not_create_another_session(self):
        self.client.set_context.side_effect = RuntimeError("context setup rejected")
        with self.assertRaisesRegex(RuntimeError, "context setup rejected"):
            with self.browser():
                self.fail("Failed configuration must not enter the browser context")
        self.client.start_session.assert_called_once_with(timeout=1)
        self.client.quit.assert_called_once()

    def test_system_access_is_enabled_only_in_child_environment(self):
        original = os.environ.get("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS")
        with self.browser():
            child_environment = self.popen.call_args.kwargs.get("env", {})
            self.assertEqual(child_environment.get("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"), "1")
            self.assertEqual(os.environ.get("MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"), original)


if __name__ == "__main__":
    unittest.main()
