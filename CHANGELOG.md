# Changelog

ChatGPT Auto MCP: the browser worker (`bot.py`), the `task.py` CLI and the `chatgpt-bot` MCP server. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions: [SemVer](https://semver.org/). The version lives in `VERSION`.

## [Unreleased]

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
