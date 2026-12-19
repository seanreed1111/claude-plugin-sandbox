#!/usr/bin/env python3
"""claude-plugin-sandbox runner: live and replay tests for Claude Code plugins.

Commands (run `python3 scripts/sandbox.py <command> --help` for options):

    doctor   check this machine can do live runs (python, git, uv, claude, sign-in)
    list     list scenarios
    lint     validate targets.toml and every scenario (CI runs this)
    fetch    resolve plugin refs to commits and cache the checkouts
    replay   feed recorded hook inputs to the plugin's hook scripts; no model, works anywhere
    run      live run: a real `claude -p` session with the plugin loaded by --plugin-dir
    open     build a work copy and print the interactive `claude` command for it
    report   summarise results/runs/
    clean    delete old run folders, their Claude Code session files, unused plugin checkouts

Exit codes: 0 every required check passed; 1 a required check failed (a plugin finding);
2 the harness broke (setup, sign-in, fetch). Never report a plugin bug on exit 2.

Standard library only; Python 3.12+. Design: docs/intent.md.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PROJECT_DIR = REPO_ROOT / "project"
SCENARIOS_DIR = REPO_ROOT / "scenarios"
RESULTS_DIR = REPO_ROOT / "results" / "runs"
TARGETS_FILE = REPO_ROOT / "targets.toml"

EXIT_PASS, EXIT_FAIL, EXIT_HARNESS = 0, 1, 2
LEVELS = {"required", "advisory"}
SCENARIO_KEYS = {
    "id",
    "title",
    "plugins",
    "max_turns",
    "env",
    "setup_commands",
    "history",
    "baseline_days_ago",
    "allow_tools",
    "install",
    "prompt",
    "write",
    "check",
}
REPLAY_KEYS = {"plugin", "script", "server", "env", "step", "expect_gate", "scenario_checks"}
STEP_KEYS = {
    "mcp",
    "expect_tool_error",
    "edit",
    "stop",
    "stop_hook_active",
    "write",
    "command",
    "args",
    "payload",
    "expect_exit",
    "expect_stderr",
    "expect_no_stderr",
    "expect_stdout",
    "expect_stdout_empty",
    "expect_stdout_json",
}
# The closed list of live check kinds and the fields each one takes (besides kind and level).
CHECK_FIELDS: dict[str, set[str]] = {
    "plugin_loaded": {"plugin", "source"},
    "plugin_not_loaded": {"plugin"},
    "mcp_server": {"server", "status"},
    "probe_count": {"event", "file", "stop_hook_active", "min", "max"},
    "text": {"contains", "regex", "scope"},
    "no_text": {"contains", "regex", "scope"},
    "agent_called": {"subagent_type"},
    "tool_called": {"regex", "min"},
    "gate_state": {"edited_min", "edited_max", "reviewed"},
    "git_status": {"changed", "unchanged"},
    "file_matches": {"file", "regex", "not_regex"},
    "exit_ok": set(),
}
# Kinds that `scenario_checks = true` in a replay file runs against the replayed MCP tool results and
# the work copy. The others need a live session (what loaded, what Claude called, its own words).
REPLAYABLE_KINDS = {"text", "no_text", "file_matches", "git_status"}
DEFAULT_PROMPT = (
    "{writes}\n\nMake no other change before those writes. After that, handle any hook "
    "feedback the way you normally would, then finish."
)
BASE_ALLOWED_TOOLS = [
    "Read",
    "Glob",
    "Grep",
    "Edit",
    "Write",
    "Agent",
    "Task",
    "Bash(uv run *)",
    "Bash(git status *)",
    "Bash(git diff *)",
    "Bash(git log *)",
]
EXCERPT_LIMIT = 400
GIT_ENV = {
    "GIT_AUTHOR_NAME": "sandbox",
    "GIT_AUTHOR_EMAIL": "sandbox@example.invalid",
    "GIT_COMMITTER_NAME": "sandbox",
    "GIT_COMMITTER_EMAIL": "sandbox@example.invalid",
}


class HarnessError(Exception):
    """The harness, not the plugin, failed: setup, fetch, sign-in, a bad scenario."""


# --------------------------------------------------------------------------- small helpers


def _in_uv_managed_python(path: str) -> bool:
    return "\\uv\\python\\" in path.lower().replace("/", "\\")


def windows_guard(*, needs_python3: bool) -> None:
    """Keep a run from starting something Windows will block, before it starts.

    On Sean's Windows computer, Smart App Control blocks the CPython that uv downloads itself
    (its libcrypto DLL is unsigned) and shows a "cannot verify python.exe" popup, and `python3`
    is the Microsoft Store stub, so the plugin's hooks and the probe hook never run. This points
    uv at the Python running this script (so `uv sync` never fetches its own) and refuses to
    start a live session while `python3` is the stub. Does nothing on other systems.
    """
    if os.name != "nt":
        return
    fix = (
        "Run it through scripts/sandbox.ps1, or see .claude/skills/run-live-tests-on-seans-windows."
    )
    if _in_uv_managed_python(sys.executable):
        raise HarnessError(
            f"this script is running on a Python that uv downloaded ({sys.executable}), which Windows blocks. {fix}"
        )
    chosen = os.environ.get("UV_PYTHON", "")
    if chosen and _in_uv_managed_python(chosen):
        raise HarnessError(
            f"UV_PYTHON points at a Python that uv downloaded ({chosen}), which Windows blocks. {fix}"
        )
    os.environ.setdefault("UV_PYTHON", sys.executable)
    os.environ.setdefault("UV_PYTHON_PREFERENCE", "only-system")
    os.environ.setdefault("UV_PYTHON_DOWNLOADS", "never")
    if needs_python3:
        found = shutil.which("python3")
        if not found or "windowsapps" in found.lower():
            raise HarnessError(
                f"`python3` is {found or 'missing'}, the Microsoft Store stub, so the plugin's hooks would not run. {fix}"
            )


def sandbox_home() -> Path:
    return Path(os.environ.get("SANDBOX_HOME") or Path.home() / ".cache" / "claude-plugin-sandbox")


def now_utc() -> datetime:
    return datetime.now(UTC)


def run_cmd(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
    timeout: float = 600,
    stdin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        done = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise HarnessError(f"{cmd[0]} not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise HarnessError(f"timed out after {timeout}s: {' '.join(cmd)}") from exc
    if check and done.returncode:
        raise HarnessError(
            f"command failed ({done.returncode}): {' '.join(cmd)}\n{done.stdout}{done.stderr}"
        )
    return done


def redact(text: str, extra: list[Path] | None = None) -> str:
    for path in extra or []:
        text = text.replace(str(path), f"<{path.name}>")
    return text.replace(str(Path.home()), "~")


def excerpt(text: str, needle_at: int = 0) -> str:
    start = max(0, needle_at - EXCERPT_LIMIT // 4)
    return text[start : start + EXCERPT_LIMIT]


def strings_in(value: Any) -> list[str]:
    """Every string inside a JSON value, so text checks don't depend on JSON escaping."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings_in(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings_in(v)]
    return []


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def version_tuple(text: str) -> tuple[int, ...]:
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(x) for x in match.groups()) if match else (0, 0, 0)


# --------------------------------------------------------------------------- targets and plugins


@dataclass
class Plugin:
    name: str
    repo: str
    ref: str
    sha: str
    root: Path  # plugin root (has .claude-plugin/plugin.json)
    repo_dir: Path  # repo checkout the plugin lives in
    dirty: bool = False
    prewarm: list[str] = field(default_factory=list)

    def record(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "repo": self.repo,
            "ref": self.ref,
            "sha": self.sha,
            "dirty": self.dirty,
        }


def load_targets() -> dict[str, Any]:
    try:
        return tomllib.loads(TARGETS_FILE.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise HarnessError(f"can't read targets.toml: {exc}") from exc


def resolve_sha(repo: str, ref: str) -> str:
    if re.fullmatch(r"[0-9a-f]{40}", ref):
        return ref
    url = f"https://github.com/{repo}"
    out = run_cmd(["git", "ls-remote", url, ref, f"refs/heads/{ref}", f"refs/tags/{ref}"]).stdout
    shas = {}
    for line in out.splitlines():
        sha, _, name = line.partition("\t")
        shas[name] = sha
    for name in (f"refs/heads/{ref}", f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}", ref):
        if name in shas:
            return shas[name]
    raise HarnessError(f"{repo}: no branch or tag named {ref!r}")


def fetch_checkout(repo: str, sha: str) -> Path:
    """Read-only checkout of repo at sha, cached under SANDBOX_HOME/plugins/."""
    final = sandbox_home() / "plugins" / repo.replace("/", "-") / sha
    if (final / ".git").is_dir():
        os.utime(final)  # `clean` reads this as "last used"
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=final.parent, prefix=f".{sha[:12]}-"))
    try:
        run_cmd(["git", "init", "-q", str(tmp)])
        run_cmd(
            [
                "git",
                "-C",
                str(tmp),
                "fetch",
                "-q",
                "--depth",
                "1",
                f"https://github.com/{repo}",
                sha,
            ]
        )
        run_cmd(["git", "-C", str(tmp), "checkout", "-q", "--detach", "FETCH_HEAD"])
        try:
            tmp.rename(final)  # atomic: two runs fetching one commit can't half-write it
        except OSError:
            if not (final / ".git").is_dir():
                raise
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return final


