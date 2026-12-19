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
- Add a replay twin under `replay/` when the hook behaviour or the MCP tool calls can be replayed
  (see scenarios/README.md), and run `replay`.
- Live: run it 3 times (`--repeat 3`). It must pass all 3 before a PR to main.

## Reporting
- Say which scenarios ran, against which plugin SHA, and the result file names.
- For a failure, quote the failed check and its detail. Link the result file, not the raw transcript.
