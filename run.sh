#!/bin/sh
# Restart the bot on crashes. It exits cleanly when the runtime STOP file exists.
source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
runtime_dir=$source_dir
if [ "${source_dir##*/}" = mcp ] && [ -f "$source_dir/../.gitmodules" ]; then
    runtime_dir=$(CDPATH= cd -- "$source_dir/.." && pwd) || exit 1
fi
cd "${CHATGPT_AUTO_ROOT:-$runtime_dir}" || exit 1
export CHATGPT_AUTO_ROOT="$PWD"
mkdir -p logs
# macOS: keep the machine awake while the worker runs; other systems have no caffeinate
KEEP_AWAKE=""; command -v caffeinate >/dev/null 2>&1 && KEEP_AWAKE="caffeinate -ims"
while :; do
    $KEEP_AWAKE "$runtime_dir/.venv/bin/python" "$source_dir/bot.py" >> logs/stdout.log 2>&1
    code=$?
    [ "$code" -eq 0 ] && break
    echo "$(date '+%F %T') bot exited with $code, restarting in 20 s" >> logs/stdout.log
    sleep 20
done
