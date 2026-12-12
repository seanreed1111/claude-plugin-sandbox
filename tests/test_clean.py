"""Tests for `sandbox.py clean`. Standard library only: python3 -m unittest discover -s tests"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "sandbox.py"
spec = importlib.util.spec_from_file_location("sandbox", SCRIPT)
assert spec and spec.loader
sandbox = importlib.util.module_from_spec(spec)
sys.modules["sandbox"] = sandbox
spec.loader.exec_module(sandbox)

OLD = time.time() - 30 * 86400
SHA_TARGET = "a" * 40
SHA_KEPT_RUN = "b" * 40
SHA_UNUSED = "c" * 40
SHA_RECENT = "d" * 40
REPO = "seanreed1111-claude-plugins-for-python-devs"


def age(path: Path, when: float = OLD) -> None:
    os.utime(path, (when, when))


class CleanTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: sandbox.shutil.rmtree(tmp, ignore_errors=True))
        self.home = tmp / "sandbox-home"
        self.config = tmp / "claude-config"
        self.results = tmp / "results"
        self.results.mkdir()
        for patcher in (
            mock.patch.dict(
                os.environ, {"SANDBOX_HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.config)}
            ),
            mock.patch.object(sandbox, "RESULTS_DIR", self.results),
            mock.patch.object(sandbox, "resolve_sha", return_value=SHA_TARGET),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    # helpers -------------------------------------------------------------------------------

    def make_run(self, run_id: str, session: str | None, old: bool) -> Path:
        run_dir = self.home / "work" / run_id
        (run_dir / "raw").mkdir(parents=True)
        (run_dir / "work").mkdir()
        if session:
            init = {"type": "system", "subtype": "init", "session_id": session}
            (run_dir / "raw" / "stream.jsonl").write_text(json.dumps(init) + "\n")
        if old:
            age(run_dir)
        return run_dir

    def make_transcript(self, folder: str, session: str, cwd: str | None) -> Path:
        path = self.config / "projects" / folder / f"{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {"type": "user", "sessionId": session}
        if cwd is not None:
            row["cwd"] = cwd
        path.write_text(json.dumps(row) + "\n")
        return path

    def make_checkout(self, sha: str, old: bool) -> Path:
        checkout = self.home / "plugins" / REPO / sha
        (checkout / ".git").mkdir(parents=True)
        (checkout / ".git" / "HEAD").write_text("ref\n")
        os.chmod(checkout / ".git" / "HEAD", 0o444)  # like git's read-only objects
        if old:
            age(checkout)
        return checkout

    def clean(self, *extra: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sandbox.main(["clean", *extra])
        return code, out.getvalue()

    # tests ---------------------------------------------------------------------------------

    def test_old_run_goes_with_its_session_files_only(self) -> None:
        sid = "11111111-2222-3333-4444-555555555555"
        run = self.make_run("20261101T000000Z-S02-aaaaaaa-0001", sid, old=True)
        work = run / "work"
        slug = sandbox.project_slug(work)
        mine = self.make_transcript(slug, sid, str(work))
        subagents = mine.with_suffix("") / "subagents"
        subagents.mkdir(parents=True)
        (subagents / "agent-1.jsonl").write_text("{}\n")
        # Same session id somewhere else, but recorded in another folder: not ours.
        other = self.make_transcript("-home-sean-code-other", sid, "/home/sean/code/other")
        unrelated = self.make_transcript("-home-sean-code-other", "99999999-0000", "/x")

        code, out = self.clean()

        self.assertEqual(code, 0, out)
        self.assertFalse(run.exists())
        self.assertFalse(mine.exists())
        self.assertFalse(mine.with_suffix("").exists())
        self.assertFalse((self.config / "projects" / slug).exists(), "empty slug folder removed")
        self.assertTrue(other.exists())
        self.assertTrue(unrelated.exists())

    def test_recent_run_and_its_session_stay(self) -> None:
        sid = "22222222-aaaa"
        run = self.make_run("20261212T000000Z-S02-aaaaaaa-0002", sid, old=False)
        mine = self.make_transcript(sandbox.project_slug(run / "work"), sid, str(run / "work"))
        code, _out = self.clean()
        self.assertEqual(code, 0)
        self.assertTrue(run.exists())
        self.assertTrue(mine.exists())

    def test_session_with_a_foreign_cwd_is_never_deleted(self) -> None:
        sid = "33333333-bbbb"
        run = self.make_run("20261101T000000Z-S07-aaaaaaa-0003", sid, old=True)
        slug = sandbox.project_slug(run / "work")
        mixed = self.make_transcript(slug, sid, str(run / "work"))
        with mixed.open("a") as fh:
            fh.write(json.dumps({"cwd": "/home/sean/real-project"}) + "\n")
        self.clean()
        self.assertTrue(mixed.exists())

    def test_open_runs_without_a_recorded_session_are_tied_by_work_path(self) -> None:
        run = self.make_run("20261101T000000Z-S07-aaaaaaa-0004", None, old=True)
        work = run / "work"
        slug = sandbox.project_slug(work)
        inside = self.make_transcript(slug, "44444444-cccc", str(work / "src"))
        no_cwd = self.make_transcript(slug, "55555555-dddd", None)
        self.clean()
        self.assertFalse(inside.exists())
        self.assertTrue(no_cwd.exists(), "no cwd and no recorded id: can't prove it's ours")

    def test_plugin_checkouts(self) -> None:
        kept_run = self.make_run(f"20261212T000000Z-S02-{SHA_KEPT_RUN[:7]}-0005", None, old=False)
        target = self.make_checkout(SHA_TARGET, old=True)
        used = self.make_checkout(SHA_KEPT_RUN, old=True)
        unused = self.make_checkout(SHA_UNUSED, old=True)
        recent = self.make_checkout(SHA_RECENT, old=False)
        stale_tmp = self.make_checkout(".cccccccccccc-x1y2", old=True)

        code, out = self.clean()

        self.assertEqual(code, 0, out)
        self.assertTrue(kept_run.exists())
        self.assertTrue(target.exists(), "targets.toml's current commit stays")
        self.assertTrue(used.exists(), "a kept run's commit stays")
        self.assertTrue(recent.exists(), "used within --older-than stays")
        self.assertFalse(unused.exists())
        self.assertFalse(stale_tmp.exists())

    def test_kept_runs_result_file_protects_every_plugin_commit(self) -> None:
        run_id = "20261212T000000Z-X01-aaaaaaa-0006"
        self.make_run(run_id, None, old=False)
        record = {"plugins": [{"sha": SHA_TARGET}, {"sha": SHA_UNUSED}]}
        (self.results / f"{run_id}.json").write_text(json.dumps(record))
        second = self.make_checkout(SHA_UNUSED, old=True)
        self.clean()
        self.assertTrue(second.exists())

    def test_unresolvable_target_keeps_that_repos_checkouts(self) -> None:
        unused = self.make_checkout(SHA_UNUSED, old=True)
        with mock.patch.object(sandbox, "resolve_sha", side_effect=sandbox.HarnessError("offline")):
            code, out = self.clean()
        self.assertEqual(code, 0)
        self.assertTrue(unused.exists())
        self.assertIn("couldn't resolve", out)

    def test_dry_run_lists_and_deletes_nothing(self) -> None:
        sid = "66666666-eeee"
        run = self.make_run("20261101T000000Z-S02-aaaaaaa-0007", sid, old=True)
        mine = self.make_transcript(sandbox.project_slug(run / "work"), sid, str(run / "work"))
        unused = self.make_checkout(SHA_UNUSED, old=True)

        code, out = self.clean("--dry-run")

        self.assertEqual(code, 0)
        for path in (run, mine, unused):
            self.assertTrue(path.exists())
        self.assertIn("would remove run folder", out)
        self.assertIn("would remove session file", out)
        self.assertIn("would remove plugin checkout", out)

    def test_refuses_to_delete_outside_its_root(self) -> None:
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: sandbox.shutil.rmtree(outside, ignore_errors=True))
        with self.assertRaises(sandbox.HarnessError):
            sandbox.remove_path(outside, self.home)
        self.assertTrue(outside.exists())


if __name__ == "__main__":
    unittest.main()
