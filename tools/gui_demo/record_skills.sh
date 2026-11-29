#!/bin/sh
# Record the four takes of the skills video (summary, tables, skill,
# customize), retrying a failed take once.
#
#     tools/gui_demo/record_skills.sh gui|ja|tui TOKEN_FILE [TAKE...]
#
# gui: desktop app, English.  ja: desktop app, Japanese UI and prompts.
# tui: the TUI in Ghostty, English.  TAKE (1-4) records only those takes;
# take 4 uses the skill take 3 saved under temp/gui-demo/skills-saved-VARIANT.
# Then:  CARDS=skills [VIDEO_LANG=ja] make_agent_video.py OUT takes/*/
#        (CARDS=skills-tui for tui)
set -u
VARIANT=$1 T=$2; shift 2
ONLY="$*"
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
V=$ROOT/temp/gui-demo/venv/bin/python
TAKES=$ROOT/temp/gui-demo/takes-skills-$VARIANT
SAVED=$ROOT/temp/gui-demo/skills-saved-$VARIANT
mkdir -p "$TAKES"
export PREP_RIGHT=/Users/admin/Pictures

SCENES=scenes_agent_ MODE=gui
case $VARIANT in
gui) THEMES="Earth Crystal Pelagic Blocks"
     C1="Summarize and translate the selection"
     C2="A one-off search, saved as a tree file"
     C3="Have the agent write a skill, then run it"
     C4="Customize XeFM: a key for the skill, Japanese" ;;
ja)  export PREP_LANG=ja; SCENES=scenes_agent_ja_
     THEMES="Earth Crystal Pelagic Blocks"
     C1="選択したファイルを要約・翻訳"
     C2="その場限りの検索を、ツリーファイルに"
     C3="スキルを書いてもらい、すぐ使う"
     C4="XeFM の設定: スキルにキー、文字サイズ" ;;
tui) export DEMO_UI=tui; MODE=tui
     THEMES="Gruvbox_Dark Dracula Nord Monokai"
     C1="Summarize and translate the selection"
     C2="A one-off search, saved as a tree file"
     C3="Have the agent write a skill, then run it"
     C4="Customize XeFM: a key for the skill, Japanese" ;;
*)   echo "usage: $0 gui|ja|tui TOKEN_FILE [TAKE...]" >&2; exit 2 ;;
esac

take() {  # N name theme caption
    case " ${ONLY:-$1} " in *" $1 "*) ;; *) return 0 ;; esac
    dir=$TAKES/$1-$2
    for attempt in 1 2; do
        MODE=$MODE tools/gui_demo/reset_agent.sh "$3" "$T"
        rm -rf "$dir"
        if (cd tools/gui_demo && timeout 900 "$V" agent_drive.py record "$dir" "$SCENES$2") \
                > "$TAKES/$1-$2.log" 2>&1; then
            printf '{"title": "%s", "theme": "%s"}\n' "$4" "$3" > "$dir/caption.json"
            echo "ok $1 $2 (attempt $attempt)"; return 0
        fi
        echo "FAILED $1 $2 attempt $attempt"; tail -3 "$TAKES/$1-$2.log"
    done
    return 1
}

set -- $THEMES
theme() { echo "$1" | tr _ ' '; }
take 1 summary "$(theme $1)" "$C1"
take 2 tables "$(theme $2)" "$C2"
if take 3 skill "$(theme $3)" "$C3" && [ -d "$TAKES/3-skill" ]; then
    # The skill take 3 wrote, for take 4.
    case " ${ONLY:-3} " in *" 3 "*)
        rm -rf "$SAVED"; mkdir -p "$SAVED"
        tools/gui_demo/vm.sh 'cd ~/.xefm/skills && tar cf - photo-tiles' | tar xf - -C "$SAVED" ;;
    esac
fi
export PREP_SKILLS=$SAVED
take 4 customize "$(theme $4)" "$C4"
echo "all done"
