---
name: run-live-tests-on-seans-windows
description: Use before any live or replay run (`sandbox.py run`, `open`, `replay`, `doctor`) on Sean's Windows computer, including when a Remote Control or Duet session drives it. Run everything through scripts/sandbox.ps1. Explains the Smart App Control popups ("cannot verify python.exe"), what to do when one appears, and what the runner now refuses to do.
---

# Running the sandbox on Sean's Windows computer

Verified 2026-12-12 with Claude Code 2.1.346 and plugin commit `abe5a42`: S01, S02, S04 to S09 and
S13 pass live, the full replay passes, and Windows logged no code-integrity blocks.

## The one rule

**Run the runner through `scripts\sandbox.ps1`, from PowerShell.** Same arguments as `sandbox.py`:

```powershell
scripts\sandbox.ps1 doctor
scripts\sandbox.ps1 run S02 S07 --by agent --keep
scripts\sandbox.ps1 replay
```

Don't run `python3 scripts/sandbox.py` directly, and don't use Git Bash for it (there `python3` is the
Microsoft Store stub). The runner now refuses to start a live session when it would fail this way
(exit 2, "harness error ... Run it through scripts/sandbox.ps1"), so if you see that message, switch
to the wrapper; don't try to get round it.

The wrapper finds an installed Python 3.12+ that has a real `python3.exe` (today
`%LOCALAPPDATA%\Python\bin`, Python 3.14), puts that folder first on PATH, and pins uv to it
(`UV_PYTHON`, `UV_PYTHON_PREFERENCE=only-system`, `UV_PYTHON_DOWNLOADS=never`) for that one process.
It restores your environment afterwards. Don't set `UV_PROJECT_ENVIRONMENT` or other `UV_*`
variables in the shell you run it from: a shared venv path made every work copy reuse one venv and
broke S05 and S13 during testing.

## Why the plain commands fail here

1. **Smart App Control blocks the Python that uv downloads itself**
   (`%APPDATA%\uv\python\cpython-3.12.*`; its `libcrypto-3-x64.dll` is unsigned). `uv sync` in a work
   copy picks it by default. The symptom is the popup "part of this app has been blocked because it
   cannot verify python.exe" and a run that dies.
2. **`python3` is the Store stub.** `%LOCALAPPDATA%\Microsoft\WindowsApps` comes before the real
   Python on PATH, so the plugin's hooks and the probe hook print "Python was not found; run
   without arguments to install from the Microsoft Store" and do nothing. The result then shows
   `probe_events: 0`. That is a harness failure, not a plugin finding.

## If a popup appears anyway, or a run looks blocked

Stop what you started (by its task id) and don't start another run. Windows records every block;
read it, don't guess:

```powershell
Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-CodeIntegrity/Operational'; StartTime=(Get-Date).AddMinutes(-30)} |
  Where-Object Id -in 3033,3077 | ForEach-Object { ($_.Message -split "`n")[0] } | Select-Object -Unique
```

The message names the blocked file. Tell Sean which file and which command started it. Do not turn
Smart App Control off, change code-integrity or signing policy, add exclusions, copy or rename
executables to get past a block, or install a different Python as a workaround. If the installed
Python is blocked too, stop live work on this machine and say the Codespace (`.devcontainer/`) is the
alternative.

## Telling a harness failure from a plugin finding

Exit 2 and `harness_error` are the harness. For a failed required check, open the result's
`checks[].detail` first. Signs of a harness problem: `probe_events: 0`, the Store-stub message in the
text, `claude_exit` not 0, `plugin_loaded` failing. A plugin finding is a hook or agent behaving
differently from the scenario's expectation while those are all healthy.

Fixed on 2026-12-12 (branch `fix/windows-harness`), so don't expect them any more: probe file paths
with backslashes, `no_text ai-code-validator` matching the agent list, and S13's hard-coded
`.venv/bin/python` (scenarios now use `{venv_python}`). Earlier replay failures of S07 were caused by
the blocked uv Python, not by the plugin.

## After a run

- Delete only the work copies you created, by exact name, under
  `~\.cache\claude-plugin-sandbox\work\<run id>` (the id is in the `[S02] running in ...` line).
  Live runs leave their work copy behind even without `--keep`. Leave
  `~\.cache\claude-plugin-sandbox\plugins` alone.
- Result files in `results/runs/` are never edited or deleted. A run that failed for a harness
  reason is not worth committing; leave it untracked and tell Sean. Commit only runs that mean
  something, as the repo's CLAUDE.md describes.
- Report which scenarios ran, the plugin SHA, the result file names, and for each failure the failed
  check's detail and whether it is a plugin finding.

## What the hooks look like when it works

- PostToolUse after a Write: `python-dev-toolkit checks failed after editing ...\summary.py`, then
  `ruff check:` and `F401 [*] json imported but unused`; for ty,
  `error[invalid-explicit-return]: Return type does not match returned value`.
- Stop: `Before you finish: these Python files changed in this session and haven't been reviewed ...
  Run the python-dev-toolkit:ai-code-validator subagent`, then a second Stop with
  `stop_hook_active: true`, and gate state `reviewed: true`.