def local_checkout(path: str) -> tuple[Path, str, bool]:
    repo_dir = Path(path).expanduser().resolve()
    sha = run_cmd(["git", "-C", str(repo_dir), "rev-parse", "HEAD"]).stdout.strip()
    dirty = bool(run_cmd(["git", "-C", str(repo_dir), "status", "--porcelain"]).stdout.strip())
    return repo_dir, sha, dirty


def resolve_plugins(names: list[str], args: argparse.Namespace) -> list[Plugin]:
    targets = load_targets().get("plugins", {})
    plugins = []
    local = local_checkout(args.plugin_repo_dir) if getattr(args, "plugin_repo_dir", None) else None
    for name in names:
        spec = targets.get(name)
        if not spec:
            raise HarnessError(f"plugin {name!r} isn't in targets.toml")
        repo, path = spec["repo"], spec.get("path", ".")
        ref = getattr(args, "plugin_ref", None) or spec.get("ref", "main")
        if local:
            repo_dir, sha, dirty = local
            ref = "local"
        else:
            sha = getattr(args, "plugin_sha", None) or (
                None if getattr(args, "plugin_ref", None) else spec.get("sha")
            )
            sha = sha or resolve_sha(repo, ref)
            repo_dir, dirty = fetch_checkout(repo, sha), False
        root = (repo_dir / path).resolve()
        manifest = root / ".claude-plugin" / "plugin.json"
        try:
            declared = json.loads(manifest.read_text(encoding="utf-8")).get("name")
        except (OSError, ValueError) as exc:
            raise HarnessError(f"{name}: no readable {manifest}") from exc
        if declared != name:
            raise HarnessError(f"targets.toml calls it {name!r} but {manifest} says {declared!r}")
        plugins.append(
            Plugin(name, repo, ref, sha, root, repo_dir, dirty, list(spec.get("prewarm", [])))
        )
    return plugins


def prewarm(plugin: Plugin) -> None:
    if not plugin.prewarm:
        return
    marker = plugin.root / ".sandbox-prewarmed"
    if marker.exists() and not plugin.dirty and plugin.ref != "local":
        return
    run_cmd(plugin.prewarm, cwd=plugin.root, timeout=900)
    if plugin.ref != "local":
        marker.write_text(now_utc().isoformat(), encoding="utf-8")


# --------------------------------------------------------------------------- scenarios


@dataclass
class Scenario:
    id: str
    folder: Path
    data: dict[str, Any]
    replays: list[tuple[Path, dict[str, Any]]]

    @property
    def group(self) -> str:
        return self.folder.parent.name

    @property
    def plugins(self) -> list[str]:
        return list(self.data.get("plugins", []))

    @property
    def writes(self) -> list[dict[str, str]]:
        return list(self.data.get("write", []))

    @property
    def checks(self) -> list[dict[str, Any]]:
        return list(self.data.get("check", []))


def load_scenarios() -> list[Scenario]:
    found = []
    for path in sorted(SCENARIOS_DIR.glob("*/*/scenario.toml")):
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise HarnessError(f"{path.relative_to(REPO_ROOT)}: {exc}") from exc
        replays = []
        for rpath in sorted((path.parent / "replay").glob("*.toml")):
            try:
                replays.append((rpath, tomllib.loads(rpath.read_text(encoding="utf-8"))))
            except tomllib.TOMLDecodeError as exc:
                raise HarnessError(f"{rpath.relative_to(REPO_ROOT)}: {exc}") from exc
        found.append(Scenario(str(data.get("id", "")), path.parent, data, replays))
    return found


def select(scenarios: list[Scenario], wanted: list[str]) -> list[Scenario]:
    if not wanted or wanted == ["all"]:
        return scenarios
    chosen: list[Scenario] = []
    for want in wanted:
        hits = [
            s
            for s in scenarios
            if s.id.lower() == want.lower() or s.group == want or s.folder.name == want
        ]
        if not hits:
            raise HarnessError(f"no scenario or group named {want!r} (see `list`)")
        chosen += [s for s in hits if s not in chosen]
    return chosen


RESERVED_FOLDERS = {"files", "dirty", "replay"}


def lint_history(where: Path, j: int, item: Any, folder: Path) -> list[str]:
    """Problems with one `history` item: one of file, files or overlay; existing paths; sane counts and ages."""
    if not isinstance(item, dict):
        return [f"{where}: history item {j} must be a table"]
    problems = [
        f"{where}: history item {j} has unknown key {k!r}"
        for k in set(item) - {"file", "files", "overlay", "commits", "days_ago"}
    ]
    kinds = [k for k in ("file", "files", "overlay") if k in item]
    if len(kinds) != 1:
        return [*problems, f"{where}: history item {j} needs exactly one of file, files or overlay"]
    days = item.get("days_ago", 0)
    if not isinstance(days, int) or isinstance(days, bool) or not 0 <= days <= 3650:
        problems.append(f"{where}: history item {j}: days_ago must be 0..3650")
    if kinds[0] == "overlay":
        name = item["overlay"]
        if not isinstance(name, str) or name in RESERVED_FOLDERS or not (folder / name).is_dir():
            problems.append(
                f"{where}: history item {j}: overlay {name!r} must be a folder next to scenario.toml (not files, dirty or replay)"
            )
        if "commits" in item:
            problems.append(f"{where}: history item {j}: an overlay is one commit; drop commits")
        return problems
    names = item["files"] if "files" in item else [item["file"]]
    if not isinstance(names, list) or not names:
        return [*problems, f"{where}: history item {j}: files must be a non-empty list"]
    for name in names:
        if not isinstance(name, str) or not any(
            (root / name).is_file() for root in (folder / "files", PROJECT_DIR)
        ):
            problems.append(
                f"{where}: history item {j}: {name!r} isn't in the scenario's files/ or the baseline project"
            )
    commits = item.get("commits", 1)
    if not isinstance(commits, int) or isinstance(commits, bool) or not 1 <= commits <= 200:
        problems.append(f"{where}: history item {j}: commits must be 1..200")
    return problems


def lint_dates(where: Path, d: dict[str, Any]) -> list[str]:
    """baseline_days_ago and the history ages must run oldest to newest."""
    base = d.get("baseline_days_ago", 0)
    if not isinstance(base, int) or isinstance(base, bool) or not 0 <= base <= 3650:
        return [f"{where}: baseline_days_ago must be 0..3650"]
    ages = [item.get("days_ago", 0) for item in d.get("history", []) if isinstance(item, dict)]
    ages = [a for a in ages if isinstance(a, int) and not isinstance(a, bool)]
    previous, problems = base, []
    for age in ages:
        if age > previous:
            problems.append(
                f"{where}: history must go from older to newer (days_ago {age} comes after {previous})"
            )
        previous = min(previous, age)
    return problems


