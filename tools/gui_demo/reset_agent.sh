#!/bin/sh
# Before each AI agent take: a fresh home (prep_home_agent.py, THEME baked
# in), no earlier Claude sessions, the Claude Code token handed to the GUI
# session through open --env (read from stdin over ssh, so it is never in a
# local command line or in ~/.xefm/config.py, which the agent may read), XeFM started.
#   tools/gui_demo/reset_agent.sh THEME TOKEN_FILE
# MODE=tui runs XeFM in terminal mode in Ghostty instead of the app.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$HERE/../.."
WORK="$ROOT/temp/gui-demo"
THEME="${1:-Earth}"
(cd "$ROOT" && PYTHONPATH=. python tools/gui_demo/prep_home_agent.py "$WORK/home-agent" "$THEME" >/dev/null)
"$HERE/vm.sh" 'pkill -x XeFM; pkill -f "xefm --backend tui"; pkill -f "/.local/bin/claude"; sleep 1; rm -rf ~/projects ~/.xefm ~/.claude/projects; find ~/Pictures -maxdepth 1 -name "*tiles*.jpg" -delete; find ~/.Trash -mindepth 1 -delete 2>/dev/null; true'
(cd "$WORK/home-agent" && tar cf - projects .xefm) | "$HERE/vm.sh" 'tar xf - -C ~'
"$HERE/vm.sh" 'defaults write com.xefm.app "NSWindow Frame XeFMMainWindow" "0 0 960 570 0 0 960 600 "'
if [ "$MODE" = tui ]; then
    # Terminal mode: XeFM in Ghostty. The token goes
    # to a 0600 file in /tmp that the launcher reads and deletes at once.
    "$HERE/vm.sh" 'pkill -x Terminal; pkill -x ghostty; umask 077; cat > /tmp/xefm-demo-token' < "${2:-/dev/null}"
    "$HERE/vm.sh" 'cat > ~/xefm-tui.command; chmod +x ~/xefm-tui.command' <<'EOS'
#!/bin/sh
if [ -s /tmp/xefm-demo-token ]; then
    CLAUDE_CODE_OAUTH_TOKEN=$(cat /tmp/xefm-demo-token); export CLAUDE_CODE_OAUTH_TOKEN
fi
rm -f /tmp/xefm-demo-token
A=/Applications/XeFM.app/Contents
export PYTHONPATH=$A/Resources:$A/Resources/python_packages LANG=en_US.UTF-8
export COLORTERM=truecolor
cd ~ && clear && exec $A/Frameworks/PythonT.framework/Versions/Current/bin/python3 -m xefm --backend tui
EOS
    # Ghostty (images through the kitty protocol, styled underlines), with a
    # config of its own that runs the launcher in one window of 132x34.
    "$HERE/vm.sh" 'pkill -x ghostty; mkdir -p ~/.config/ghostty; cat > ~/.config/ghostty/config' <<EOS
command = /Users/admin/xefm-tui.command
font-size = ${TUI_FONT_SIZE:-12}
window-width = 137
window-height = 34
window-position-x = 0
window-position-y = 0
window-save-state = never
confirm-close-surface = false
quit-after-last-window-closed = true
macos-titlebar-style = native
shell-integration = none
desktop-notifications = false
auto-update = off
EOS
    "$HERE/vm.sh" 'open -na Ghostty'
    sleep 6
else
    # launchctl setenv over ssh does not reach the GUI session; open --env does.
    "$HERE/vm.sh" 'read -r t; if [ -n "$t" ]; then open --env "CLAUDE_CODE_OAUTH_TOKEN=$t" -a XeFM; else open -a XeFM; fi' < "${2:-/dev/null}"
    sleep 7
fi
