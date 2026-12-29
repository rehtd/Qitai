"""The optional demo must survive retries and never replace an existing project."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from library import Library
from welcome import DEMO, add_demo


class WelcomeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / ".state"
        self.lib = Library(self.folder)

    def test_single_entry_upgrade_and_retry(self):
        result = add_demo(self.lib)
        item = result["item"]
        self.assertTrue(result["created"])
        self.assertFalse(item["shared"])
        self.assertEqual(item["source"], str(DEMO))
        self.assertEqual(item["scope"], "single")
        self.assertNotIn("progressEnabled", self.lib.state)
        self.assertEqual(self.lib.state["address"], "")
        self.assertEqual(self.lib.state["devices"], [])
        old = self.lib.find(item["id"])
        edited = self.lib.build(dict(name="收藏的计数", pin=True, shared=True), True, old)
        self.lib.replace(edited)
        disk = self.lib.path.read_bytes()
        # In-place update and restart should keep the project id, port, name, and access.
        rebooted = Library(self.folder)
        result = add_demo(rebooted)
        self.assertFalse(result["created"])
        self.assertEqual(result["item"]["id"], item["id"])
        self.assertEqual(result["item"]["projectPort"], item["projectPort"])
        self.assertEqual(rebooted.path.read_bytes(), disk)

    def test_profile_with_other_projects(self):
        other = self.lib.build(dict(kind="link", url="https://example.org/", name="随手计数",
                                    shared=True, pin=True), True)
        self.lib.replace(other)
        prior = copy.deepcopy(self.lib.state["items"])
        self.assertTrue(add_demo(self.lib)["created"])
        self.assertEqual(self.lib.state["items"][:-1], prior)

    def test_already_added_via_manifest(self):
        original = self.lib.build(dict(kind="static", path=str(DEMO.parent), name="旧项目",
                                       shared=True, pin=True), True)
        self.lib.replace(original)
        disk = self.lib.path.read_bytes()
        self.assertFalse(add_demo(self.lib)["created"])
        self.assertEqual(self.lib.path.read_bytes(), disk)

    def test_missing_source_and_failed_save_are_retryable(self):
        previous = copy.deepcopy(self.lib.state)
        with patch("welcome.DEMO", self.folder / "missing.html"), self.assertRaisesRegex(ValueError, "示例"):
            add_demo(self.lib)
        self.assertEqual(self.lib.state, previous)
        with patch.object(self.lib, "save", side_effect=OSError("full")), self.assertRaises(OSError):
            add_demo(self.lib)
        self.assertEqual(self.lib.state, previous)
        self.assertTrue(add_demo(self.lib)["created"])


if __name__ == "__main__":
    unittest.main()
