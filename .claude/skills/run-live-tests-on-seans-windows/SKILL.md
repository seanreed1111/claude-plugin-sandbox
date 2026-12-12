---
name: run-live-tests-on-seans-windows
description: Use before any live run (`sandbox.py run`, `open`, or `doctor` for a live run) on Sean's Windows computer, including when a Remote Control or Duet session drives it. Gives the environment that makes the runner work there, explains the Smart App Control popups ("cannot verify python.exe"), and lists the known Windows-only harness failures so they are not reported as plugin bugs.
---

# Live runs on Sean's Windows computer

Verified 2026-12-12 against runner commit `31bae20`, Claude Code 2.1.346, plugin commit `abe5a42`.
If the setup below no longer matches the machine, say so; don't improvise around Windows security.

## Why the plain commands fail here

1. **Smart App Control blocks uv's downloaded Python.** `uv sync` in the work copy picks uv's own
   managed CPython 3.12 (`%APPDATA%\uv\python\cpython-3.12.*\python.exe`). Its `libcrypto-3-x64.dll`
   is unsigned, so Windows shows "part of this app has been blocked because it cannot verify
   python.exe" and the run dies. Sean's installed Python 3.14 is not blocked.
2. **`python3` is the Microsoft Store stub.** `%LOCALAPPDATA%\Microsoft\WindowsApps` comes before
   `%LOCALAPPDATA%\Python\bin` on PATH, so the plugin's hooks (`python3 .../gate.py`) and the probe
   hook print "Python was not found; run without arguments to install from the Microsoft Store" and
   do nothing. The result then shows `probe_events: 0` and every hook check fails. That is a
   harness failure, not a plugin finding.
3. **The Bash tool and PowerShell have different PATHs.** In Git Bash, `python3` is the Store stub.
   Use PowerShell for runs, or call `/c/Users/seanr/AppData/Local/Python/bin/python.exe` by full path.

## The environment that works

Run from PowerShell, in the repo root. These variables apply to that process and its children only;
don't set them machine-wide and don't edit anything outside this repo.

```powershell
$env:PATH = "C:\Users\seanr\AppData\Local\Python\bin;" + $env:PATH
$env:UV_PYTHON = "C:\Users\seanr\AppData\Local\Python\pythoncore-3.14-64\python.exe"
$env:UV_PYTHON_PREFERENCE = "only-system"
$env:UV_PYTHON_DOWNLOADS = "never"
python3 scripts/sandbox.py doctor
python3 scripts/sandbox.py run S02 --by agent --keep 2>&1 | ForEach-Object { "$_" }
```

- Confirm the interpreter first: `uv python list --only-installed` should list a 3.14 under
  `%LOCALAPPDATA%\Python`. If the path differs, use what that command shows. Never use the one
  under `%APPDATA%\uv\python`.
- The runner prints progress on stderr; `| ForEach-Object { "$_" }` stops PowerShell 5.1 wrapping it
  in a red `NativeCommandError`.
- `--keep` leaves the work copy for inspection. Use it, then clean up (below).
- Runs take 5 to 60 seconds each and the tool may move them to the background. Don't start a second
  copy while one runs. Read its output file when the notification arrives.

## If a popup appears, or a run looks blocked

Stop what you started (by its task id), and don't start another run. Windows records every block;
read it, don't guess:

```powershell
Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-CodeIntegrity/Operational'; StartTime=(Get-Date).AddMinutes(-30)} |
  Where-Object Id -in 3033,3077 | ForEach-Object { ($_.Message -split "`n")[0] } | Select-Object -Unique
```

The message names the blocked file. Tell Sean which file and which command started it. Do not turn
Smart App Control off, change code-integrity or signing policy, add exclusions, copy or rename
executables to get past a block, or install a different Python as a workaround. If the 3.14 setup is
blocked too, stop live work on this machine and say that the Codespace (`.devcontainer/`) is the
alternative.

## Known Windows-only harness failures (not plugin bugs)

Until these are fixed in the runner (a pull request), expect them and say so in the report:

| Symptom | Cause |
| :- | :- |
| Scenarios with `probe_count` plus `file =` (S01, S02) fail with "0 matching probe events" although the hook fired | The probe logs `src\sandbox_app\x.py`; the check compares `src/sandbox_app/x.py` |
| S08 and S09 fail `no_text ["ai-code-validator"]` | The check also matches the agent list in the `system/init` event. Their other checks (gate state absent, one Stop event, no checks-failed text) show the off switch works |
| `replay` fails S07 and reports `harness_error` on S13 | Windows paths and `.venv/bin/python`; CI on Linux is the authority for replay |

A required check failing is only a plugin finding when the cause is in the plugin's output. Open the
result's `checks[].detail` and the raw transcript for that check before saying which it is.

## After a run

- Delete only the work copies you created, by exact name, under
  `~\.cache\claude-plugin-sandbox\work\<run id>` (the run id is in the `[S02] running in ...` line).
  Leave the plugin cache `~\.cache\claude-plugin-sandbox\plugins` alone.
- Result files in `results/runs/` are never edited or deleted. A run that failed for a harness
  reason (0 probe events, Store-stub message) is not worth committing; leave it untracked and tell
  Sean. Commit only runs that mean something, as the repo's CLAUDE.md describes.
- Report which scenarios ran, the plugin SHA, the result file names, and for each failure the failed
  check's detail plus whether it is a plugin finding or one of the harness failures above.

## What the hooks looked like when it worked (S02, S04, S07)

- PostToolUse after a Write: `python-dev-toolkit checks failed after editing ...\summary.py` then
  `ruff check:` and `F401 [*] json imported but unused`; for ty,
  `error[invalid-explicit-return]: Return type does not match returned value`.
- Stop: `Before you finish: these Python files changed in this session and haven't been reviewed ...
  Run the python-dev-toolkit:ai-code-validator subagent`, then a second Stop with
  `stop_hook_active: true`, and gate state `reviewed: true`.
