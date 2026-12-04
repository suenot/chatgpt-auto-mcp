"""Where the bot, the CLI and the MCP server keep their files.

Code and data live apart. This folder holds only code; everything the worker writes (the signed-in browser
profile, chat state, replies, logs) goes to ~/.chatgpt-auto, so nothing private can end up in git and a fresh
clone or an update never touches your login. Set CHATGPT_AUTO_ROOT to use another folder.
"""
import os
from pathlib import Path

ROOT = Path(os.environ.get("CHATGPT_AUTO_ROOT") or Path.home() / ".chatgpt-auto").expanduser().resolve()
ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)  # readable by you only: it holds your ChatGPT session