def lint_scenarios(scenarios: list[Scenario], targets: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    seen: dict[str, Path] = {}
    known_plugins = set(targets.get("plugins", {}))
    for sc in scenarios:
        where = sc.folder.relative_to(REPO_ROOT)
        d = sc.data
        if not re.fullmatch(r"[A-Z]\d{2}", sc.id):
            problems.append(f"{where}: id must look like S02")
        elif sc.id in seen:
            problems.append(f"{where}: id {sc.id} also used by {seen[sc.id]}")
        else:
            seen[sc.id] = where
        if not sc.folder.name.startswith(f"{sc.id}-"):
            problems.append(f"{where}: folder name must start with '{sc.id}-'")
        for key in set(d) - SCENARIO_KEYS:
            problems.append(f"{where}: unknown key {key!r}")
        if not d.get("title"):
            problems.append(f"{where}: needs a title")
        if not sc.plugins:
            problems.append(f"{where}: needs plugins = [...]")
        for name in sc.plugins:
            if name not in known_plugins:
                problems.append(f"{where}: plugin {name!r} isn't in targets.toml")
        if not isinstance(d.get("max_turns", 8), int) or not 1 <= d.get("max_turns", 8) <= 30:
            problems.append(f"{where}: max_turns must be 1..30")
        if d.get("install", "plugin-dir") not in {"plugin-dir", "marketplace"}:
            problems.append(f"{where}: install must be plugin-dir or marketplace")
        if not all(isinstance(v, str) for v in d.get("env", {}).values()):
            problems.append(f"{where}: env values must be strings")
        for w in sc.writes:
            if set(w) != {"file", "content"}:
                problems.append(f"{where}: each [[write]] needs exactly file and content")
        if "prompt" not in d and not sc.writes:
            problems.append(f"{where}: needs a prompt or at least one [[write]]")
        if not sc.checks:
            problems.append(f"{where}: needs at least one [[check]]")
        for i, chk in enumerate(sc.checks, 1):
            kind = chk.get("kind")
            if kind not in CHECK_FIELDS:
                problems.append(f"{where}: check {i} has unknown kind {kind!r}")
                continue
            if chk.get("level") not in LEVELS:
                problems.append(f"{where}: check {i} level must be required or advisory")
            for key in set(chk) - CHECK_FIELDS[kind] - {"kind", "level"}:
                problems.append(f"{where}: check {i} ({kind}) doesn't take {key!r}")
        for j, item in enumerate(d.get("history", []), 1):
            problems += lint_history(where, j, item, sc.folder)
        problems += lint_dates(where, d)
        write_files = {w.get("file") for w in sc.writes}
        for rpath, rd in sc.replays:
            rwhere = rpath.relative_to(REPO_ROOT)
            for key in set(rd) - REPLAY_KEYS:
                problems.append(f"{rwhere}: unknown key {key!r}")
            if not rd.get("step"):
                problems.append(f"{rwhere}: needs at least one [[step]]")
            if not isinstance(rd.get("scenario_checks", False), bool):
                problems.append(f"{rwhere}: scenario_checks must be true or false")
            if rd.get("scenario_checks") and not any(is_replayable(c) for c in sc.checks):
                problems.append(f"{rwhere}: scenario_checks is on but no check can be replayed")
            for j, step in enumerate(rd.get("step", []), 1):
                for key in set(step) - STEP_KEYS:
                    problems.append(f"{rwhere}: step {j} unknown key {key!r}")
                problems += lint_mcp_step(f"{rwhere}: step {j}", step)
                names = step.get("write", [])
                names = [names] if isinstance(names, str) else names
                if "edit" in step:
                    names = [*names, step["edit"]]
                for name in names:
                    if name != "*" and name not in write_files:
                        problems.append(f"{rwhere}: step {j} writes {name!r}, not a [[write]]")
    return problems


MCP_STEP_KEYS = {
    "mcp",
    "expect_tool_error",
    "expect_stdout",
    "expect_stdout_empty",
    "expect_stdout_json",
}


def lint_mcp_step(where: str, step: dict[str, Any]) -> list[str]:
    """An `mcp` step calls one tool; it takes only the expectations that read the tool's result."""
    if "mcp" not in step:
        if "expect_tool_error" in step:
            return [f"{where}: expect_tool_error needs an mcp call"]
        return []
    problems = []
    for key in set(step) & STEP_KEYS - MCP_STEP_KEYS:
        problems.append(f"{where}: an mcp step doesn't take {key!r}")
    call = step["mcp"]
    if not isinstance(call, dict) or not isinstance(call.get("tool"), str) or not call["tool"]:
        return [*problems, f'{where}: mcp needs a tool name, as mcp = {{ tool = "..." }}']
    for key in set(call) - {"tool", "arguments"}:
        problems.append(f"{where}: mcp doesn't take {key!r}")
    if not isinstance(call.get("arguments", {}), dict):
        problems.append(f"{where}: mcp arguments must be a table")
    if not isinstance(step.get("expect_tool_error", False), bool):
        problems.append(f"{where}: expect_tool_error must be true or false")
    return problems


def lint_targets(targets: dict[str, Any], strict: bool) -> list[str]:
    problems = []
    plugins = targets.get("plugins", {})
    if not plugins:
        problems.append("targets.toml: no [plugins.*] tables")
    model = targets.get("runner", {}).get("model")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        problems.append("targets.toml: [runner] model must be a non-empty string")
    for name, spec in plugins.items():
        for key in ("repo",):
            if key not in spec:
                problems.append(f"targets.toml: [plugins.{name}] needs {key}")
        if strict and (spec.get("ref", "main") != "main" or "sha" in spec):
            problems.append(
                f'targets.toml: [plugins.{name}] on main must have ref = "main" and no sha '
                "(pins belong on a test branch)"
            )
    return problems


def render_prompt(sc: Scenario) -> str:
    blocks = []
    for w in sc.writes:
        lang = "python" if w["file"].endswith(".py") else ""
        content = w["content"] if w["content"].endswith("\n") else w["content"] + "\n"
        blocks.append(
            f"Use the Write tool to create `{w['file']}` with exactly this content:\n\n"
            f"```{lang}\n{content}```"
        )
    template = sc.data.get("prompt", DEFAULT_PROMPT)
    return template.replace("{writes}", "\n\n".join(blocks)).strip() + "\n"


# --------------------------------------------------------------------------- work copies


def copy_overlay(src: Path, dest: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dest, dirs_exist_ok=True)


def git(work: Path, *args: str, days_ago: int = 0) -> str:
    """Run git in the work copy as the sandbox author; `days_ago` backdates a commit (author and committer)."""
    env = {**os.environ, **GIT_ENV}
    if days_ago:
        when = (now_utc() - timedelta(days=days_ago)).isoformat()
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when
    return run_cmd(["git", "-C", str(work), *args], env=env).stdout


def history_files(item: dict[str, Any]) -> list[str]:
    """The files one `history` item touches in each of its commits: `file`, or all of `files`."""
    if "files" in item:
        return [str(name) for name in item["files"]]
    return [str(item["file"])]


def build_work_copy(sc: Scenario, work: Path) -> None:
    """Baseline project + scenario files, its own git repo, tools synced. Never inside the repo."""
    if work.resolve().is_relative_to(REPO_ROOT):
        raise HarnessError("work copies must live outside the sandbox repo")
    shutil.copytree(
        PROJECT_DIR,
        work,
        ignore=shutil.ignore_patterns(".venv", "__pycache__", ".pytest_cache", ".ruff_cache"),
    )
    copy_overlay(sc.folder / "files", work)
    git(work, "init", "-q", "-b", "main")
    git(work, "config", "user.name", GIT_ENV["GIT_AUTHOR_NAME"])
    git(work, "config", "user.email", GIT_ENV["GIT_AUTHOR_EMAIL"])
    git(work, "config", "commit.gpgsign", "false")
    (work / ".git" / "info").mkdir(parents=True, exist_ok=True)
    (work / ".git" / "info" / "exclude").write_text(".sandbox-run/\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "baseline", days_ago=int(sc.data.get("baseline_days_ago", 0)))
    for item in sc.data.get("history", []):
        age = int(item.get("days_ago", 0))
        if "overlay" in item:
            copy_overlay(sc.folder / str(item["overlay"]), work)
            git(work, "add", "-A")
            git(work, "commit", "-q", "-m", f"apply {item['overlay']}", days_ago=age)
            continue
        names = history_files(item)
        for i in range(int(item.get("commits", 1))):
            for name in names:
                with (work / name).open("a", encoding="utf-8") as handle:
                    handle.write(f"# change {i + 1}\n")
            git(work, "add", *names)
            git(work, "commit", "-q", "-m", f"change {i + 1} to {', '.join(names)}", days_ago=age)
    copy_overlay(sc.folder / "dirty", work)
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    run_cmd(["uv", "sync", "--frozen", "--quiet"], cwd=work, env=env, timeout=900)
    # Absolute: as argv[0] a relative path is looked up from the runner's folder, not the work copy's.
    venv_python = str(
        work / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    )
    for command in sc.data.get("setup_commands", []):
        argv = [str(part).replace("{venv_python}", venv_python) for part in command]
        run_cmd(argv, cwd=work, env=env, timeout=900)


def new_run_id(sc: Scenario, plugins: list[Plugin]) -> str:
    stamp = now_utc().strftime("%Y%m%dT%H%M%SZ")
    short = plugins[0].sha[:7] if plugins else "noplugin"
    return f"{stamp}-{sc.id}-{short}-{secrets.token_hex(2)}"


# --------------------------------------------------------------------------- replay layer


def substitute(value: Any, work: Path, session: str) -> Any:
    if isinstance(value, str):
        value = re.sub(r"\{abs:([^}]+)\}", lambda m: str(work / m.group(1)), value)
        return value.replace("{session}", session).replace("{cwd}", str(work))
    if isinstance(value, dict):
        return {k: substitute(v, work, session) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, work, session) for v in value]
    return value


def js_json(value: Any) -> str:
    """JSON as JavaScript's JSON.stringify writes it: compact, and whole floats without `.0`.

    Claude Code puts an MCP tool's structuredContent into the stream this way, so a replayed result
    reads exactly like the live one (`"score":7`, not `"score": 7.0`) and one check fits both.
    """

    def norm(v: Any) -> Any:
        if isinstance(v, float) and v.is_integer():
            return int(v)
        if isinstance(v, dict):
            return {k: norm(x) for k, x in v.items()}
        if isinstance(v, list):
            return [norm(x) for x in v]
        return v

    return json.dumps(norm(value), separators=(",", ":"), ensure_ascii=False)


def mcp_server_command(plugin: Plugin, name: str | None) -> tuple[list[str], dict[str, str]]:
    """argv and extra env for a server in the plugin's .mcp.json (the only one when unnamed)."""
    path = plugin.root / ".mcp.json"
    try:
        servers = json.loads(path.read_text(encoding="utf-8")).get("mcpServers", {})
    except (OSError, ValueError) as exc:
        raise HarnessError(f"{plugin.name}: can't read .mcp.json: {exc}") from exc
    if name is None and len(servers) == 1:
        name = next(iter(servers))
    spec = servers.get(name or "")
    if not isinstance(spec, dict) or "command" not in spec:
        raise HarnessError(f"{plugin.name}: no MCP server {name!r} in .mcp.json ({list(servers)})")

    def fill(text: Any) -> str:
        return str(text).replace("${CLAUDE_PLUGIN_ROOT}", str(plugin.root))

    argv = [fill(spec["command"]), *(fill(a) for a in spec.get("args", []))]
    found = shutil.which(argv[0])
    if not found:
        raise HarnessError(f"{argv[0]} not found on PATH (needed by MCP server {name})")
    return [found, *argv[1:]], {k: fill(v) for k, v in spec.get("env", {}).items()}


class McpClient:
    """A plugin's stdio MCP server, started the way Claude Code starts it, for replay steps."""

    def __init__(self, argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        try:
            self.proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            raise HarnessError(f"can't start MCP server {argv[0]}: {exc}") from exc
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.stderr: list[str] = []
        self.next_id = 0
        self.readers = [
            threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines), daemon=True),
            threading.Thread(target=self._drain, daemon=True),
        ]
        for reader in self.readers:
            reader.start()
        # A cold `uv run` syncs the server's environment before it answers, so allow for that.
        self.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "claude-plugin-sandbox-replay", "version": "1"},
            },
            timeout=600,
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    @staticmethod
    def _pump(stream: Any, lines: Any) -> None:
        for line in stream:
            lines.put(line)
        lines.put(None)

    def _drain(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self.stderr.append(line)

    def send(self, message: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise HarnessError(
                f"MCP server closed its input: {''.join(self.stderr)[-500:]}"
            ) from exc

    def request(self, method: str, params: dict[str, Any], timeout: float = 300) -> dict[str, Any]:
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty as exc:
                raise HarnessError(f"MCP {method} got no answer in {timeout}s") from exc
            if line is None:
                tail = "".join(self.stderr)[-500:]
                raise HarnessError(f"MCP server exited during {method}: {tail}")
            try:
                data = json.loads(line)
            except ValueError:
                continue  # not a protocol line
            if isinstance(data, dict) and data.get("id") == self.next_id:
                return data

    def call_tool(self, tool: str, arguments: dict[str, Any]) -> tuple[str, bool]:
        """(result as it reads in Claude Code's stream, whether it was an error)."""
        answer = self.request("tools/call", {"name": tool, "arguments": arguments})
        if "error" in answer:
            return js_json(answer["error"]), True
        result = answer.get("result") or {}
        texts = [
            str(c.get("text", ""))
            for c in result.get("content") or []
            if isinstance(c, dict) and c.get("type") == "text"
        ]
        structured = result.get("structuredContent")
        body = js_json(structured) if structured is not None else "\n".join(texts)
        return body, bool(result.get("isError"))

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=30)
        for reader in self.readers:
            reader.join(timeout=10)
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream:
                stream.close()


def replay_scenario_checks(
    sc: Scenario, results: list[str], work: Path
) -> list[tuple[int, dict[str, Any], str]]:
    """The scenario's required checks that replay can judge, run against the tool results (one
    per line, as they read in the live stream) and the work copy. Returns the failures."""
    events = [
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": body}]}}
        for body in results
    ]
    evidence = LiveEvidence(
        init={},
        events=events,
        transcript=[],
        probe=[],
        gate={},
        work=work,
        exit_code=0,
        plugins=[],
        plugins_root=work,
    )
    fails = []
    for i, chk in enumerate(sc.checks, 1):
        if not is_replayable(chk):
            continue
        ok, detail = evaluate(chk, evidence)
        if not ok:
            fails.append((i, chk, detail))
    return fails


def is_replayable(chk: dict[str, Any]) -> bool:
    """Required, a kind replay can judge, and not about Claude's own words (scope main)."""
    return (
        chk.get("level") == "required"
        and chk.get("kind") in REPLAYABLE_KINDS
        and chk.get("scope", "any") != "main"
    )


def gate_dirs(base: Path, session: str) -> list[Path]:
    safe = "".join(c for c in session if c.isalnum() or c in "-_") or "unknown"
    return [p for p in base.rglob(safe) if p.is_dir() and p.parent.name == "gate"]


def marker_names(folder: Path) -> set[str]:
    """Names of the marker files in `folder`, leaving out dotfiles; empty when it doesn't exist."""
    if not folder.is_dir():
        return set()
    return {m.name for m in folder.iterdir() if not m.name.startswith(".")}


def gate_summary(base: Path, session: str) -> dict[str, Any]:
    """python-dev-toolkit's gate state for a session.

    The gate keeps one marker per edited file in `edited/` and, once a review covers that file, a
    snapshot under the same name in `reviewed-files/`. Reviewed means at least one file was edited
    and every edited file has a snapshot.
    """
    dirs = gate_dirs(base, session) if base.exists() else []
    edited_by_dir = [(marker_names(d / "edited"), marker_names(d / "reviewed-files")) for d in dirs]
    edited = sum(len(names) for names, _ in edited_by_dir)
    reviewed = edited > 0 and all(names <= snaps for names, snaps in edited_by_dir)
    return {"found": bool(dirs), "edited": edited, "reviewed": reviewed}


def replay_scenario(sc: Scenario, args: argparse.Namespace) -> tuple[str, list[str]]:
    """Returns (status, messages) with status pass | fail | harness_error | skip."""
    if not sc.replays:
        return "skip", ["no replay files"]
    messages: list[str] = []
    status = "pass"
    writes = {w["file"]: w["content"] for w in sc.writes}
    for rpath, rd in sc.replays:
        label = f"{sc.id}/{rpath.stem}"
        plugin_name = rd.get("plugin") or sc.plugins[0]
        try:
            (plugin,) = resolve_plugins([plugin_name], args)
        except HarnessError as exc:
            return "harness_error", [f"{label}: {exc}"]
        script = plugin.root / rd.get("script", "hooks/gate.py")
        run_dir = Path(tempfile.mkdtemp(prefix=f"replay-{sc.id}-"))
        work, data = run_dir / "work", run_dir / "plugin-data"
        session = f"replay-{sc.id}-{secrets.token_hex(3)}"
        client: McpClient | None = None
        results: list[str] = []  # MCP tool results, as they read in the live stream
        try:
            try:
                build_work_copy(sc, work)
            except HarnessError as exc:
                return "harness_error", [f"{label}: {exc}"]
            env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
            env.update(sc.data.get("env", {}))
            env.update(rd.get("env", {}))
            env.update(
                {
                    "CLAUDE_PROJECT_DIR": str(work),
                    "CLAUDE_PLUGIN_DATA": str(data),
                    "CLAUDE_PLUGIN_ROOT": str(plugin.root),
                }
            )
            for j, step in enumerate(rd.get("step", []), 1):
                names = step.get("write", [])
                names = [names] if isinstance(names, str) else list(names)
                if "edit" in step:
                    names.append(step["edit"])
                for name in writes if "*" in names else names:
                    target = work / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    content = writes[name]
                    target.write_text(
                        content if content.endswith("\n") else content + "\n", encoding="utf-8"
                    )
                if "command" in step:
                    run_cmd(list(step["command"]), cwd=work, env={**env, **GIT_ENV})
                    continue
                if "mcp" in step:
                    call = step["mcp"]
                    arguments = substitute(dict(call.get("arguments", {})), work, session)
                    try:
                        if client is None:
                            prewarm(plugin)
                            argv, extra = mcp_server_command(plugin, rd.get("server"))
                            client = McpClient(argv, work, {**env, **extra})
                        body, is_error = client.call_tool(str(call["tool"]), arguments)
                    except HarnessError as exc:
                        return "harness_error", [f"{label} step {j}: {exc}"]
                    results.append(body)
                    fails = check_step(step, subprocess.CompletedProcess([], 0, body, ""))
                    if is_error != bool(step.get("expect_tool_error", False)):
                        word = "an error" if is_error else "no error"
                        fails.insert(0, f"{call['tool']} returned {word}: {excerpt(body)!r}")
                    if fails:
                        status = "fail"
                        messages += [f"{label} step {j}: {msg}" for msg in fails]
                    continue
                if "edit" in step:
                    hook_args = ["edit"]
                    payload = {
                        "hook_event_name": "PostToolUse",
                        "tool_name": "Write",
                        "tool_input": {"file_path": "{abs:" + step["edit"] + "}"},
                    }
                elif step.get("stop"):
                    hook_args = ["stop"]
                    payload = {
                        "hook_event_name": "Stop",
                        "stop_hook_active": bool(step.get("stop_hook_active", False)),
                    }
                else:
                    hook_args = list(step.get("args", []))
                    payload = dict(step.get("payload", {}))
                payload.setdefault("session_id", "{session}")
                payload.setdefault("cwd", "{cwd}")
                payload = substitute(payload, work, session)
                done = run_cmd(
                    [sys.executable, str(script), *hook_args],
                    cwd=work,
                    env=env,
                    check=False,
                    timeout=600,
                    stdin=json.dumps(payload),
                )
                fails = check_step(step, done)
                if fails:
                    status = "fail"
                    messages += [f"{label} step {j}: {msg}" for msg in fails]
            expect = rd.get("expect_gate")
            if expect:
                summary = gate_summary(data, session)
                for msg in check_gate(expect, summary):
                    status = "fail"
                    messages.append(f"{label} gate: {msg}")
            if rd.get("scenario_checks"):
                for i, chk, detail in replay_scenario_checks(sc, results, work):
                    status = "fail"
                    messages.append(f"{label} check {i} ({chk['kind']}): {detail}")
        finally:
            if client is not None:
                client.close()
            if not getattr(args, "keep", False):
                shutil.rmtree(run_dir, ignore_errors=True)
            else:
                messages.append(f"{label}: kept {run_dir}")
    return status, messages


def check_step(step: dict[str, Any], done: subprocess.CompletedProcess[str]) -> list[str]:
    fails = []
    want_exit = step.get("expect_exit", 0)
    if done.returncode != want_exit:
        fails.append(f"exit {done.returncode}, expected {want_exit}; stderr: {done.stderr[:300]!r}")
    for needle in step.get("expect_stderr", []):
        if needle not in done.stderr:
            fails.append(f"stderr lacks {needle!r}: {done.stderr[:300]!r}")
    for needle in step.get("expect_no_stderr", []):
        if needle in done.stderr:
            fails.append(f"stderr has {needle!r}")
    stdout_text = done.stdout
    try:  # also search inside JSON output, which may escape non-ASCII letters
        stdout_text += "\n" + "\n".join(strings_in(json.loads(done.stdout)))
    except ValueError:
        pass
    for needle in step.get("expect_stdout", []):
        if needle not in stdout_text:
            fails.append(f"stdout lacks {needle!r}: {done.stdout[:300]!r}")
    if step.get("expect_stdout_empty") and done.stdout.strip():
        fails.append(f"stdout should be empty: {done.stdout[:300]!r}")
    want_json = step.get("expect_stdout_json")
    if want_json:
        try:
            got = json.loads(done.stdout)
        except ValueError:
            fails.append(f"stdout isn't JSON: {done.stdout[:300]!r}")
        else:
            for key, value in want_json.items():
                if got.get(key) != value:
                    fails.append(f"stdout JSON {key}={got.get(key)!r}, expected {value!r}")
    return fails


def check_gate(expect: dict[str, Any], summary: dict[str, Any]) -> list[str]:
    fails = []
    lo = expect.get("edited_min", expect.get("edited"))
    hi = expect.get("edited_max", expect.get("edited"))
    if lo is not None and summary["edited"] < lo:
        fails.append(f"edited markers {summary['edited']} < {lo}")
    if hi is not None and summary["edited"] > hi:
        fails.append(f"edited markers {summary['edited']} > {hi}")
    if "reviewed" in expect and summary["reviewed"] != expect["reviewed"]:
        fails.append(f"reviewed is {summary['reviewed']}, expected {expect['reviewed']}")
    return fails


# --------------------------------------------------------------------------- live layer


@dataclass
class LiveEvidence:
    init: dict[str, Any]
    events: list[dict[str, Any]]
    transcript: list[dict[str, Any]]
    probe: list[dict[str, Any]]
    gate: dict[str, Any]
    work: Path
    exit_code: int
    plugins: list[Plugin]
    plugins_root: Path

    def corpus(self, scope: str = "any") -> str:
        parts: list[str] = []
        for ev in self.events:
            if ev.get("type") == "system" and ev.get("subtype") == "init":
                continue  # a list of what is available (agents, skills), not what happened
            sub = bool(ev.get("parent_tool_use_id"))
            if scope == "any" or (scope == "subagent") == sub:
                parts += strings_in(ev)
        if scope in ("any", "main"):
            for row in self.transcript:
                parts += strings_in(row)
        return "\n".join(parts)

    def tool_uses(self) -> list[dict[str, Any]]:
        uses = []
        for ev in self.events:
            message = ev.get("message")
            if ev.get("type") != "assistant" or not isinstance(message, dict):
                continue
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    uses.append(block)
        return uses


def claude_version() -> str:
    try:
        return run_cmd(["claude", "--version"], timeout=60).stdout.strip()
    except HarnessError:
        return ""


def session_model(flag: str | None) -> str | None:
    """--model wins; `--model default` means claude's own default; else targets.toml [runner] model."""
    if flag:
        return None if flag == "default" else flag
    model = load_targets().get("runner", {}).get("model")
    return model or None


def live_command(
    sc: Scenario, plugins: list[Plugin], prompt: str, model: str | None, interactive: bool
) -> tuple[list[str], dict[str, str]]:
    allowed = BASE_ALLOWED_TOOLS + list(sc.data.get("allow_tools", []))
    cmd = ["claude"]
    if not interactive:
        cmd += ["-p", prompt]
    extra_env: dict[str, str] = {}
    if sc.data.get("install") == "marketplace":
        settings = marketplace_settings(plugins)
        cmd += ["--settings", json.dumps(settings)]
        extra_env["CLAUDE_CODE_SYNC_PLUGIN_INSTALL"] = "1"
    else:
        for plugin in plugins:
            cmd += ["--plugin-dir", str(plugin.root)]
    cmd += ["--setting-sources", "project,local"]
    if not interactive:
        cmd += [
            "--output-format",
            "stream-json",
            "--verbose",
            "--forward-subagent-text",
            "--permission-mode",
            "acceptEdits",
            "--allowedTools",
            ",".join(allowed),
            "--permission-prompts",
            "none",
            "--max-turns",
            str(sc.data.get("max_turns", 8)),
        ]
    if model:
        cmd += ["--model", model]
    return cmd, extra_env


def marketplace_settings(plugins: list[Plugin]) -> dict[str, Any]:
    markets: dict[str, Any] = {}
    enabled: dict[str, bool] = {}
    for plugin in plugins:
        manifest = plugin.repo_dir / ".claude-plugin" / "marketplace.json"
        try:
            market = json.loads(manifest.read_text(encoding="utf-8"))["name"]
        except (OSError, ValueError, KeyError) as exc:
            raise HarnessError(f"{plugin.name}: no marketplace name in {manifest}") from exc
        markets[market] = {"source": {"source": "github", "repo": plugin.repo, "ref": plugin.sha}}
        enabled[f"{plugin.name}@{market}"] = True
    return {"extraKnownMarketplaces": markets, "enabledPlugins": enabled}


def find_transcript(session_id: str) -> Path | None:
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    hits = sorted((config / "projects").glob(f"*/{session_id}.jsonl")) if session_id else []
    return hits[0] if hits else None


def live_run(sc: Scenario, args: argparse.Namespace) -> dict[str, Any]:
    plugins = resolve_plugins(sc.plugins, args)
    for plugin in plugins:
        prewarm(plugin)
    run_id = new_run_id(sc, plugins)
    run_dir = sandbox_home() / "work" / run_id
    work, raw, plugins_root = run_dir / "work", run_dir / "raw", run_dir / "plugins-root"
    run_dir.mkdir(parents=True)
    raw.mkdir()
    build_work_copy(sc, work)
    base_commit = git(work, "rev-parse", "HEAD").strip()
    prompt = render_prompt(sc)
    model = session_model(args.model)
    cmd, extra_env = live_command(sc, plugins, prompt, model, interactive=False)
    env = {k: v for k, v in os.environ.items() if k not in {"CLAUDECODE", "VIRTUAL_ENV"}}
    env.update(sc.data.get("env", {}))
    env.update(extra_env)
    env["CLAUDE_CODE_PLUGIN_CACHE_DIR"] = str(plugins_root)
    started = now_utc()
    print(f"[{sc.id}] running in {run_dir}", file=sys.stderr)
    with (
        (raw / "stream.jsonl").open("w", encoding="utf-8") as out,
        (raw / "stderr.txt").open("w", encoding="utf-8") as err,
    ):
        try:
            done = subprocess.run(
                cmd, cwd=work, env=env, stdout=out, stderr=err, timeout=args.timeout, check=False
            )
            exit_code = done.returncode
        except FileNotFoundError as exc:
            raise HarnessError("claude not found on PATH") from exc
        except subprocess.TimeoutExpired:
            exit_code = -1
    ended = now_utc()
    events = read_jsonl(raw / "stream.jsonl")
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    session_id = str(init.get("session_id") or "")
    transcript_path = find_transcript(session_id)
    if transcript_path:
        shutil.copy2(transcript_path, raw / "transcript.jsonl")
    evidence = LiveEvidence(
        init=init,
        events=events,
        transcript=read_jsonl(raw / "transcript.jsonl"),
        probe=read_jsonl(work / ".sandbox-run" / "probe.jsonl"),
        gate=gate_summary(plugins_root, session_id),
        work=work,
        exit_code=exit_code,
        plugins=plugins,
        plugins_root=plugins_root,
    )
    final = next((e for e in reversed(events) if e.get("type") == "result"), {})
    results = []
    harness_note = ""
    if not init:
        stderr_text = (raw / "stderr.txt").read_text(encoding="utf-8", errors="replace")
        harness_note = (
            "claude never started a session (no system/init event). Signed in? "
            f"stderr: {stderr_text[:300]}"
        )
    elif final.get("is_error") and final.get("terminal_reason") == "api_error":
        harness_note = (
            "claude started but every model call failed (not signed in, out of usage, or offline): "
            f"{str(final.get('result'))[:200]}"
        )
    else:
        for chk in sc.checks:
            ok, detail = evaluate(chk, evidence)
            results.append(
                {
                    "kind": chk["kind"],
                    "level": chk["level"],
                    "spec": {k: v for k, v in chk.items() if k not in {"kind", "level"}},
                    "passed": ok,
                    "detail": redact(detail, [run_dir]),
                }
            )
    required_failed = any(r["level"] == "required" and not r["passed"] for r in results)
    outcome = "harness_error" if harness_note else ("fail" if required_failed else "pass")
    record = {
        "run_id": run_id,
        "scenario": {"id": sc.id, "title": sc.data.get("title"), "group": sc.group},
        "outcome": outcome,
        "harness_note": redact(harness_note, [run_dir]),
        "plugins": [p.record() for p in plugins],
        "install": sc.data.get("install", "plugin-dir"),
        "sandbox_commit": sandbox_commit(),
        "claude_code_version": init.get("claude_code_version") or claude_version(),
        "model_requested": model or "claude default",
        "model": init.get("model"),
        "started": started.isoformat(timespec="seconds"),
        "ended": ended.isoformat(timespec="seconds"),
        "claude_exit": exit_code,
        "turns": final.get("num_turns"),
        "permission_denials": [
            d.get("tool_name") for d in final.get("permission_denials") or [] if isinstance(d, dict)
        ],
        "loaded_plugins": [p.get("name") for p in init.get("plugins") or [] if isinstance(p, dict)],
        "plugin_errors": redact(json.dumps(init.get("plugin_errors") or []), [run_dir])[
            :EXCERPT_LIMIT
        ],
        "probe_events": len(evidence.probe),
        "gate": evidence.gate,
        "work_base_commit": base_commit,
        "checks": results,
        "by": args.by,
    }
    # A harness error says nothing about the plugin, so it stays out of results/ (kept in raw/).
    out_path = (
        run_dir / "result.json" if outcome == "harness_error" else RESULTS_DIR / f"{run_id}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    record["_path"] = redact(
        str(out_path.relative_to(REPO_ROOT) if out_path.is_relative_to(REPO_ROOT) else out_path)
    )
    record["_run_dir"] = str(run_dir)
    return record


def sandbox_commit() -> str:
    try:
        sha = run_cmd(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short=12", "HEAD"]
        ).stdout.strip()
        dirty = run_cmd(
            [
                "git",
                "-C",
                str(REPO_ROOT),
                "status",
                "--porcelain",
                "--",
                "project",
                "scenarios",
                "scripts",
                "targets.toml",
            ]
        ).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except HarnessError:
        return "unknown"


def find_text(corpus: str, chk: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(found, missing) needles for a text check."""
    found, missing = [], []
    for needle in chk.get("contains", []):
        (found if needle in corpus else missing).append(needle)
    pattern = chk.get("regex")
    if pattern:
        (found if re.search(pattern, corpus, re.MULTILINE) else missing).append(f"/{pattern}/")
    return found, missing


def evaluate(chk: dict[str, Any], ev: LiveEvidence) -> tuple[bool, str]:
    kind = chk["kind"]
    if kind in ("plugin_loaded", "plugin_not_loaded"):
        listed = [p for p in ev.init.get("plugins") or [] if isinstance(p, dict)]
        match = [p for p in listed if p.get("name") == chk["plugin"]]
        if kind == "plugin_not_loaded":
            return (not match), f"loaded: {[p.get('name') for p in listed]}"
        if not match:
            return (
                False,
                f"not loaded; loaded: {[p.get('name') for p in listed]}; errors: {ev.init.get('plugin_errors')}",
            )
        path = Path(str(match[0].get("path") or ""))
        source = chk.get("source", "plugin-dir")
        if source == "marketplace":
            ok = str(path).startswith(str(ev.plugins_root))
        else:
            roots = [p.root for p in ev.plugins if p.name == chk["plugin"]]
            ok = any(str(path.resolve()) == str(r) for r in roots)
        errors = [e for e in ev.init.get("plugin_errors") or [] if chk["plugin"] in json.dumps(e)]
        return ok and not errors, f"path {path}; errors {errors}"
    if kind == "mcp_server":
        servers = [s for s in ev.init.get("mcp_servers") or [] if isinstance(s, dict)]
        hits = [s for s in servers if re.search(chk["server"], str(s.get("name", "")))]
        want = chk.get("status", "connected")
        if any(s.get("status") == want for s in hits):
            return True, f"servers: {servers}"
        if want == "connected":
            # `claude -p` writes system/init while a plugin's MCP server may still be starting, so
            # it reports `pending` and the stream never says more. Claude can only call tools of a
            # server that connected, so a call to one of its tools shows it did.
            names = [str(u.get("name")) for u in ev.tool_uses()]
            for s in hits:
                prefix = f"mcp__{str(s.get('name', '')).replace(':', '_')}__"
                used = sorted({n for n in names if n.startswith(prefix)})
                if s.get("status") == "pending" and used:
                    return True, f"init said pending, but the server's tools were called: {used}"
        return False, f"servers: {servers}"
    if kind == "probe_count":
        rows = [r for r in ev.probe if r.get("event") == chk["event"]]
        if "file" in chk:
            want = chk["file"].replace("\\", "/")
            rows = [r for r in rows if str(r.get("file") or "").replace("\\", "/") == want]
        if "stop_hook_active" in chk:
            rows = [r for r in rows if bool(r.get("stop_hook_active")) == chk["stop_hook_active"]]
        n = len(rows)
        ok = n >= chk.get("min", 0) and ("max" not in chk or n <= chk["max"])
        return ok, f"{n} matching probe events"
    if kind in ("text", "no_text"):
        corpus = ev.corpus(chk.get("scope", "any"))
        found, missing = find_text(corpus, chk)
        if kind == "text":
            at = corpus.find(found[0]) if found and not found[0].startswith("/") else 0
            return (
                not missing,
                f"missing {missing}; context: {excerpt(corpus, at)!r}"
                if missing
                else excerpt(corpus, at),
            )
        at = corpus.find(found[0]) if found and not found[0].startswith("/") else 0
        return not found, f"found {found}: {excerpt(corpus, at)!r}" if found else "none found"
    if kind == "agent_called":
        types = [
            str((u.get("input") or {}).get("subagent_type"))
            for u in ev.tool_uses()
            if u.get("name") in ("Agent", "Task")
        ]
        return chk["subagent_type"] in types, f"subagents called: {types}"
    if kind == "tool_called":
        names = [str(u.get("name")) for u in ev.tool_uses()]
        hits = [n for n in names if re.search(chk["regex"], n)]
        return len(hits) >= chk.get("min", 1), f"tools called: {sorted(set(names))}"
    if kind == "gate_state":
        fails = check_gate(chk, ev.gate)
        return not fails, f"gate {ev.gate}; {fails}"
    if kind == "git_status":
        out = git(ev.work, "status", "--porcelain", "-z", "--untracked-files=all")
        changed = {e[3:] for e in out.split("\0") if len(e) > 3}
        bad = [f for f in chk.get("changed", []) if f not in changed]
        bad += [f for f in chk.get("unchanged", []) if f in changed]
        return not bad, f"changed: {sorted(changed)}"
    if kind == "file_matches":
        path = ev.work / chk["file"]
        if not path.is_file():
            return False, "file missing"
        text = path.read_text(encoding="utf-8", errors="replace")
        ok = True
        if "regex" in chk:
            ok = ok and re.search(chk["regex"], text, re.MULTILINE) is not None
        if "not_regex" in chk:
            ok = ok and re.search(chk["not_regex"], text, re.MULTILINE) is None
        return ok, excerpt(text)
    if kind == "exit_ok":
        return ev.exit_code == 0, f"claude exit {ev.exit_code}"
    return False, f"unknown check kind {kind}"


# --------------------------------------------------------------------------- commands


def cmd_list(args: argparse.Namespace) -> int:
    for sc in load_scenarios():
        replay = "replay" if sc.replays else "      "
        print(f"{sc.id}  {sc.group:<20} {replay}  {sc.data.get('title', '')}")
    return EXIT_PASS


def cmd_lint(args: argparse.Namespace) -> int:
    targets = load_targets()
    problems = lint_targets(targets, args.strict_targets) + lint_scenarios(
        load_scenarios(), targets
    )
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problem(s)")
    return EXIT_FAIL if problems else EXIT_PASS


def cmd_fetch(args: argparse.Namespace) -> int:
    names = args.plugins or list(load_targets().get("plugins", {}))
    for plugin in resolve_plugins(names, args):
        print(
            f"{plugin.name}: {plugin.repo}@{plugin.ref} = {plugin.sha} -> {redact(str(plugin.root))}"
        )
    return EXIT_PASS


def cmd_replay(args: argparse.Namespace) -> int:
    windows_guard(needs_python3=False)
    worst = EXIT_PASS
    for sc in select(load_scenarios(), args.ids):
        status, messages = replay_scenario(sc, args)
        print(f"{sc.id:<4} {status}")
        for msg in messages:
            print(f"     {msg}")
        if status == "harness_error":
            worst = EXIT_HARNESS
        elif status == "fail" and worst == EXIT_PASS:
            worst = EXIT_FAIL
    return worst


def cmd_run(args: argparse.Namespace) -> int:
    windows_guard(needs_python3=True)
    version = claude_version()
    if not version:
        raise HarnessError("claude isn't on PATH; live runs need a signed-in Claude Code")
    minimum = load_targets().get("runner", {}).get("min_claude_version", "0.0.0")
    if version_tuple(version) < version_tuple(minimum):
        raise HarnessError(f"claude {version} is older than {minimum}")
    worst = EXIT_PASS
    for sc in select(load_scenarios(), args.ids):
        for _ in range(args.repeat):
            record = live_run(sc, args)
            print(f"{sc.id:<4} {record['outcome']:<13} {record['_path']}")
            if record["harness_note"]:
                print(f"     {record['harness_note']}")
            for chk in record["checks"]:
                if not chk["passed"]:
                    print(f"     {chk['level']} {chk['kind']} failed: {chk['detail'][:200]}")
            if not args.keep:
                shutil.rmtree(Path(record["_run_dir"]) / "work", ignore_errors=True)
            if record["outcome"] == "harness_error":
                worst = EXIT_HARNESS
            elif record["outcome"] == "fail" and worst == EXIT_PASS:
                worst = EXIT_FAIL
    return worst


def cmd_open(args: argparse.Namespace) -> int:
    windows_guard(needs_python3=True)
    (sc,) = select(load_scenarios(), [args.id])
    plugins = resolve_plugins(sc.plugins, args)
    for plugin in plugins:
        prewarm(plugin)
    run_id = new_run_id(sc, plugins)
    run_dir = sandbox_home() / "work" / run_id
    work = run_dir / "work"
    run_dir.mkdir(parents=True)
    build_work_copy(sc, work)
    cmd, extra_env = live_command(sc, plugins, "", session_model(args.model), interactive=True)
    env_parts = [f"CLAUDE_CODE_PLUGIN_CACHE_DIR={run_dir / 'plugins-root'}"]
    env_parts += [f"{k}={v}" for k, v in {**sc.data.get("env", {}), **extra_env}.items()]
    quoted = " ".join(shlex_quote(c) for c in cmd)
    print(f"Work copy: {work}\n\nPaste this prompt once the session starts:\n")
    print(render_prompt(sc))
    print("Command:\n")
    print(
        f"cd {shlex_quote(str(work))} && env -u CLAUDECODE {' '.join(shlex_quote(e) for e in env_parts)} {quoted}"
    )
    return EXIT_PASS


def shlex_quote(text: str) -> str:
    import shlex

    return shlex.quote(text)


def cmd_report(args: argparse.Namespace) -> int:
    rows = []
    for path in sorted(RESULTS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if args.since and data.get("started", "") < args.since:
            continue
        if args.plugin and args.plugin not in [p.get("name") for p in data.get("plugins", [])]:
            continue
        rows.append(data)
    print(f"{'started':<26} {'scen':<5} {'outcome':<14} {'plugin sha':<13} run id")
    for data in rows:
        sha = (data.get("plugins") or [{}])[0].get("sha", "")[:12]
        print(
            f"{data.get('started', ''):<26} {data['scenario']['id']:<5} {data.get('outcome', ''):<14} {sha:<13} {data.get('run_id')}"
        )
    print(f"{len(rows)} run(s)")
    return EXIT_PASS


# --------------------------------------------------------------------------- clean

SESSION_ID_RE = re.compile(r"[0-9A-Za-z-]{8,64}")


def claude_config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def project_slug(path: Path) -> str:
    """Claude Code's folder name under projects/ for a session started in `path`."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def norm(path: Path | str) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def run_session_ids(run_dir: Path) -> set[str]:
    """Session ids the runner recorded for this run (stream-json init, copied transcript)."""
    ids = set()
    for row in read_jsonl(run_dir / "raw" / "stream.jsonl"):
        if row.get("type") == "system" and row.get("subtype") == "init":
            ids.add(str(row.get("session_id") or ""))
    for row in read_jsonl(run_dir / "raw" / "transcript.jsonl")[:50]:
        ids.add(str(row.get("sessionId") or ""))
    return {i for i in ids if SESSION_ID_RE.fullmatch(i)}


def transcript_cwds(path: Path, limit: int = 200) -> set[str]:
    cwds = set()
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for n, line in enumerate(fh):
                if n >= limit:
                    break
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("cwd"), str):
                    cwds.add(row["cwd"])
    except OSError:
        pass
    return cwds


def run_transcripts(run_dir: Path) -> list[Path]:
    """Claude Code session files that belong to this sandbox run, and nothing else.

    A file counts only if every `cwd` it records is the run's work copy (or inside it). A file
    that records no cwd counts only if the runner recorded its session id for this run AND it
    sits in the work copy's own projects/ folder.
    """
    work = run_dir / "work"
    roots = {norm(work), norm(work.resolve())}
    slugs = {project_slug(work), project_slug(work.resolve())}
    projects = claude_config_dir() / "projects"
    if not projects.is_dir():
        return []
    ids = run_session_ids(run_dir)
    candidates: set[Path] = set()
    for sid in ids:
        candidates.update(projects.glob(f"*/{sid}.jsonl"))
    for slug in slugs:
        if (projects / slug).is_dir():
            candidates.update((projects / slug).glob("*.jsonl"))

    def inside(cwd: str) -> bool:
        c = norm(cwd)
        return any(c == r or c.startswith(r + os.sep) for r in roots)

    found = []
    for path in candidates:
        cwds = transcript_cwds(path)
        if cwds:
            if all(inside(c) for c in cwds):
                found.append(path)
        elif path.stem in ids and path.parent.name in slugs:
            found.append(path)
    return sorted(found)


def tree_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(dirpath) / name).lstat().st_size
            except OSError:
                pass
    return total


