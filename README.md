# ChatGPT Auto

A local MCP server that lets Claude Code or Codex run many ChatGPT chats on your own ChatGPT subscription, with no API key. One Camoufox browser types the prompts, waits until each answer is complete and checked, and hands it back to your agent. Your agent decides what to ask next. The browser runs hidden: a window appears only when ChatGPT asks you to sign in or to pass a bot check, and goes away once you are through.

Site: https://chatgpt-auto.suenot.com

Not affiliated with OpenAI. It drives the ChatGPT web app in your own signed-in browser profile, so ChatGPT's terms and usage limits apply to your account as usual.

## Install

Needs Python 3.12, git and a ChatGPT account.

```sh
git clone https://github.com/suenot/chatgpt-auto-mcp.git
cd chatgpt-auto-mcp
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m camoufox fetch
.venv/bin/python login.py      # sign in to ChatGPT in the window that opens, then close it
```

## Where your data lives

This folder holds only code. Everything the worker writes goes to `~/.chatgpt-auto`, a folder only you can read: `profile/` (the signed-in browser profile), `mode.json`, `state.json`, `status.json`, `inbox/`, `results/`, `replies/`, `logs/`. With this default your ChatGPT session never sits next to the code, cannot end up in git, and survives a fresh clone or an update.

To keep it somewhere else, set `CHATGPT_AUTO_ROOT` to an absolute path, and give the same value to the worker and to the MCP server, or they will read different queues: `CHATGPT_AUTO_ROOT=/path ./run.sh`, `claude mcp add -e CHATGPT_AUTO_ROOT=/path chatgpt-bot -- ...`, `codex mcp add --env CHATGPT_AUTO_ROOT=/path chatgpt-bot -- ...`. `STOP` and `ORCHESTRATOR.local.md` then live in that folder too.

## Connect your agent

```sh
claude mcp add chatgpt-bot -- "$PWD/.venv/bin/python" "$PWD/mcp_server.py"   # Claude Code
codex mcp add chatgpt-bot -- "$PWD/.venv/bin/python" "$PWD/mcp_server.py"    # Codex
```

The server reads `ORCHESTRATOR.md` and sends it to your agent as instructions. Put your own rules (tools, paths, habits) in `~/.chatgpt-auto/ORCHESTRATOR.local.md`: it is appended when present.

## Run the worker

```sh
./run.sh                      # restarts the worker after a crash
touch ~/.chatgpt-auto/STOP    # clean stop
```

The browser has no window while the worker runs. When ChatGPT signs you out or shows a bot check, the worker opens a window on ChatGPT, `chats()` starts with `NEEDS A PERSON`, and work goes on by itself once you have signed in; the window closes then. If you close the window without signing in, it opens again 5 minutes later. To watch the browser the whole time, run `.venv/bin/python bot.py --show` or set `CHATGPT_AUTO_SHOW=1` for `run.sh`.

Start at login on macOS:

```sh
mkdir -p ~/Library/LaunchAgents ~/.chatgpt-auto/logs
sed -e "s#/path/to/chatgpt-auto-mcp#$PWD#g" -e "s#/path/to/home#$HOME#g" launchd/local.chatgpt-auto.bot.plist > ~/Library/LaunchAgents/local.chatgpt-auto.bot.plist
launchctl load ~/Library/LaunchAgents/local.chatgpt-auto.bot.plist
```

On Windows, use `.venv\Scripts\python` instead of `.venv/bin/python` and start the worker with `.venv\Scripts\python bot.py` (`run.sh` is a POSIX shell script). Data goes to `%USERPROFILE%\.chatgpt-auto`.

On a Linux server the worker needs no display, since the browser runs hidden. Signing in does need one: sign in once through a display you can see (VNC, or sign in on a desktop and copy `~/.chatgpt-auto/profile/`). If ChatGPT signs you out later, the worker cannot open its window there; it logs that, shows `NEEDS A PERSON` in `chats()` and tries again every 5 minutes until the profile is signed in.

## How it works

The worker owns the browser. The MCP server never touches it: it talks to the worker through plain files (`inbox/` and `results/` for commands, `replies/<chat>/` for finished answers). An answer counts only when generation has stopped, the text is stable, and it follows the exact message that was sent (request ID, prompt hash, message key). Prompts are typed at about 400 characters a minute, at least 25 s apart.

MCP tools: `new_chat`, `send`, `wait`, `pending`, `read`, `chats`, `handoff`, `dismiss`, `set_mode`, `result`. Manual mode is the default: nothing is sent unless your agent sends it.

| File | What it does |
|---|---|
| `bot.py` | The worker: one hidden Camoufox tab, types prompts, waits for complete answers, saves them; opens a window only for sign-in |
| `mcp_server.py` | The MCP server: talks to the worker only through files, never touches the browser |
| `task.py` | The same commands from a shell: `new`, `send`, `status`, `result` |
| `chatgpt.py`, `checks.py`, `humantype.py` | Page selectors, the answer checks, human-like typing |
| `runtime_paths.py` | Where the data folder is |
| `ORCHESTRATOR.md` | Instructions the server gives your agent |
| `login.py` | Opens the browser profile so you can sign in to ChatGPT |
| `run.sh`, `launchd/` | Restart after a crash; a macOS LaunchAgent template |
| `discover*.py`, `explore*.py`, `inspect*.py`, `probe.py` | Scripts used to map the ChatGPT page; not needed to run |

## Optional: CMDOP

With [CMDOP](https://cmdop.ai), ChatGPT can work on your computer too: read files, run commands and jobs with the rights you give it. Claude runs ChatGPT through chatgpt-auto, ChatGPT runs your computer through CMDOP. Install it on macOS from https://cmdop.ai/download or on Linux with `curl -fsSL https://install.cmdop.ai | sh` (no Windows build yet). Then add your CMDOP MCP server in ChatGPT with the address from the CMDOP page, and start a worker chat's task with "work through cmdop mcp".

## Versions

The version is in `VERSION`; changes are in [CHANGELOG.md](CHANGELOG.md). The site lives in [suenot/chatgpt-auto-website](https://github.com/suenot/chatgpt-auto-website).

## License

[MIT](LICENSE)
