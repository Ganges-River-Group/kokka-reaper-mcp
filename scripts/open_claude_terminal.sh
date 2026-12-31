#!/bin/bash
# Opens a new Terminal window in the ReaperMCP repo and starts Claude Code.
# Triggered from REAPER via scripts/reaper/Open Claude (ReaperMCP).lua
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CLAUDE_BIN="$HOME/.local/bin/claude"
[ -x "$CLAUDE_BIN" ] || CLAUDE_BIN="claude"

osascript <<OSA
tell application "Terminal"
    activate
    do script "cd " & quoted form of "$REPO_DIR" & " && " & quoted form of "$CLAUDE_BIN"
end tell
OSA