def remove_path(path: Path, allowed_root: Path) -> bool:
    """Delete a file or folder, but only inside allowed_root. True if it's gone."""
    if not path.resolve().is_relative_to(allowed_root.resolve()):
        raise HarnessError(f"refusing to delete {path}: not under {allowed_root}")

    def make_writable(func: Any, target: str, _exc: BaseException) -> None:
        os.chmod(target, 0o700)  # git's read-only object files on Windows
        func(target)

    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, onexc=make_writable)
    else:
        path.unlink(missing_ok=True)
    return not path.exists()


def recorded_shas(run_ids: set[str], run_dirs: list[Path]) -> set[str]:
    """Plugin commits used by these runs, from their result files."""
    shas = set()
    files = [RESULTS_DIR / f"{rid}.json" for rid in run_ids] + [d / "result.json" for d in run_dirs]
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        shas.update(
            str(p.get("sha") or "") for p in data.get("plugins") or [] if isinstance(p, dict)
        )
    return {s for s in shas if s}


def current_target_shas() -> tuple[set[str], set[str]]:
    """(commits targets.toml points at now, repos whose ref couldn't be resolved)."""
    shas, unresolved = set(), set()
    for spec in load_targets().get("plugins", {}).values():
        repo = spec["repo"]
        try:
            shas.add(spec.get("sha") or resolve_sha(repo, spec.get("ref", "main")))
        except HarnessError:
            unresolved.add(repo.replace("/", "-"))
    return shas, unresolved


