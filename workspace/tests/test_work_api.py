"""Unit tests for the local work-directory API and path guards."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
sys.path.insert(0, str(BASE / "cache" / "vendor"))

import webapp as W


class WorkApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "work"
        self.root.mkdir()
        obj = object.__new__(W.AppState)
        obj.work_root = self.root.resolve()
        obj.args = type("A", (), {"max_history_turns": 20})()
        obj.history = []
        obj.lock = threading.RLock()
        self.state = obj

    def tearDown(self):
        self.tmp.cleanup()

    def test_mkdir_write_read_overwrite_backup_and_download(self):
        self.assertEqual(W.AppState.work_mkdir(self.state, "docs")["path"], "docs")
        with self.assertRaises(ValueError):
            W.AppState.work_mkdir(self.state, "docs")
        # The temporary test root is outside the project, so creating files
        # there explicitly requires confirmation.
        with self.assertRaises(ValueError):
            W.AppState.work_write(self.state, "docs/note.md", "# hello", False, False)
        W.AppState.work_write(self.state, "docs/note.md", "# hello\n", False, True)
        self.assertEqual(W.AppState.work_read(self.state, "docs/note.md")["content"], "# hello\n")
        with self.assertRaises(ValueError):
            W.AppState.work_write(self.state, "docs/note.md", "changed", False, False)
        with self.assertRaises(ValueError):
            W.AppState.work_write(self.state, "docs/note.md", "changed", True, False)
        info = W.AppState.work_write(self.state, "docs/note.md", "# changed", True, True)
        self.assertEqual(W.AppState.work_read(self.state, "docs/note.md")["content"], "# changed")
        self.assertTrue(info["backup"] and Path(info["backup"]).is_file())
        self.assertEqual(W.AppState.work_download(self.state, "docs/note.md").name, "note.md")
        names = [e["name"] for e in W.AppState.work_list(self.state, "docs")["entries"]]
        self.assertIn("note.md", names)

    def test_path_traversal_and_absolute_paths_are_blocked(self):
        for bad in ("../x.md", "..\\x.md", "/etc/passwd", "C:/x.md", "C:\\x.md"):
            with self.assertRaises((ValueError, PermissionError)):
                W.AppState.work_read(self.state, bad)
        with self.assertRaises((ValueError, PermissionError)):
            W.AppState.work_write(self.state, "../escape.md", "x", False, False)
        self.assertFalse((self.root.parent / "escape.md").exists())

    def test_blocked_root_check(self):
        self.assertTrue(W._is_blocked_root(Path("C:/Windows")))
        self.assertFalse(W._is_blocked_root(self.root))


if __name__ == "__main__":
    unittest.main()
