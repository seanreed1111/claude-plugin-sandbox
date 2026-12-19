# Scenarios

One folder per scenario: `scenarios/<group>/<ID>-<slug>/`, where `<group>` is a plugin name or
`combined`, and `<ID>` is a letter and two digits (`S` python-dev-toolkit, `C` code-health,
`X` plugins together, `M` marketplace install). `python3 scripts/sandbox.py lint` checks all of this.

```text
S02-ruff-unused-import/
├── scenario.toml   # what to load, what Claude writes, what to check
├── files/          # optional: copied over the baseline and committed in its first commit
├── dirty/          # optional: copied over after that commit (uncommitted changes)
└── replay/         # optional: *.toml replay twins, no model
```

## scenario.toml

| Key | Meaning |
| :- | :- |
| `id`, `title` | required |
| `plugins` | names from targets.toml; each is passed with `--plugin-dir` |
| `max_turns` | 1 to 30, default 8. Keep it small: live runs use plan usage |
| `[[write]]` | `file` and `content`. The runner turns these into the prompt, and replay writes the same bytes |
| `prompt` | optional; `{writes}` marks where the write instructions go. A plain prompt (no writes) is fine, such as `/code-health:health` |
| `env` | extra environment for the session, string values |
| `setup_commands` | argv lists run in the work copy after `uv sync`; `{venv_python}` becomes the absolute path of the work copy's `.venv` interpreter (`.venv/bin/python`, or `.venv/Scripts/python.exe` on Windows), so it also works as the program to run |
| `history` | synthetic commits after the baseline commit, in order. `{ file = "a.py", commits = 12 }` appends a comment line to the file in each commit, so its health doesn't change; `files = ["a.py", "b.py"]` instead of `file` touches all of them in every commit (change coupling); `{ overlay = "later" }` copies the scenario's `later/` folder over the work copy and commits it as one commit (content that really changes). `days_ago = 30` dates an item's commits that long ago (default now). Files must exist in `files/` or the baseline project |
| `baseline_days_ago` | dates the baseline commit; history then runs from older to newer (lint checks the order). With `history` ages this builds a repo whose files got better or worse over time, for hotspot trends |
| `allow_tools` | permission rules added to the default allowed tools for this scenario |
| `install` | `plugin-dir` (default) or `marketplace` (M01: real install at the resolved commit) |
| `[[check]]` | one or more checks, each with `kind` and `level` (`required` or `advisory`) |

A run passes when every `required` check passes. Make hook behaviour required, and anything that
depends on what Claude chooses to do next advisory.

## Check kinds (closed list)

| kind | fields | passes when |
| :- | :- | :- |
| `plugin_loaded` | `plugin`, `source` (`plugin-dir` default, or `marketplace`) | listed in `system/init` from the expected path, with no plugin errors |
| `plugin_not_loaded` | `plugin` | not listed |
| `mcp_server` | `server` (regex), `status` (default `connected`) | a matching server has that status |
| `probe_count` | `event` (`PostToolUse`/`Stop`), `file` (written with `/`; `\\` in the log matches too), `stop_hook_active`, `min`, `max` | the probe hook saw that many matching events |
| `text` / `no_text` | `contains` (list), `regex`, `scope` (`any`/`main`/`subagent`) | all appear / none appear in the stream and transcript. The `system/init` event (the list of agents, skills and tools) is left out, so a name that is merely available doesn't count |
| `agent_called` | `subagent_type` | Claude called that subagent |
| `tool_called` | `regex`, `min` (default 1) | at least `min` tool calls match |
| `gate_state` | `edited_min`, `edited_max`, `reviewed` | python-dev-toolkit's gate state for the session: the count of `edited/` markers, and `reviewed` when every edited file has a snapshot in `reviewed-files/` |
| `git_status` | `changed`, `unchanged` (path lists) | the work copy's git status agrees |
| `file_matches` | `file`, `regex`, `not_regex` | the file's final content agrees |
| `exit_ok` | none | `claude -p` exited 0 |

A new kind is a runner change, in its own pull request.

## Replay twins

`replay/<name>.toml` runs the plugin's hook script (default `hooks/gate.py`) on a fresh work copy:

```toml
[[step]]
edit = "src/sandbox_app/summary.py"   # write that [[write]] file, then `gate.py edit` with a Write payload
expect_exit = 2
expect_stderr = ["F401"]

[[step]]
stop = true                           # `gate.py stop`; add stop_hook_active = true for the second Stop
expect_stdout_json = { decision = "block" }

[expect_gate]
edited = 1
reviewed = false
```

Other steps: `command = ["git", "commit", "-qm", "x"]` runs in the work copy; `args` + `payload`
calls the script with any input (`{abs:<path>}`, `{session}` and `{cwd}` are filled in). Other
expectations: `expect_no_stderr`, `expect_stdout` (also searched inside JSON), `expect_stdout_empty`.

### MCP tool calls

A plugin with an MCP server and no hooks (code-health) is replayed by calling its tools directly.
The runner starts the server from the plugin's `.mcp.json`, the way Claude Code does, and sends
each `mcp` step's call. The result is written the way it reads in the live stream (compact JSON
from `structuredContent`, `7` not `7.0`), so the scenario's own checks fit it unchanged:

```toml
scenario_checks = true                # after the calls, run the scenario's own checks (see below)

[[step]]
mcp = { tool = "code_health_review", arguments = { detail = true, paths = ["src/sandbox_app/*.py"] } }

[[step]]
mcp = { tool = "delta_review", arguments = { base = "no-such-branch" } }
expect_tool_error = true              # the call must come back as a tool error (default: it mustn't)
```

`scenario_checks = true` runs the scenario's `required` checks of kinds `text`, `no_text`,
`file_matches` and `git_status`, except those with `scope = "main"`, against the tool results
and the work copy. Checks on what loaded, what Claude called and what it said need a live run
and are skipped. An `mcp` step also takes `expect_stdout`, `expect_stdout_empty` and
`expect_stdout_json` on the result; `server = "<name>"` picks a server when `.mcp.json` has more
than one.