def cmd_clean(args: argparse.Namespace) -> int:
    home = sandbox_home()
    config = claude_config_dir()
    cutoff = time.time() - args.older_than * 86400
    plan: list[tuple[str, Path, Path]] = []  # (what, path, allowed root)
    notes: list[str] = []

    # 1. Run folders: work copy, raw output, transcript copy, hook state, plugin data.
    base = home / "work"
    runs = sorted(d for d in base.iterdir() if d.is_dir()) if base.is_dir() else []
    old_runs = [d for d in runs if d.stat().st_mtime < cutoff]
    kept_runs = [d for d in runs if d not in old_runs]
    for run_dir in old_runs:
        plan.append(("run folder", run_dir, base))
        # 2. Claude Code's own session files for that run, tied by session id and work path.
        for transcript in run_transcripts(run_dir):
            plan.append(("session file", transcript, config / "projects"))
            companion = transcript.with_suffix("")  # subagent transcripts live in <session id>/
            if companion.is_dir():
                plan.append(("session folder", companion, config / "projects"))
    slug_dirs = {
        config / "projects" / project_slug(p)
        for d in old_runs
        for p in (d / "work", (d / "work").resolve())
    }

    # 3. Plugin checkouts no kept run and no current target uses, unused for --older-than days.
    plugins_base = home / "plugins"
    keep = recorded_shas({d.name for d in kept_runs}, kept_runs)
    keep_prefixes = {d.name.rsplit("-", 2)[-2] for d in kept_runs if d.name.count("-") >= 3}
    target_shas, unresolved = current_target_shas()
    keep |= target_shas
    for repo in sorted(unresolved):
        notes.append(f"kept every checkout of {repo}: couldn't resolve its targets.toml ref")
    repo_dirs = (
        sorted(d for d in plugins_base.iterdir() if d.is_dir()) if plugins_base.is_dir() else []
    )
    for repo_dir in repo_dirs:
        if repo_dir.name in unresolved:
            continue
        for checkout in sorted(d for d in repo_dir.iterdir() if d.is_dir()):
            sha = checkout.name
            used = sha in keep or any(sha.startswith(p) for p in keep_prefixes)
            if not used and checkout.stat().st_mtime < cutoff:
                plan.append(("plugin checkout", checkout, plugins_base))

    verb = "would remove" if args.dry_run else "removed"
    totals: dict[str, list[int]] = {}
    failed = []
    for what, path, root in plan:
        size = tree_size(path) if path.exists() else 0
        if args.dry_run:
            print(f"{verb} {what}: {redact(str(path))} ({size // 1024} KiB)")
            gone = True
        else:
            gone = remove_path(path, root) if path.exists() else True
        if gone:
            count_size = totals.setdefault(what, [0, 0])
            count_size[0] += 1
            count_size[1] += size
        else:
            failed.append(path)
    if not args.dry_run:
        for slug_dir in slug_dirs:  # the work copy's own projects/ folder, once it's empty
            if slug_dir.is_dir() and not any(slug_dir.iterdir()):
                slug_dir.rmdir()
        for repo_dir in repo_dirs:
            if repo_dir.is_dir() and not any(repo_dir.iterdir()):
                repo_dir.rmdir()
    summary = (
        ", ".join(f"{n} {what}{'s' if n != 1 else ''}" for what, (n, _b) in totals.items())
        or "nothing"
    )
    freed = sum(b for _n, b in totals.values()) // (1024 * 1024)
    print(f"{verb} {summary} older than {args.older_than} day(s); {freed} MiB")
    for note in notes:
        print(f"note  {note}")
    for path in failed:
        print(f"FIX   couldn't remove {redact(str(path))}")
    return EXIT_HARNESS if failed else EXIT_PASS


