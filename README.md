# claude-plugin-sandbox

Real Claude Code sessions against the plugins in
[claude-plugins-for-python-devs](https://github.com/seanreed1111/claude-plugins-for-python-devs):
`python-dev-toolkit` (edit and Stop hooks, the `ai-code-validator` agent) and `code-health`
(the `codehealth` MCP server and its commands).

Each live run copies a small baseline Python project (`project/`) to a scratch folder outside this
repo, starts `claude -p` there with `--plugin-dir` pointing at the plugin commit under test, has
Claude make one planted edit, and checks what the plugin's hooks, agents and MCP server did. A
replay layer feeds the same edits to the hook scripts with no model, in CI.

```bash
python3 scripts/sandbox.py doctor          # can this machine do live runs?
python3 scripts/sandbox.py replay          # no model, seconds, runs anywhere
python3 scripts/sandbox.py run S00 S02 S07 C00 --by sean
python3 scripts/sandbox.py run S02 --plugin-ref my-fix-branch
python3 scripts/sandbox.py open S07        # build a work copy and watch it interactively
python3 scripts/sandbox.py report
python3 scripts/sandbox.py clean --dry-run # what clean would delete (old runs, their sessions, old checkouts)
```

Live runs need a signed-in Claude Code (v2.1.324 or newer) on the machine running them, and use
that account's plan. Cloud sessions can't load a plugin from a repo's settings, so they can't do
live runs; they can write scenarios and run `replay`.

## Live runs in a Codespace

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/seanreed1111/claude-plugin-sandbox?quickstart=1)

The dev container (`.devcontainer/`) installs Python 3.12, uv, Node and Claude Code and fetches
the plugin checkouts, so a new codespace is ready in a few minutes. Then, in its terminal:

```bash
claude auth login                          # once: open the link it prints, paste the code back
python3 scripts/sandbox.py doctor
python3 scripts/sandbox.py run S00 S02 S07 C00 --by sean
```

Runs use your Claude plan; codespace hours come from your GitHub Codespaces allowance, so stop the
codespace when you're done. To skip the sign-in, make a token with `claude setup-token` on your own
computer and save it as a Codespaces secret named `CLAUDE_CODE_OAUTH_TOKEN` for this repo
(github.com > Settings > Codespaces > Secrets). Never commit a token.

- Design and decisions: [docs/intent.md](docs/intent.md)
- Rules for agents: [CLAUDE.md](CLAUDE.md)
- Scenario format and check kinds: [scenarios/README.md](scenarios/README.md)
- Result files: [results/README.md](results/README.md)

Python 3.12+, git and uv 0.11+. The runner uses the standard library only.
