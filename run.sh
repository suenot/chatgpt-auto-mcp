#!/bin/sh
# Restart the bot on crashes. It exits cleanly when the STOP file exists in the data folder.
# Code runs from this folder; data goes to ~/.chatgpt-auto, or to CHATGPT_AUTO_ROOT when set.
code_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
root="${CHATGPT_AUTO_ROOT:-$HOME/.chatgpt-auto}"
case $root in "~"|"~/"*) root="$HOME${root#"~"}" ;; esac      # a quoted ~ is not expanded by the shell
mkdir -p -m 700 "$root" && mkdir -p "$root/logs" || exit 1
# pass an absolute path on, so a relative override is not resolved again from inside the folder
CHATGPT_AUTO_ROOT=$(CDPATH= cd -- "$root" && pwd) || exit 1
export CHATGPT_AUTO_ROOT
cd "$CHATGPT_AUTO_ROOT" || exit 1
# macOS: keep the machine awake while the worker runs; other systems have no caffeinate
KEEP_AWAKE=""; command -v caffeinate >/dev/null 2>&1 && KEEP_AWAKE="caffeinate -ims"
while :; do
    $KEEP_AWAKE "$code_dir/.venv/bin/python" "$code_dir/bot.py" >> logs/stdout.log 2>&1
    code=$?
    [ "$code" -eq 0 ] && break            # clean exit (STOP file)
    echo "$(date '+%F %T') bot exited with $code, restarting in 20 s" >> logs/stdout.log
    sleep 20
done
