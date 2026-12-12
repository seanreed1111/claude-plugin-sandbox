#!/usr/bin/env bash
# Runs once when the codespace or dev container is created.
# Versions match CI (.github/workflows/checks.yml) and targets.toml's minimum.
set -euo pipefail

UV_VERSION=0.11.32
CLAUDE_CODE_VERSION=2.1.346   # needs >= runner.min_claude_version in targets.toml; claude updates itself after

pipx install "uv==${UV_VERSION}"
npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"

# Cache the plugin checkouts at main so the first run starts quickly.
python3 scripts/sandbox.py fetch

# Expected to say "not signed in" until you run `claude auth login`.
python3 scripts/sandbox.py doctor || true
