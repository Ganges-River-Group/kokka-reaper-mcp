-- REAPER action: open a Terminal running Claude Code in the ReaperMCP repo.
-- Load via Actions > Show action list > New action > Load ReaScript..., then add to a toolbar.
local sh = "/Users/donkokka/Documents/GitHub/Ganges-River-Group/KokkaReaperMCP/scripts/open_claude_terminal.sh"
-- timeout -1 = launch and don't wait, so REAPER never blocks
reaper.ExecProcess('/bin/bash "' .. sh .. '"', -1)
