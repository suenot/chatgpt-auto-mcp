# Changelog

ChatGPT Auto MCP: the browser worker (`bot.py`), the `task.py` CLI and the `chatgpt-bot` MCP server. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions: [SemVer](https://semver.org/). The version lives in `VERSION`.

## [Unreleased]

## [0.5.1] - 2026-12-05

### Fixed
- A rename no longer types into the message box. When the sidebar menu missed its click, the rename step typed the new title and pressed Enter wherever the focus was, which could send the title to the chat as a message. The worker now types only when the rename field has focus; otherwise it closes the menu and tries again.
- A rename that does not take now logs the title the sidebar shows and how many rows carry the chat's id, so the next failure can be traced (an adopted chat failed three renames on 2026-12-05 without a clue why).

## [0.5.0] - 2026-12-05

### Fixed
- A new chat is renamed again when the sidebar menu misses a click. The rename step used to fail on one missed click, which left a chat that had its prompt and was answering but was not tracked, so its answer could not be read (seen three times on 2026-12-05 for one task). The worker now tries the rename three times, closing any open menu between tries, before the command fails.

### Added
- An `adopt` inbox command: `{"kind": "adopt", "chat_id": "<id>", "title": "<title>"}`. It renames a chat that a failed `new_chat` left behind (the error names its id) and tracks it, so a `read` with `"accept_single_turn": true` can save its answer. The prompt digest of such a chat is unknown, so its answers are always saved as unverified.

## [0.4.2] - 2026-12-05

### Fixed
- A new chat no longer sends an old prompt along with the new one. ChatGPT keeps the text of an unsent message on its start page and puts it back into the empty message box; the worker then typed the new prompt after it, so a chat got two or more prompts glued together and answered the first one (seen on 2026-12-05: the chat for one task answered the task sent before it). The worker now empties the message box before typing and, after typing, checks that the box holds exactly the prompt. A box with more text than the prompt is emptied and typed again; after three failed tries nothing is sent and the command fails.
- A stuck read no longer blocks the queue. A command that comes back for a retry (a read of a reply the worker cannot recognize yet) used to sort ahead of fresh commands, so new chats waited behind it for an hour. Fresh commands now run first, then retries in the order they became due.

### Added
- `read` commands written to the inbox can carry `"accept_single_turn": true`. For a chat with exactly one question and one finished answer, the worker then saves the answer even when the question does not match the prompt it meant to send, marks the result `"verified": false` with the reason and the question length, and leaves the check to you. One question means no older answer can be mistaken for this one.
- The "reply unverified" log line names the reason (wrong page, not finished, no message keys, prompt digest differs, page still changing).

## [0.4.1] - 2026-12-05

### Fixed
- Replies to long prompts are saved again. ChatGPT folds a long message to its first lines plus "Show more", and in a long prompt its view can drop a line with a code-fence marker (```), so the worker never recognized its own message and left every such reply as "reply unverified". The worker now opens the folded message before reading it, and a task also keeps a digest that ignores code-fence markers; the rest of the text must still match exactly, so an old answer is still never taken for a new one. Tasks sent before this version keep the exact check.

### Added
- `CHATGPT_AUTO_DIAG=1` keeps the text of an unrecognized message in `logs/diag/<chat id>.txt` (readable by you only), to show why a reply stays unverified. The "reply unverified" log line now gives the message length and its last characters.

## [0.4.0] - 2026-12-05

### Changed
- The browser runs hidden by default (headless Camoufox): no window takes space on your screen while the worker types and reads. Run `bot.py --show` or set `CHATGPT_AUTO_SHOW=1` to watch it as before.
- The worker checks the ChatGPT session at start, after a page error and every 30 minutes. When ChatGPT is signed out or shows a bot check, it opens a visible window on ChatGPT and waits; once you have signed in, the window closes and the hidden worker goes on. Before, a signed-out page only showed up as repeated loop errors.

### Added
- `chats()` starts with `NEEDS A PERSON (login|challenge)` while the worker waits for you, from the new `needs_human` field in `status.json`.

## [0.3.0] - 2026-12-04

### Changed
- Code and data now live apart. Everything the worker writes (the signed-in browser profile, `mode.json`, `state.json`, `status.json`, `inbox/`, `results/`, `replies/`, `logs/`, `STOP`) goes to `~/.chatgpt-auto`, created readable by you only. Before, it went next to the code or to the workspace root. Your ChatGPT session can no longer end up in git, and a fresh clone or an update keeps your login. `CHATGPT_AUTO_ROOT` still overrides the folder. To keep data from 0.2.0, move it into `~/.chatgpt-auto` or point `CHATGPT_AUTO_ROOT` at the old folder.
- `ORCHESTRATOR.local.md` is read from the data folder (`~/.chatgpt-auto/ORCHESTRATOR.local.md`), next to your other private files.
- This repository is now the place to start: the README carries the full install, connecting Claude Code or Codex, running on macOS, Windows and Linux, how it works and CMDOP. The workspace repository holds only submodules.
- `run.sh` uses the `.venv` next to the code and the data folder above; it no longer looks for a parent workspace. The LaunchAgent template has two placeholders, `/path/to/chatgpt-auto-mcp` and `/path/to/home`, filled by the `sed` line in the README.

### Fixed
- Sign-in and the worker start on Linux and Windows: the screen size is asked from Finder only on macOS. Before, `login.py` and `bot.py` stopped with `FileNotFoundError: osascript` there.
- `run.sh` passes an absolute `CHATGPT_AUTO_ROOT` on, so a relative or quoted `~/...` override no longer puts the data into a nested folder.
- README: create `~/Library/LaunchAgents` and the logs folder before loading the LaunchAgent; run `xvfb-run` with a screen as large as the browser window.
- `requirements.txt` now pins compatible versions (`mcp>=1.30,<2`, `camoufox>=0.5.9,<0.6`, `pillow>=13`). A fresh install pulled `mcp` 2.x, which removed `FastMCP`, so the server did not start.

## [0.2.0] - 2026-12-04

### Added
- README with install steps and a map of the files, and the MIT license: the repository is public now.
- `ORCHESTRATOR.local.md`: your own orchestrator rules, untracked by git; `mcp_server.py` appends it to the shared instructions when present.

### Changed
- `ORCHESTRATOR.md` no longer carries the owner's own multi-model research setup; that moved to the local file, so the shared instructions fit anyone.
- `run.sh` runs on Linux too: it keeps the Mac awake with `caffeinate` only where that command exists.
- The LaunchAgent template uses `/path/to/chatgpt-auto` instead of a personal path; README shows the one-line `sed` that fills it in.
- The whole history was rewritten before publishing: real chat titles in examples and docstrings became neutral ones, and personal paths became placeholders. Commit IDs changed; v0.1.0 points to the rewritten commit.

## [0.1.0] - 2026-12-04

First versioned release. It sums up the work since 2026-11-29.

### Added
- One Camoufox window and one tab go through the tracked ChatGPT chats. Prompts are typed at about 400 characters a minute with rare typos, and a long chat hands off to a new one with a continuation brief.
- `task.py` sends commands to the running worker through a file inbox: start a chat, send a message, read the status.
- Load errors: up to 3 clicks on Try again per visit, then the chat is retried later with a growing pause (1 min to 6 h).
- Manual orchestration is the default: finished answers go to `replies/<chat>/` with a short card. The `chatgpt-bot` MCP server offers chats, pending, wait, read, send, handoff, new_chat, dismiss and set_mode. Chats can be paused.
- At least 25 s between any two sent messages. When a step fails, the page HTML and a screenshot are saved locally.
- Pictures in finished answers are saved, with a technical check and a light/dark preview.
- `run.sh` restarts the worker after a crash; a LaunchAgent template starts it at login.
- Works inside the workspace checkout: runtime files live in the workspace root. Chats are tracked by ID without pinning.
- A reply counts only when it matches the active request: request ID, prompt hash and message key.

### Changed
- Runtime files are no longer tracked, and they are gone from the whole history: `mode.json` and `state.json` (chat titles and IDs), a failure screenshot of the ChatGPT window and personal task prompts (`tasks/`).
