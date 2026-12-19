"""Tests for `gate_summary`. Standard library only: python3 -m unittest discover -s tests"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "sandbox.py"
if "sandbox" in sys.modules:
    sandbox = sys.modules["sandbox"]
else:
    spec = importlib.util.spec_from_file_location("sandbox", SCRIPT)
    assert spec and spec.loader
    sandbox = importlib.util.module_from_spec(spec)
    sys.modules["sandbox"] = sandbox
    spec.loader.exec_module(sandbox)

SESSION = "replay-S07-abc123"
FILE_A = "a" * 64
FILE_B = "b" * 64


class GateSummaryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.base, ignore_errors=True))
        self.gate = self.base / "python-dev-toolkit" / "gate" / SESSION

    def mark(self, folder: str, *names: str) -> None:
        target = self.gate / folder
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            (target / name).write_text("x", encoding="utf-8")

    def summary(self) -> dict:
        return sandbox.gate_summary(self.base, SESSION)

    def test_no_gate_folder(self) -> None:
        self.assertEqual(self.summary(), {"found": False, "edited": 0, "reviewed": False})

    def test_edited_without_review(self) -> None:
        self.mark("edited", FILE_A, FILE_B)
        self.assertEqual(self.summary(), {"found": True, "edited": 2, "reviewed": False})

    def test_every_edited_file_reviewed(self) -> None:
        self.mark("edited", FILE_A, FILE_B)
        self.mark("reviewed-files", FILE_A, FILE_B)
        self.assertEqual(self.summary(), {"found": True, "edited": 2, "reviewed": True})

    def test_one_edited_file_not_reviewed(self) -> None:
        self.mark("edited", FILE_A, FILE_B)
        self.mark("reviewed-files", FILE_A)
        self.assertFalse(self.summary()["reviewed"])

    def test_nothing_edited_is_not_reviewed(self) -> None:
        self.mark("reviewed-files", FILE_A)
        self.assertEqual(self.summary(), {"found": True, "edited": 0, "reviewed": False})

    def test_dotfiles_are_ignored(self) -> None:
        self.mark("edited", FILE_A, ".tmp-write")
        self.mark("reviewed-files", FILE_A)
        self.assertEqual(self.summary(), {"found": True, "edited": 1, "reviewed": True})

    def test_old_single_reviewed_file_no_longer_counts(self) -> None:
        # Plugin commits before d324419 (2026-12-12) wrote one `reviewed` file; that is gone.
        self.mark("edited", FILE_A)
        (self.gate / "reviewed").write_text("fingerprint", encoding="utf-8")
        self.assertFalse(self.summary()["reviewed"])


if __name__ == "__main__":
    unittest.main()
