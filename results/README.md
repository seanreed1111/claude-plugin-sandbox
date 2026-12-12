# Results

`runs/<run-id>.json`, one file per live run, written by `scripts/sandbox.py run` and never edited
afterwards. `run-id` is `<UTC time>-<scenario>-<plugin short sha>-<4 hex>`, so parallel agents
never pick the same name. `python3 scripts/sandbox.py report` builds the summary table; there is
no shared index file to conflict on.

Each file holds: the scenario, the outcome (`pass` or `fail`), each plugin's repo, ref, resolved
commit and whether it was a dirty local checkout, the sandbox commit, Claude Code version, the model
asked for and the model `system/init` reported, start and end time, turns, permission denials, loaded plugins, plugin errors, probe event count,
gate state, each check with its level, result and a short detail, and who ran it.

Home-folder paths are replaced with `~`. No environment values and no transcripts are stored;
transcripts stay in the run folder under `~/.cache/claude-plugin-sandbox/work/` on the machine
that ran them until `clean` removes them. Runs that end in a harness error are not saved here.
