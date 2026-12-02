"""Resolve the shared runtime directory for the bot, CLI and MCP server."""
import os
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
WORKSPACE = SOURCE.parent
DEFAULT_ROOT = (
    WORKSPACE
    if SOURCE.name == "mcp" and (WORKSPACE / ".gitmodules").is_file()
    else SOURCE
)
ROOT = Path(os.environ.get("CHATGPT_AUTO_ROOT") or DEFAULT_ROOT).expanduser().resolve()
