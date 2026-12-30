#!/bin/sh
# A local action for the tests and the app QA (docs/LOCAL-ACTIONS.md). What it does is in the file
# "story" next to it, one word per run (the last one stays): ok | behind | needsyou | fail | hang | env. "world" next to it is the
# version the fake device is on; `ok` moves it to the one it was asked for.
here=$(dirname "$0")
printf '%s|%s|%s|%s|%s\n' "$#" "$RIVET_ROW_ID" "$RIVET_ROW_NAME" "$RIVET_FROM" "$RIVET_TO" >> "$here/calls"
story=$(head -n "$(wc -l < "$here/calls")" "$here/story" 2>/dev/null | tail -n 1)
echo "Looking for $RIVET_ROW_NAME..."
sleep "$(cat "$here/slow" 2>/dev/null || echo 0)"
case ${story:-ok} in
  ok)       printf '\033[32mInstalling %s 40%%\033[0m\n' "$RIVET_TO"; sleep "$(cat "$here/slow" 2>/dev/null || echo 0)"
            echo "Installing $RIVET_TO 90%"; printf %s "$RIVET_TO" > "$here/world"; echo "Installed." ;;
  behind)   echo "Installed, or so it says." ;;
  needsyou) echo "The lamp has no power. Plug it in, then try again."; exit 75 ;;
  fail)     echo "step one"; echo "no answer from the lamp" >&2; exit 3 ;;
  hang)     trap 'echo stopped > "$here/cleaned"; exit 1' TERM
            sleep 300 & echo $! > "$here/child"; wait ;;
  env)      env | sort > "$here/env"; printf %s "$RIVET_TO" > "$here/world" ;;
esac
