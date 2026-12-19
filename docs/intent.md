# claude-plugin-sandbox: intent

**Status:** built 2026-12-12 in `github.com/seanreed1111/claude-plugin-sandbox` from this spec. Where the build settled a detail the first draft left open, this file was updated to match the code.
**Covers:** the plugins in `github.com/seanreed1111/claude-plugins-for-python-devs` (marketplace `seanreed1111`), read at commit `d01b0a1`: `python-dev-toolkit` and `code-health`, and any plugin added there later.
**Reader:** whoever builds the repo, and every agent that runs tests in it later. Each choice marked **(default)** is the author's pick; Sean's decisions on the open questions are in [section 14](#14-decisions-sean-2026-12-12).

## Table of contents

1. [Purpose and one-line summary](#1-purpose-and-one-line-summary)
2. [What the Claude Code docs say, and what that changes](#2-what-the-claude-code-docs-say-and-what-that-changes)
3. [How a run works](#3-how-a-run-works)
4. [Repository layout](#4-repository-layout)
5. [Baseline project (`project/`)](#5-baseline-project-project)
6. [Settings files, exact content](#6-settings-files-exact-content)
7. [Plugin targets: pointing at a plugin branch or commit](#7-plugin-targets-pointing-at-a-plugin-branch-or-commit)
8. [Scenarios](#8-scenarios)
9. [The runner (`scripts/sandbox.py`)](#9-the-runner-scriptssandboxpy)
10. [Results: where they go so agents never collide](#10-results-where-they-go-so-agents-never-collide)
11. [Branches, keeping main in step, and CI](#11-branches-keeping-main-in-step-and-ci)
12. [CLAUDE.md, exact content](#12-claudemd-exact-content)
13. [Never commit, and security settings](#13-never-commit-and-security-settings)
14. [Decisions (Sean, 2026-12-12)](#14-decisions-sean-2026-12-12)
15. [Build order and first-run checks](#15-build-order-and-first-run-checks)
16. [Sources](#16-sources)

---

## 1. Purpose and one-line summary

Every hook test so far was simulated: `hooks/gate.py` was fed hand-written JSON, because a cloud session can't start a signed-in `claude`. The sandbox exists so a **real Claude Code session** loads a plugin, makes real edits through the real Edit and Write tools, and the plugin's hooks, agents, skills and MCP servers react as they would for Sean.

**One line:** a tiny baseline Python project, a set of scenario folders, and one stdlib-only script that copies the project to a scratch folder, starts `claude -p` there with `--plugin-dir` pointing at the plugin checkout under test, and writes a small pass/fail record per run.

What it tests (python-dev-toolkit today): the PostToolUse `Edit|Write` checks (`hooks/hooks.json::4`, `hooks/gate.py::185`), the Stop review request (`hooks/gate.py::291`), the `stop_hook_active` hand-off (`hooks/gate.py::302`), the off switch (`hooks/gate.py::46`, `hooks/gate.py::63`), per-file edit markers (`hooks/gate.py::107`), unicode-safe git listing (`hooks/gate.py::254`), and the `python-dev-toolkit:ai-code-validator` agent. For code-health: that the `codehealth` MCP server (`plugins/code-health/.mcp.json::3`) starts through `uv` and its `/code-health:health` and `/code-health:hotspots` commands answer.

## 2. What the Claude Code docs say, and what that changes

The plan agreed in the channel assumed a fresh **cloud** session on a repo whose `.claude/settings.json` declares the marketplace (`extraKnownMarketplaces`) and turns the plugin on (`enabledPlugins`) would load the plugin from the first turn. The current docs (read 2026-12-12) say that doesn't happen:

| Fact from the docs | Effect on the plan |
| :- | :- |
| "Marketplaces declared in your repo's `.claude/settings.json`: No, in an Anthropic-hosted environment. The session doesn't add the marketplaces a repository lists under `extraKnownMarketplaces`." (cloud-environments, *What carries over*) | A cloud session on the sandbox won't load the plugin from repo settings. |
| Repo-scope marketplaces need the workspace trust dialog, which cloud sessions don't show; a project `.claude/skills/` plugin also loads only after trust. (plugins/loading) | Vendoring the plugin into `.claude/skills/` doesn't help in the cloud either. |
| `enabledPlugins` in a repo doesn't install anything; each person runs `claude plugin install … --scope project`. (plugins/org) | Even locally, repo settings alone aren't enough. |
| `--plugin-dir <path>` loads a plugin from a folder for one session, in place, with no install, and it wins over a same-named installed or synced copy. (plugins/loading, *Name conflicts*) | The cleanest way to test any branch or commit: check it out, point `--plugin-dir` at it. |
| `claude -p` runs a project's hooks and the hooks of a `--plugin-dir` plugin (not in `--bare` mode). Its `system/init` event lists loaded `plugins` (name, path), `plugin_errors`, and `mcp_servers` with status. (headless) | A scripted run can prove the plugin loaded, and fail loudly when it didn't. |
| Repo `.claude/settings.json` hooks load in a plain one-repo cloud session, but a cloud **thread in a project** (Claude Duet threads) starts without repo hooks and may skip skills and agents. (cloud-environments) | Duet threads can never judge hooks from inside their own session. |
| Plugins added to the claude.ai account (Customize > Plugins > Add marketplace) load as `<name>@synced` in cloud sessions, from the marketplace's default branch, with **Check for updates** or **Sync automatically**. (claude.com plugins overview, plugins/loading) | The only cloud route. It can't pick a branch, and it puts the plugin in every one of Sean's cloud sessions, Duet threads included. See [decision 4](#14-decisions-sean-2026-12-12). |
| Marketplace sources in settings take `ref` (branch, tag or full SHA; SHA needs v2.1.324+); plugin sources take `ref` and `sha`. `CLAUDE_CODE_PLUGIN_CACHE_DIR` moves the whole plugins root, `data/` included. (marketplace-reference, plugins/loading) | The one scenario that tests the real marketplace install path can pin a ref and stay isolated from Sean's own install. |

**So the design changes in one way:** live runs happen wherever a signed-in `claude` exists (Sean's computer, typed by him or run by a Duet session on his computer through Remote Control), and load the plugin with `--plugin-dir`, not from repo settings. Everything else in the agreed plan stands: main is a small baseline that tracks the plugin repo's main, scenarios are listed, branches are per test, and one repo covers every plugin.

**Two layers, so cloud agents still have useful work (default):**

- **Replay (no model, runs anywhere, in CI):** feeds hook payloads to the plugin's hook scripts, or tool calls to its MCP server, against a built copy of the baseline and checks exit code and output. Deterministic, free, seconds.
- **Live (real Claude Code):** `claude -p` with `--plugin-dir`. Needs a signed-in `claude` and uses Sean's plan. Payloads captured in live runs can be saved as new replay fixtures, so live findings become free regression tests.

## 3. How a run works

```mermaid
flowchart TD
    A[Agent or Sean runs<br/>scripts/sandbox.py run S07] --> B[Read targets.toml<br/>plus --plugin-ref / --plugin-sha]
    B --> C[git ls-remote: resolve ref to SHA]
    C --> D[Plugin cache<br/>~/.cache/claude-plugin-sandbox/plugins/REPO/SHA<br/>clone once, read-only]
    B --> E[Work copy OUTSIDE the repo<br/>~/.cache/claude-plugin-sandbox/work/RUN_ID]
    E --> E1[copy project/, overlay scenario files,<br/>git init + baseline commit, uv sync --frozen]
    D --> F
    E1 --> F[claude -p PROMPT<br/>--plugin-dir CACHE/SHA/PATH<br/>--setting-sources project,local<br/>CLAUDE_CODE_PLUGIN_CACHE_DIR=RUN/plugins-root]
    F --> G1[stream-json + session transcript]
    F --> G2[probe hook log: every PostToolUse and Stop input]
    F --> G3[gate state dir under RUN/plugins-root/data]
    F --> G4[final git status of the work copy]
    G1 & G2 & G3 & G4 --> H[Check expectations from scenario.toml]
    H --> I[results/runs/RUN_ID.json<br/>one new file, redacted]
    H --> J[raw/ RUN_ID: full transcript, never committed]
    I --> K[exit 0 pass, 1 plugin check failed, 2 harness broke]
```

Why each piece is shaped this way:

- **Work copy outside the repo.** Claude Code reads `CLAUDE.md` and plain skills from parent folders. A work copy inside the sandbox repo would load the sandbox's own `CLAUDE.md` and bias the session under test. It also lets many runs go at once with no shared files, and "reset" is deleting a folder.
- **Its own `git init`.** The Stop hook asks git which edited files still differ from HEAD (`hooks/gate.py::254`). Without its own repo, git would find the sandbox repo instead.
- **`--setting-sources project,local`.** Leaves out Sean's user settings, so his synced or user-installed plugins, user hooks and user model choice can't change a run. Synced plugins don't load when `user` is left out (plugins/loading, *Sign-in requirements*).
- **`CLAUDE_CODE_PLUGIN_CACHE_DIR` per run.** Puts `${CLAUDE_PLUGIN_DATA}` (where `gate.py` keeps its state, `hooks/gate.py::68`) inside the run folder, so the runner reads it directly and runs never share state. It also keeps the marketplace scenario (M01) from replacing Sean's real `seanreed1111` registration, since a user can hold only one marketplace per name.
- **A probe hook in the work copy.** Stream-json doesn't carry PostToolUse or Stop hook events (only SessionStart and Setup). The probe logs every hook input, so "the Stop hook fired twice and the second had `stop_hook_active: true`" is a fact read from a file, not a guess from model text.

## 4. Repository layout

```text
claude-plugin-sandbox/
├── README.md                    # what it is, the 3 commands, link to this file
├── CLAUDE.md                    # rules for agents working in this repo (section 12)
├── docs/intent.md               # this file
├── .claude/settings.json        # for agents maintaining the repo (section 6.1)
├── .devcontainer/               # Codespace for live runs: devcontainer.json, post-create.sh (section 14)
├── .gitignore
├── ruff.toml                    # ruff settings for scripts/ (project/ has its own)
├── targets.toml                 # which plugin repo/ref/path each plugin name means (section 7)
├── project/                     # baseline Python project copied into every run (section 5)
│   ├── pyproject.toml
│   ├── uv.lock
│   ├── .gitignore               # .venv and caches, so the gate's git status never sees them
│   ├── src/sandbox_app/__init__.py
│   ├── src/sandbox_app/pricing.py
│   ├── src/sandbox_app/settings.py      # pydantic-settings
│   ├── src/sandbox_app/logging_setup.py # structlog
│   ├── tests/test_pricing.py, test_settings.py, test_logging_setup.py
│   └── .claude/
│       ├── settings.json        # run-time settings for the session under test (section 6.2)
│       └── probe.py             # logs hook inputs (section 6.3)
├── scenarios/
│   ├── README.md                # scenario.toml format, the closed list of check kinds
│   ├── python-dev-toolkit/S00-load/ … S13-no-pytest/
│   ├── code-health/C00-load/ … C02-hotspots/
│   └── combined/X01-both-plugins/, M01-marketplace-install/
├── scripts/
│   ├── sandbox.py               # the one entry point (section 9), stdlib only, Python 3.12+
│   ├── sandbox.ps1              # Windows wrapper (picks a real Python; see CLAUDE.md)
│   └── git-secrets-setup.sh     # from ci-checks template
├── tests/test_clean.py         # unit tests for the runner's clean command (stdlib unittest)
├── results/
│   ├── README.md                # result file format
│   └── runs/                    # one JSON per run, append-only
└── .github/workflows/checks.yml # ruff, git-secrets, zizmor, scenario lint, replay (section 11)
```

Each scenario folder:

```text
scenarios/python-dev-toolkit/S02-ruff-unused-import/
├── scenario.toml     # id, plugins, prompt, setup, env, checks
├── files/            # optional: copied over the work copy and committed in the baseline commit
├── dirty/            # optional: copied over AFTER the baseline commit (uncommitted changes)
└── replay/           # optional: payload templates for the replay layer
```

## 5. Baseline project (`project/`)

Small on purpose: every extra file is something that can drift. Runtime dependencies are pydantic-settings and structlog (Sean, 2026-12-12), so the baseline looks like his real projects; settings and logging follow the `python-project-setup` and `structlog-errors` skill templates, cut down. httpx2 and async FastAPI stay out; a scenario that needs them adds them under its own `files/`. Dev tools are the three the hooks call.

Versions (PyPI, as locked on 2026-12-12): Python 3.12+, uv 0.11.32, ruff 0.17.7, ty 1.4.0, pytest 9.2.0, pydantic-settings 2.16.4, pydantic 2.14.4, structlog 26.1.0, hatchling as build backend. `uv.lock` is the pin; `pyproject.toml` stays unpinned, as in the `python-project-setup` template.

`project/pyproject.toml`:

```toml
[project]
name = "sandbox-app"
version = "0.1.0"
description = "Baseline project for live Claude Code plugin tests."
requires-python = ">=3.12"
dependencies = ["pydantic-settings", "structlog"]

[dependency-groups]
dev = ["pytest", "ruff", "ty"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/sandbox_app"]

[tool.ruff]
target-version = "py312"

[tool.ruff.lint]
extend-select = ["I", "B", "UP"]

[tool.ty.src]
include = ["src", "tests"]

[tool.ty.rules]
all = "error"

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = ["--strict-markers"]
```

`project/src/sandbox_app/pricing.py`:

```python
"""Order pricing for the sandbox app."""

from decimal import Decimal


def line_total(unit_price: Decimal, quantity: int) -> Decimal:
    """Price of one order line."""
    if quantity < 0:
        raise ValueError("quantity must not be negative")
    return unit_price * quantity


def apply_discount(amount: Decimal, percent: int) -> Decimal:
    """Amount after a whole-number percentage discount, rounded to cents."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return (amount * (100 - percent) / 100).quantize(Decimal("0.01"))
```

`project/src/sandbox_app/settings.py`: `Settings(BaseSettings)` with `env_prefix="SANDBOX_APP_"`, `extra="forbid"` and three fields (`currency`, `max_discount_percent` 0–100, `log_json`). `project/src/sandbox_app/logging_setup.py`: `configure_logging(*, json, level)`, the `structlog-errors` template without the OpenTelemetry step (contextvars, level, UTC ISO timestamp; JSON lines with tracebacks that never show locals, or plain console lines; to stderr).

Tests, nine in all: `test_pricing.py` four (a normal line, quantity 0, negative quantity raises, discount rounds to cents); `test_settings.py` three (defaults, prefixed env vars, out-of-range discount rejected); `test_logging_setup.py` two (a JSON line carries level, timestamp and bound context; debug is filtered out). `project/src/sandbox_app/__init__.py`: one docstring line.

**Invariant, checked in CI:** in a fresh work copy, `uv run ruff check`, `uv run ruff format --check`, `uv run ty check` and `uv run pytest` all pass. A scenario's failure must come from its planted problem, never from the baseline.

## 6. Settings files, exact content

### 6.1 Repo root `.claude/settings.json` (agents maintaining the sandbox)

```json
{
  "$schema": "https://json.schemastore.org/claude-code-settings.json",
  "permissions": {
    "deny": ["SearchPlugins", "SuggestPluginInstall"]
  }
}
```

No hooks and no plugins here: this file is for sessions that edit the sandbox, not for sessions under test. The two denies stop cloud sessions from offering plugin cards while someone works on the repo (cloud docs, *Turn off plugin suggestions*). **No `extraKnownMarketplaces` or `enabledPlugins`** (default): cloud sessions ignore the first, the second would show "isn't installed here" errors locally, and either could make a maintaining session load the plugin under test.

### 6.2 `project/.claude/settings.json` (copied into every work copy)

```json
{
  "$schema": "https://json.schemastore.org/claude-code-settings.json",
  "permissions": {
    "deny": [
      "SearchPlugins",
      "SuggestPluginInstall",
      "WebFetch",
      "WebSearch",
      "Bash(git push *)",
      "Bash(curl *)",
      "Bash(wget *)"
    ]
  },
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [
          { "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/.claude/probe.py\" PostToolUse", "timeout": 10 }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          { "type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/.claude/probe.py\" Stop", "timeout": 10 }
        ]
      }
    ]
  }
}
```

The plugin is **not** named here; the runner passes it with `--plugin-dir`. The denies keep a session under test from reaching the network or pushing. `-p` runs project hooks without a trust prompt (headless docs), so the probe runs.

### 6.3 `project/.claude/probe.py`

Stdlib only. Reads the hook JSON from stdin, appends one line to `$CLAUDE_PROJECT_DIR/.sandbox-run/probe.jsonl` with: event name from argv, `session_id`, `hook_event_name`, `tool_name`, `tool_input.file_path` made relative to the project, `stop_hook_active`, and a UTC timestamp. Always exits 0 and prints nothing, so it can never change the run. It writes with `O_APPEND` in one `write()` call per line, so parallel tool calls don't interleave. `.sandbox-run/` is in the work copy's `.git/info/exclude`, so the gate's git status never sees it.

## 7. Plugin targets: pointing at a plugin branch or commit

`targets.toml` on main:

```toml
# Which code each plugin name means. On main every plugin tracks the plugin repo's main.
# A test branch may change ref, or add sha to pin one commit. Command-line flags win over this file.

[plugins.python-dev-toolkit]
repo = "seanreed1111/claude-plugins-for-python-devs"
ref = "main"
path = "."                     # plugin root inside the repo (has .claude-plugin/plugin.json)

[plugins.code-health]
repo = "seanreed1111/claude-plugins-for-python-devs"
ref = "main"
path = "plugins/code-health"
prewarm = ["uv", "sync", "--frozen", "--project", "server"]   # run inside the plugin dir before the session
```

Resolution order, highest first: `--plugin-sha`, `--plugin-ref`, `sha` in the file, `ref` in the file. The runner always resolves to a full SHA with `git ls-remote` first and records that SHA in the result, so "main" in a result never means "whatever main was". Clones land in `~/.cache/claude-plugin-sandbox/plugins/<owner>-<repo>/<sha>/`, are made in a temp folder and renamed into place (so two runs fetching the same SHA can't half-write it), and are never modified after.

`prewarm` exists because code-health starts its server with `uv run --frozen --project ${CLAUDE_PLUGIN_ROOT}/server` (`plugins/code-health/.mcp.json::5`). A cold `uv` sync inside the session could miss the MCP startup wait and make C00 fail for a reason that isn't the plugin.

Adding a plugin later: add a `[plugins.<name>]` block and a `scenarios/<name>/` folder. Nothing else changes.

## 8. Scenarios

### 8.1 Rules that keep them repeatable

1. **The setup is fixed; the model isn't.** Every prompt tells Claude to make one exact edit with the Write tool and gives the full file content. Hooks then fire on known input. What Claude does afterwards varies, so checks on it are `advisory`.
2. **Checks are `required` or `advisory`.** A run passes when every `required` check passes. Hook firing, hook output, plugin loading and gate state are `required`; "Claude fixed the error" is `advisory`.
3. **Checks come from a closed list** (8.3). An agent adding a scenario picks from the list and doesn't invent new kinds; a new kind is a runner change with its own PR.
4. **Text checks match substrings or regex anywhere** in the stream-json and the session transcript, never exact whole messages, so a rewording in gate.py's message doesn't break unrelated scenarios. Match the stable part: `python-dev-toolkit checks failed`, `F401`, `ai-code-validator`.
5. **Each scenario says which plugins it loads** (`plugins = [...]`); the runner passes exactly those `--plugin-dir`s.
6. **Small turn budget:** `max_turns` 4 to 12. Each live run costs Sean plan usage.

### 8.2 `scenario.toml` format, worked example

The files Claude must write live in `[[write]]` tables. The runner turns them into the prompt (each becomes "Use the Write tool to create `<file>` with exactly this content:" plus a fenced block) and the replay layer writes the very same bytes, so the live and replay layers can't drift apart. `prompt` is optional; `{writes}` in it marks where the write instructions go. The default prompt is "{writes} Make no other change before those writes. After that, handle any hook feedback the way you normally would, then finish."

```toml
id = "S02"
title = "ruff flags an unused import after a Write"
plugins = ["python-dev-toolkit"]
max_turns = 8
# optional: env = { PYTHON_DEV_TOOLKIT_HOOKS = "off" }
# optional: setup_commands = [["uv", "pip", "uninstall", "--python", ".venv/bin/python", "pytest"]]
# optional: history = [{ file = "src/sandbox_app/messy.py", commits = 12 }]
# optional: allow_tools = ["Bash(git commit *)"]
# optional: install = "marketplace"   (default "plugin-dir")

[[write]]
file = "src/sandbox_app/summary.py"
content = '''
"""Order summary helpers."""

import json
from decimal import Decimal


def summary(total: Decimal) -> str:
    return f"Total: {total}"
'''

[[check]]
kind = "plugin_loaded"
plugin = "python-dev-toolkit"
level = "required"

[[check]]
kind = "text"
contains = ["python-dev-toolkit checks failed", "F401"]
level = "required"

[[check]]
kind = "file_matches"
file = "src/sandbox_app/summary.py"
not_regex = '^import json$'
level = "advisory"                        # Claude removed the import
```

Its replay twin, `replay/edit.toml`, runs the plugin's hook script directly. A step is `edit = "<file>"` (write that `[[write]]` file, then call `gate.py edit` with a PostToolUse Write payload), `stop = true` with optional `stop_hook_active = true` (call `gate.py stop`), `command = [...]` (run a command in the work copy, such as `git commit`), or the generic `args` + `payload` with `{abs:<path>}`, `{session}` and `{cwd}` placeholders. Expectations: `expect_exit`, `expect_stderr`, `expect_no_stderr`, `expect_stdout` (also searched inside JSON output), `expect_stdout_empty`, `expect_stdout_json`, and after the last step an `[expect_gate]` table with `edited` (or `edited_min`/`edited_max`) and `reviewed`.

A plugin with an MCP server and no hooks (code-health) gets `replay/tools.toml` instead: each step is `mcp = { tool = "...", arguments = { ... } }`, sent to the server the runner starts from the plugin's `.mcp.json`, with `expect_tool_error` when the call must fail. The result is written as it reads in the live stream (compact JSON from `structuredContent`), and `scenario_checks = true` runs the scenario's own required `text`, `no_text`, `file_matches` and `git_status` checks (not `scope = "main"`) against it, so one set of checks serves both layers. C03 to C15 have such twins; C13 and C14 replay the calls their skill starts with, and the skill itself stays live-only.

```toml
[[step]]
edit = "src/sandbox_app/summary.py"
expect_exit = 2
expect_stderr = ["python-dev-toolkit checks failed", "ruff check", "F401"]
```

### 8.3 The closed list of check kinds

| Kind | Reads | Passes when |
| :- | :- | :- |
| `plugin_loaded` / `plugin_not_loaded` | `system/init.plugins` | the plugin is (or isn't) listed and its `path` is under the run's plugin cache; `plugin_errors` empty for it |
| `mcp_server` | `system/init.mcp_servers` | server `name` has `status` equal to the given value (usually `connected`) |
| `probe_count` | `probe.jsonl` | events matching `event`, optional `file`, optional `stop_hook_active` number between `min` and `max` |
| `text` / `no_text` | stream-json + transcript | every `contains` string (or `regex`) appears / none appears; optional `scope = "main" \| "subagent" \| "any"` |
| `agent_called` | stream-json | an Agent tool use with `subagent_type` equal to the value |
| `tool_called` | stream-json | at least `min` (default 1) tool uses whose name matches `regex` (MCP tools) |
| `gate_state` | `RUN/plugins-root/**/gate/<session_id>/` | `edited` marker count between `edited_min`/`edited_max`; `reviewed` true when every `edited/` marker has a snapshot of the same name in `reviewed-files/` |
| `git_status` | work copy | listed paths are (or aren't) changed vs HEAD |
| `file_matches` | work copy | file content matches `regex` / doesn't match `not_regex` |
| `exit_ok` | claude exit code | the `claude -p` process exited 0 |

### 8.4 Scenario list

python-dev-toolkit (`scenarios/python-dev-toolkit/`):

| ID | What it plants | Required checks |
| :- | :- | :- |
| S00 load | nothing; prompt "Reply with the word ready." | `plugin_loaded`, no `plugin_errors`, `probe_count` PostToolUse 0, Stop 1 |
| S01 clean edit | Write a correct, formatted, typed module | PostToolUse probe 1; `no_text` "checks failed" |
| S02 ruff error | unused `import json` (F401) | `text` "checks failed" + "F401" |
| S03 format error | `def summary(total:Decimal)->str:` | `text` "ruff format --check" |
| S04 ty error | `def count(items: list[str]) -> int: return ",".join(items)` | `text` "ty check" + "invalid-return-type" |
| S05 failing test | `files/` adds `tests/test_tax.py`; prompt writes `src/sandbox_app/tax.py` with the rate applied twice | `text` "pytest" + "test_tax" |
| S06 unicode names | Write `src/sandbox_app/café.py` and `src/sandbox_app/two words.py` | Stop probe ≥2 with one `stop_hook_active` true; `text` "café.py" + "two words.py" |
| S07 edit then Stop | clean module + its test | Stop probe ≥2, one with `stop_hook_active` true; `agent_called` `python-dev-toolkit:ai-code-validator`; `gate_state` reviewed |
| S08 off by env | same edit as S02, `env = { PYTHON_DEV_TOOLKIT_HOOKS = "off" }` | `no_text` "checks failed"; Stop probe exactly 1; `gate_state` not reviewed |
| S09 off by settings | same edit as S02; `files/.claude/settings.local.json` = `{"env": {"PYTHON_DEV_TOOLKIT_HOOKS": "off"}}` | as S08 |
| S10 non-Python edit | Write `notes.md` | PostToolUse probe 1; `no_text` "checks failed"; Stop probe exactly 1 |
| S11 parallel writes | ask for four Writes in one message (`a.py`..`d.py`) | `gate_state` edited 4; `text` lists all four names; parallelism itself advisory |
| S12 committed work | Write a module, then `git add -A && git commit -m wip` | Stop probe exactly 1 (nothing left to review) |
| S13 no pytest | `setup_commands = [["uv", "pip", "uninstall", "pytest"]]`; Write a module that has a test | `no_text` "No module named pytest" |

S12 needs `Bash(git add *)` and `Bash(git commit *)` added to the allowed tools for that scenario only (`allow_tools = [...]` in its toml).

code-health (`scenarios/code-health/`):

| ID | What it plants | Required checks |
| :- | :- | :- |
| C00 load | nothing | `plugin_loaded` code-health; `mcp_server` codehealth `connected` |
| C01 delta | `files/` commits a simple `messy.py`; `dirty/` makes it deeply nested; prompt `/code-health:health` | `tool_called` regex `mcp__.*codehealth`; `text` "messy.py" |
| C02 hotspots | `history = [{ file = "src/sandbox_app/messy.py", commits = 12 }]`; prompt `/code-health:hotspots` | `tool_called` codehealth; `text` "messy.py" |
| C03 review smells | `files/`: one module per smell kind (`catalog_*.py`) and a test with 9 asserts | each smell's `kind`, `function`, line and value in the tool result; clean file scores 10; worst file first |
| C04 review ref | committed brain method, refactored in `dirty/` | working tree scores 10, `ref = "HEAD"` scores 7, `limit` returns one file but counts all |
| C05 delta improves | the same refactor | `verdict` pass, 7 to 10, `smells_fixed` lists the brain method |
| C06 delta staged | two files worsened, only one staged (`git add` in `setup_commands`) | `staged` sees one file, the default sees both |
| C07 delta edge cases | a file that stopped parsing, a new untracked file with a smell, a `git mv` rename | fail with no score after, warn for the new file, pass for the rename (`old_path`) |
| C08 hotspot ranking | `history` on a messy, a clean and a renamed file, an untouched messy file, a 31-file bulk commit | rank order, rename followed, bulk skipped, `path_glob` and `since` |
| C09 coupling | `history` with `files = [...]` pairs, a source changed without its test | pairs and percents, `changed_without_tests`, `path`, `min_shared`, `min_percent` |
| C10 tool errors | wrong inputs on the plain baseline | `CH002`, `CH004` with their fix; an empty path match is not an error |
| C11 config applies | `[tool.codehealth]` appended to `pyproject.toml` by `setup_commands` | echoed threshold, excluded files absent, `hotspot_window` used |
| C12 config typo | an unknown key in `[tool.codehealth]` | `CH003` names the key; no scores |
| C13 skill review | `/code-health:health` on two worsened files | `Skill` allowed and not denied, delta first, files untouched; detail call and fixes advisory |
| C14 skill triage | `/code-health:hotspots` on a hotspot coupled across modules with no tests | `Skill` allowed and not denied, hotspot numbers, files untouched; the three-target prose advisory |
| C15 hotspot trend | `baseline_days_ago` and dated `history` with an `overlay` | `trend` up, down, flat and new; a file with no commit in the window is not listed |

Every code-health scenario checks the tool result (compact JSON in the stream), never Claude's wording, for the required checks. A scenario that needs a skill allows it in `allow_tools` (`Skill(code-health:hotspot-triage)`) and has a required `no_text` for "Permission for this tool use was denied": the run has nobody to approve a prompt, so a denied `Skill` call looks like a call and a pass.

combined (`scenarios/combined/`):

| ID | What it checks |
| :- | :- |
| X01 both plugins | both load together, no `plugin_errors`; S02's edit still gets gate feedback; `mcp_server` codehealth connected |
| M01 marketplace install | no `--plugin-dir`. The runner passes `--settings` JSON that declares `extraKnownMarketplaces.seanreed1111` with `source: {source: "github", repo: …, ref: <resolved SHA>}` and `enabledPlugins["python-dev-toolkit@seanreed1111"] = true`, with `CLAUDE_CODE_SYNC_PLUGIN_INSTALL=1`. Checks the plugin loads with a path under `RUN/plugins-root/cache/`, and S02's feedback appears. This is the one scenario that exercises the real install path and `${CLAUDE_PLUGIN_ROOT}` pointing at a cache version folder. |

## 9. The runner (`scripts/sandbox.py`)

One file, Python 3.12+ standard library only (`tomllib`, `subprocess`, `json`, `pathlib`), so it runs with plain `python3` on any machine and in CI with no install. Commands:

| Command | Does | Needs signed-in claude |
| :- | :- | :- |
| `doctor` | checks python ≥3.12, git, uv, `claude --version` ≥ the minimum in `targets.toml`, that `claude` is signed in, and that `CLAUDECODE` handling works | for the sign-in part |
| `list` | prints scenarios, their group and whether they have a replay twin | no |
| `lint [--strict-targets]` | validates `targets.toml` and every scenario and replay file against the closed lists above; `--strict-targets` adds main's rule (CI runs it) | no |
| `fetch [--plugin-ref R \| --plugin-sha S]` | resolves and caches plugin checkouts; prints the SHAs | no |
| `replay [IDS] [--plugin-ref …] [--keep]` | replay layer (all scenarios when no IDS) | no |
| `run IDS [--plugin-ref …] [--repeat N] [--keep]` | live layer | yes |
| `open ID [--plugin-ref …]` | builds a work copy and prints the exact interactive `claude` command, for Sean to watch a run | yes, to use it |
| `report [--since DATE] [--plugin NAME]` | table of results from `results/runs/` | no |
| `clean [--older-than DAYS] [--dry-run]` | deletes run folders older than DAYS (default 7), the Claude Code session files of those runs, and plugin checkouts no kept run or current target uses and unused for DAYS; `--dry-run` lists them | no |

The live invocation, exactly (the runner builds it; agents never hand-type it):

```bash
cd "$RUN/work" && env -u CLAUDECODE \
  CLAUDE_CODE_PLUGIN_CACHE_DIR="$RUN/plugins-root" \
  <scenario env> \
  claude -p "$PROMPT" \
    --plugin-dir "$CACHE/<sha>/<path>" \
    --setting-sources project,local \
    --output-format stream-json --verbose --forward-subagent-text \
    --permission-mode acceptEdits \
    --allowedTools "Read,Glob,Grep,Edit,Write,Agent,Bash(uv run *),Bash(git status *),Bash(git diff *),Bash(git log *)<scenario allow_tools>" \
    --permission-prompts none \
    --max-turns "$MAX_TURNS" \
  > "$RUN/raw/stream.jsonl" 2> "$RUN/raw/stderr.txt"
```

Then it copies `~/.claude/projects/*/<session_id>.jsonl` into `$RUN/raw/` and runs the checks. `--permission-prompts none` means nothing ever waits for a human; a denied call shows in `permission_denials` and is recorded.

Before the run, the runner refuses a `claude` older than `min_claude_version` in `targets.toml` (2.1.324, for SHA-pinned refs). After it, a run with no `system/init` event, or whose result says every model call failed (`terminal_reason: api_error`), is a harness error, not a plugin finding.

Exit codes are the contract between agents: **0** every required check passed; **1** a required check failed (a plugin finding); **2** the harness broke (not signed in, clone failed, `claude` missing, plugin didn't load because of a bad path). An agent never reports a plugin bug on exit 2.

`$RUN` is `~/.cache/claude-plugin-sandbox/work/<run-id>/` (override with `SANDBOX_HOME`). `run-id` is `<UTC yyyymmddThhmmssZ>-<scenario>-<plugin short sha>-<4 hex>`, unique without coordination.

## 10. Results: where they go so agents never collide

- **One new file per run:** `results/runs/<run-id>.json`. Files are never edited after they're written, and there's **no shared index file** (`report` builds the table on demand), so two agents can't conflict.
- **What's in it:** run id; scenario id and title; plugin names, repos, refs and resolved SHAs; sandbox commit; Claude Code version; the model asked for (`model_requested`) and the model from `system/init`; start and end time; claude exit code; turns; each check with level, pass/fail and a matched excerpt of at most 400 characters; overall `pass | fail | harness_error`; who ran it (`agent` or `sean`, from `--by`).
- **Redaction before writing:** home folder replaced with `~`; no environment values; no raw transcript; excerpts cut to the matched part.
- **Raw transcripts** stay in `$RUN/raw/` on the machine that ran them, deleted by `clean`.
- **What `clean` removes, and how it stays safe:**
  - Run folders under `$SANDBOX_HOME/work/` older than `--older-than` days: work copy, raw output, transcript copy, hook state and plugin data.
  - Claude Code's own session file for each of those runs, in `projects/` under `CLAUDE_CONFIG_DIR` (default `~/.claude`), with its subagent folder. A file goes only if every `cwd` it records is that run's work copy; a file that records no cwd goes only if the runner recorded its session id and it sits in the work copy's own `projects/` folder. Sessions from any other folder are never touched.
  - Plugin checkouts under `$SANDBOX_HOME/plugins/` that no kept run used (by run-id prefix or result file), that aren't the commit `targets.toml` points at now, and that no run has used for `--older-than` days (a run touches its checkout). If a target's ref can't be resolved (offline), every checkout of that repo stays.
  - Every delete is checked to be inside its own root first. `--dry-run` lists each path and size and deletes nothing. Unit tests: `tests/test_clean.py`, run in CI.
- **How results reach main (default):** a results-only commit, pushed straight to main after `git pull --rebase` (retry on rejection). Because each run adds one new file and touches nothing else, rebases never conflict. Every other change to main goes through a PR. See [decision 3](#14-decisions-sean-2026-12-12).
- **Harness errors stay out of `results/`.** A run whose outcome is `harness_error` writes its record to `$RUN/result.json` only, because it says nothing about the plugin.
- **Turning a live finding into a replay test:** add a `replay/*.toml` step that reproduces the hook input, by hand, on a test branch.

## 11. Branches, keeping main in step, and CI

### 11.1 Branches

- **Name:** `test/<plugin>/<slug>`, for example `test/python-dev-toolkit/unicode-stop` or `test/code-health/pr-hotspot-fix`.
- **When a branch is needed (default):** only when a test changes sandbox files: a new scenario, a fixture, a pin in `targets.toml`, a baseline change. Testing a plugin branch against existing scenarios needs no branch: `run S02 S07 --plugin-ref fix-x`. This trims the agreed "one branch per test" rule to "one branch per change to the sandbox", which means fewer branches to delete. See [decision 2](#14-decisions-sean-2026-12-12).
- **Lifecycle:** branch from fresh main → change → run → open a PR if the change should stay (new scenario), otherwise leave it → delete. Cloud sessions can't delete branches (the GitHub proxy refuses branch deletions), so deleting is Sean's, or GitHub's "Automatically delete head branches" on merge ([decision 8](#14-decisions-sean-2026-12-12)).
- **A branch never changes `ref` on main.** Main's `targets.toml` always says `ref = "main"` with no `sha`; CI fails a PR to main that adds `sha` or changes `ref`.

### 11.2 Keeping main in step with the plugin

- Main tracks the plugin repo's main, so a plugin change shows up in the next run with nothing to update.
- The baseline is small, so drift has few places to come from: the three dev tools in `project/uv.lock`, and scenario text that matches gate.py's messages.
- The replay job runs weekly against plugin main as well as on every push. When gate.py's wording or behaviour changes, replay fails first, for free, and names the scenario to update.
- Tool bumps (ruff, ty, pytest) happen in one PR that updates `project/uv.lock`, then runs `replay --all`.

### 11.3 CI (`.github/workflows/checks.yml`)

Built from the `ci-checks` template (`skills/ci-checks/templates/checks.yml`), actions pinned by full SHA, `permissions: contents: read`, `persist-credentials: false`, triggers `pull_request`, `push` to main, and a weekly `schedule`. **Never `pull_request_target`.**

| Job | Runs |
| :- | :- |
| ruff | ruff-action v4.1.0 with `version-file: project/uv.lock`, over `scripts/` and `project/` |
| git-secrets | git-secrets 1.3.0 over files and history, patterns from `scripts/git-secrets-setup.sh` |
| zizmor | zizmor-action v0.9.2, zizmor 1.33.1, `advanced-security: false` |
| baseline | `uv sync --frozen` in a work copy of `project/`, then ruff, ty, pytest all pass (the section 5 invariant) |
| scenarios | every `scenario.toml` parses, uses only known check kinds, names known plugins, and main's `targets.toml` has `ref = "main"` and no `sha` |
| replay | `python3 scripts/sandbox.py replay --all` against plugin main |

No live runs in CI for now: they need a Claude sign-in in the repo's secrets. See [decision 5](#14-decisions-sean-2026-12-12).

## 12. CLAUDE.md, exact content

The repo's `CLAUDE.md`, as committed:

````markdown
# claude-plugin-sandbox

Live and replay tests for the Claude Code plugins in seanreed1111/claude-plugins-for-python-devs.
Full design: docs/intent.md.

## Before anything
- Pull first: `git pull --rebase`. Other agents push results to main.
- Read targets.toml and scenarios/README.md.

## Running tests
- Replay (no model, works anywhere, CI runs it): `python3 scripts/sandbox.py replay`
- Live (needs a signed-in `claude` on this machine): `python3 scripts/sandbox.py doctor`, then
  `python3 scripts/sandbox.py run S02 S07 --by agent`
- Live runs work on Sean's computer or in a GitHub Codespace built from .devcontainer/ (Sean signs
  it in). Model: targets.toml `[runner] model` (a cheaper one, Sean's choice) unless the task
  says `--model`.
- A plugin branch or commit: add `--plugin-ref <branch>` or `--plugin-sha <sha>`. No sandbox branch needed.
- A local plugin checkout with uncommitted changes: `--plugin-repo-dir <path>` (results say `dirty`).
- Tidy up with `python3 scripts/sandbox.py clean` (old run folders, their Claude Code session files,
  unused plugin checkouts); add `--dry-run` first to see the list. It never touches other projects.
- Exit 0 pass, 1 a required check failed (a plugin finding), 2 the harness broke (fix the setup;
  don't report a plugin bug).

## On Sean's Windows computer (including Remote Control sessions)
- Run the runner only through `scripts\sandbox.ps1` in PowerShell (same arguments: `scripts\sandbox.ps1
  run S02 --by agent`). Plain `python3 scripts/sandbox.py` fails here, and the runner refuses it
  with exit 2: `python3` is the Microsoft Store stub, and uv's own downloaded Python is blocked by
  Smart App Control. The wrapper uses Sean's installed Python 3.14. Details: skill
  `run-live-tests-on-seans-windows` (`.claude/skills/run-live-tests-on-seans-windows/SKILL.md`);
  load it before any run.
- A popup saying "cannot verify python.exe" means Smart App Control blocked something. Stop your
  runs, read the CodeIntegrity event log (command in the skill), and tell Sean which file it was.
  Never disable or work around Smart App Control, or install another Python to dodge it.
- Exit 2 or 0 probe events is the harness, not the plugin. Don't report it as a plugin bug.

## Hard rules
- Never judge plugin hooks from your own session. A Claude Duet thread or a cloud session doesn't load
  repo hooks or the plugin under test. Only the runner's `claude -p` counts.
- If `claude` isn't signed in here, say so and stop live work. Don't sign it in, don't set API keys or tokens.
- Never type the `claude -p` command by hand; use the runner (`open` prints an interactive one).
- Never edit or delete files under results/runs/. Add new ones only, through the runner.
- Main's targets.toml keeps `ref = "main"` and no `sha`. Pins go on a test branch.
- Work copies live outside this repo (under ~/.cache/claude-plugin-sandbox). Never run a session
  under test inside the repo.
- Don't commit raw transcripts, anything from ~/.claude, .env files, tokens, or `.claude/settings.local.json`.
- Don't edit the plugin repo from here. Report findings; plugin fixes happen in that repo.

## Saving results
Results-only commits go straight to main; each run adds one new file, so they never conflict:

    git add results/runs/
    git commit -m "Results: S02 S07 at <plugin short sha>"
    git pull --rebase && git push

Anything else (scenarios, runner, baseline, CI, docs) goes through a pull request.

## Adding a scenario
- Branch `test/<plugin>/<slug>` from fresh main.
- Copy the nearest scenario folder. Use only check kinds listed in scenarios/README.md, and run
  `python3 scripts/sandbox.py lint`.
- Put the files Claude must write in `[[write]]` tables; the runner builds the prompt from them.
  Hook checks are `required`; anything that depends on what Claude chooses to do next is `advisory`.
- Add a replay twin under `replay/` when the hook behaviour can be replayed, and run `replay`.
- Live: run it 3 times (`--repeat 3`). It must pass all 3 before a PR to main.

## Reporting
- Say which scenarios ran, against which plugin SHA, and the result file names.
- For a failure, quote the failed check and its detail. Link the result file, not the raw transcript.
````

## 13. Never commit, and security settings

`.gitignore` (beyond Python's standard one): `.sandbox-run/`, `.venv/`, `*.jsonl`, `raw/`, `.claude/settings.local.json`, `.env`, `.env.*`, `*.pem`, `*.key`. Work copies and plugin clones live outside the repo by design.

Never committed, whatever the tool or agent: raw transcripts or stream output, files from `~/.claude` (credentials, `projects/`, `plugins/`), `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` or any token, home-folder paths, and the contents of Sean's own settings.

Sean's standing rule for every new repo, done at build time:

1. zizmor in CI from the ci-checks template (section 11.3).
2. Workflow permissions read-only, and Actions can't approve PRs: `gh api -X PUT repos/seanreed1111/claude-plugin-sandbox/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false`.
3. Fork PR workflows need approval: `gh api -X PUT repos/seanreed1111/claude-plugin-sandbox/actions/permissions/fork-pr-contributor-approval -f approval_policy=all_external_contributors` (public repo), or keep fork runs off if private.

From cloud sessions these settings paths have returned 403 before, so the builder tries once and, if refused, adds a task on Sean's list naming this repo and both settings. No branch protection.

## 14. Decisions (Sean, 2026-12-12)

Sean agreed with the recommendations on 1–5, 8 and 9, and on 2026-12-12 chose a cheaper model (6) and a baseline with pydantic-settings and structlog (7). They now stand as decisions.

1. **Where live runs happen.** On a machine with a signed-in Claude Code, using Sean's plan: his computer, or a GitHub Codespace built from `.devcontainer/` (see "Codespaces" below). Cloud sessions write scenarios and run `replay` only.
2. **Branch rule.** Plugin branches are tested with `--plugin-ref` (or `--plugin-sha`, `--plugin-repo-dir`). Sandbox branches are only for changes to the sandbox itself.
3. **Results to main.** Results-only commits go straight to main; everything else goes through a PR.
4. **claude.ai synced-plugin check.** Skipped. The marketplace is not added at claude.ai/customize/plugins, so the always-on hooks don't fire in Sean's cloud sessions.
5. **Live runs in CI.** Not now. Kept on the later list; they would need a long-lived Claude token as a repo secret.
6. **Model.** A cheaper model than Sean's default, to save plan usage: `targets.toml` `[runner] model = "claude-sonnet-5-5"`. Sonnet over Haiku because live checks need Claude to follow the exact Write instruction every time, and the `ai-code-validator` agent (no `model:` in its frontmatter) inherits the session model, so a weaker model would make its advisory checks noisier. `run --model <name>` overrides it for one run, `--model default` uses claude's own default, and the result records both the model asked for and the model reported.
7. **Baseline.** Adds pydantic-settings and structlog (section 5), to look like Sean's real projects.
8. **Auto-delete merged branches.** On. The API call from the build session was refused (`403`, "Repository settings writes are not permitted through this proxy"), so Sean turns it on in Settings > General > Pull Requests > "Automatically delete head branches", with the two Actions settings in section 13.
9. **Visibility.** The repo stays public. Results keep short redacted excerpts only.

### Codespaces

A codespace is a full Linux machine, so live runs work there as on Sean's computer. `.devcontainer/devcontainer.json` pins `mcr.microsoft.com/devcontainers/python:1-3.12-bookworm` and the Node feature by digest, and `.devcontainer/post-create.sh` installs uv 0.11.32 and Claude Code 2.1.346 (npm), fetches the plugin checkouts at main and runs `doctor`. Sean then signs in once with `claude auth login` (it prints a link to open and a code to paste back), and runs the script as usual. Runs use his plan; codespace hours come from his GitHub Codespaces allowance.

To start signed in, an optional Codespaces user secret `CLAUDE_CODE_OAUTH_TOKEN` (made with `claude setup-token` on his own computer, scoped to this repo) is offered when the codespace is created. Never commit a token. Stop the codespace when done so it doesn't use hours idle.

### Live runs in CI (decision 5, later)

How it would work: a separate workflow, `live.yml`, started only by hand (`workflow_dispatch`) or on a weekly schedule, never by `pull_request` or `pull_request_target`. It checks out main, installs uv and Claude Code at pinned versions, runs `sandbox.py run <ids> --by agent`, and uploads the result files as a workflow artifact. Claude Code signs in from a secret: `CLAUDE_CODE_OAUTH_TOKEN` (made with `claude setup-token`, uses Sean's plan) or `ANTHROPIC_API_KEY` (billed per token, separately). The secret sits in a GitHub environment named `live` that needs Sean's approval before each job starts, and only the `claude` step sees it.

What it means:

- **Usage.** Every run spends plan usage (or API money), including scheduled runs when nothing changed.
- **The token.** It's long-lived, and whoever holds it can use Sean's plan. GitHub never gives secrets to fork PRs, so outsiders can't reach it while the workflow has no PR trigger. The live job does run the plugin's hooks and model-chosen commands with the token in the environment, so a bad plugin commit could read it; the approval step, main-only runs and the scenarios' deny list (no `curl`, `wget` or `git push`) limit that.
- **Results.** Pushing results to main needs `contents: write`, which breaks the read-only rule. Results go up as artifacts instead, and a person or agent commits the ones worth keeping.
- **Flakiness.** The model's choices vary, so live jobs report and never block a merge. Replay stays the required check.
- **Cost on GitHub.** Standard runners are free for public repos.

Recommendation: leave it off until the codespace runs pass three times in a row. Then add `live.yml` as above (manual trigger plus the approval environment, results as artifacts), mainly to catch plugin regressions after merges to the plugin repo.

Later list: live runs in CI (5); a claude.ai cloud check if Sean wants one (4).

## 15. Build order and first-run checks

Built on 2026-12-12, straight to main as the repo's first commit (empty repo, nothing to review against):

1. `project/` with `uv.lock`; the section 5 invariant passes (ruff, ty, 4 tests).
2. `targets.toml`, `scripts/sandbox.py` with every command in section 9, and `scenarios/` with S00–S13, C00–C02, X01 and M01. S01–S13 have replay twins.
3. `replay` passes for all 13 twins against plugin main `d01b0a1`, both from a fresh fetch and from a local checkout.
4. CI, CLAUDE.md, README.md, `.gitignore`, `ruff.toml`, `.claude/settings.json`, `results/README.md`, `scenarios/README.md`, and this file.

What the build already confirmed from a cloud container where `claude` isn't signed in: `claude -p` with `--plugin-dir` still emits `system/init`, which lists the plugin with `source: "python-dev-toolkit@inline"` and the checkout path, so `plugin_loaded` works as written. The run then ends with `terminal_reason: "api_error"`, which the runner reports as a harness error (exit 2) and keeps out of `results/`.

Three things the build found in ruff 0.17.7's defaults, now handled in the fixtures: `FURB157` flags `Decimal("0")`, and `N999` flags module names that aren't identifiers, so S06's files start with `# ruff: noqa: N999`. ty 1.4.0 names the wrong-return error `invalid-explicit-return`, so S04 matches the message text instead of the rule name.

First live run (Sean's machine or a codespace), `doctor` then `run S00 S02 S07 C00 --by sean`. It settles the points the docs don't pin down, and the spec gets updated with what it finds:

- [ ] Exactly where PostToolUse exit-2 feedback and the Stop `reason` appear in stream-json versus the session transcript (both are searched, so checks pass either way; this only tightens `scope`).
- [x] A nested `claude -p` starts when the runner, itself started from a Claude Code session, unsets `CLAUDECODE` (seen in the build).
- [ ] The folder name of `${CLAUDE_PLUGIN_DATA}` for a `--plugin-dir` plugin (the runner searches `plugins-root/**/gate/<session_id>/`, so this only documents it).
- [ ] The tool name and permission-rule name of plugin MCP tools. C01, C02 and X01 allow both `mcp__plugin_code-health_codehealth` and `mcp__codehealth`; keep the one that works.
- [ ] That a plugin command such as `/code-health:health` runs when given as the `-p` prompt.
- [ ] Whether `extraKnownMarketplaces` given through `--settings` is honoured in `-p` without trust (M01). If not, M01 is marked "interactive only" and run through `open`.
- [ ] That `--setting-sources project,local` keeps the sign-in.

## 16. Sources

Claude Code docs, read 2026-12-12 (Claude Code 2.1.346 in this environment):

- Configure cloud environments: https://code.claude.com/docs/en/cloud-environments
- Plugin loading reference: https://code.claude.com/docs/en/plugins/loading
- Manage plugins for your organization: https://code.claude.com/docs/en/plugins/org
- Install and manage plugins: https://code.claude.com/docs/en/plugins/install
- Marketplace reference: https://code.claude.com/docs/en/plugins/marketplace-reference
- Run Claude Code programmatically: https://code.claude.com/docs/en/headless
- Use Claude Code in the cloud: https://code.claude.com/docs/en/claude-code-on-the-web
- Plugins on claude.ai: https://claude.com/docs/plugins/overview
- Plugin feature support across platforms: https://claude.com/docs/plugins/platform-support

Plugin repo files referenced (commit `d01b0a1`): `hooks/hooks.json`, `hooks/gate.py`, `agents/ai-code-validator.md`, `plugins/code-health/.mcp.json`, `plugins/code-health/commands/health.md`, `skills/ci-checks/templates/checks.yml`, `skills/ci-checks/SKILL.md`, `skills/python-project-setup/templates/pyproject-template.toml`.