def cmd_doctor(args: argparse.Namespace) -> int:
    ok = True

    def line(good: bool, text: str) -> None:
        nonlocal ok
        ok = ok and good
        print(("ok    " if good else "FIX   ") + text)

    line(sys.version_info >= (3, 12), f"python {sys.version.split()[0]} (need 3.12+)")
    for tool in ("git", "uv"):
        line(shutil.which(tool) is not None, f"{tool} on PATH")
    if os.name == "nt":
        try:
            windows_guard(needs_python3=True)
            line(True, "windows: uv pinned to this Python, python3 is not the Store stub")
        except HarnessError as exc:
            line(False, f"windows: {redact(str(exc))}")
    version = claude_version()
    minimum = load_targets().get("runner", {}).get("min_claude_version", "0.0.0")
    line(
        bool(version) and version_tuple(version) >= version_tuple(minimum),
        f"claude {version or 'missing'} (need {minimum}+)",
    )
    if version:
        status = run_cmd(["claude", "auth", "status"], check=False, timeout=60)
        line(
            status.returncode == 0,
            "claude signed in (`claude auth status`)"
            if status.returncode == 0
            else "claude not signed in: run `claude` once and sign in yourself",
        )
    if os.environ.get("CLAUDECODE"):
        print(
            "note  CLAUDECODE is set (you're inside a Claude Code session); the runner unsets it for the session under test"
        )
    print(f"note  work copies and plugin checkouts go under {redact(str(sandbox_home()))}")
    return EXIT_PASS if ok else EXIT_HARNESS


def add_plugin_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--plugin-ref", help="branch or tag of the plugin repo (every plugin the scenario loads)"
    )
    group.add_argument("--plugin-sha", help="full commit SHA of the plugin repo")
    group.add_argument(
        "--plugin-repo-dir",
        help="use a local checkout of the plugin repo as it is (records -dirty)",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sandbox.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check this machine can do live runs").set_defaults(
        func=cmd_doctor
    )
    sub.add_parser("list", help="list scenarios").set_defaults(func=cmd_list)

    p = sub.add_parser("lint", help="validate targets.toml and scenarios")
    p.add_argument("--strict-targets", action="store_true", help="main's rule: ref = main, no sha")
    p.set_defaults(func=cmd_lint)

    p = sub.add_parser("fetch", help="resolve and cache plugin checkouts")
    p.add_argument("plugins", nargs="*")
    add_plugin_options(p)
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("replay", help="replay hook inputs; no model")
    p.add_argument("ids", nargs="*", help="scenario ids, group names, or all (default)")
    p.add_argument("--keep", action="store_true", help="keep work copies")
    add_plugin_options(p)
    p.set_defaults(func=cmd_replay)

    p = sub.add_parser("run", help="live run with a real claude -p")
    p.add_argument("ids", nargs="+", help="scenario ids, group names, or all")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--keep", action="store_true", help="keep the work copy after the run")
    p.add_argument(
        "--model",
        help="model for the session (default: targets.toml [runner] model; `default` = claude's own)",
    )
    p.add_argument("--timeout", type=int, default=1800, help="seconds per run")
    p.add_argument("--by", default="agent", choices=["agent", "sean"], help="who ran it")
    add_plugin_options(p)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("open", help="build a work copy and print an interactive claude command")
    p.add_argument("id")
    p.add_argument("--model", help="as for run")
    add_plugin_options(p)
    p.set_defaults(func=cmd_open)

    p = sub.add_parser("report", help="summarise results/runs/")
    p.add_argument("--since", help="ISO date, e.g. 2026-12-01")
    p.add_argument("--plugin")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser(
        "clean",
        help="delete old run folders, their Claude Code session files, and unused plugin checkouts",
    )
    p.add_argument("--older-than", type=int, default=7, help="days (default 7)")
    p.add_argument("--dry-run", action="store_true", help="list what would go; delete nothing")
    p.set_defaults(func=cmd_clean)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except HarnessError as exc:
        print(f"harness error: {redact(str(exc))}", file=sys.stderr)
        return EXIT_HARNESS


if __name__ == "__main__":
    sys.exit(main())
