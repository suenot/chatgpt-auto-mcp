"""MCP server: the ChatGPT bot as a tool for the orchestrator (Claude). The bot (bot.py) owns Camoufox; this server only
talks to it through files (status.json, inbox/, results/, replies/, mode.json), so it never touches the browser profile.

Manual mode (mode.json): the bot does not answer chats by itself. A finished answer is saved to replies/<chat>/<n>.md and a
short card is left in replies/<chat>/latest.json; the chat then "awaits" a decision until send / handoff / dismiss.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP

import task
from runtime_paths import ROOT
STATUS, MODE, REPLIES, RESULTS = ROOT / "status.json", ROOT / "mode.json", ROOT / "replies", ROOT / "results"

_HERE = Path(__file__).resolve()
ORCHESTRATOR_INSTRUCTIONS = _HERE.with_name("ORCHESTRATOR.md").read_text(encoding="utf-8")
# Your own rules for the orchestrator (tools, paths, research habits) go to ORCHESTRATOR.local.md in the data folder
# (~/.chatgpt-auto): it stays out of git and is appended to the shared instructions when present.
_LOCAL = ROOT / "ORCHESTRATOR.local.md"
if _LOCAL.is_file():
    ORCHESTRATOR_INSTRUCTIONS += "\n\n" + _LOCAL.read_text(encoding="utf-8")
mcp = FastMCP("chatgpt-bot", instructions=ORCHESTRATOR_INSTRUCTIONS)


def _status() -> dict:
    try:
        return json.loads(STATUS.read_text())
    except Exception:
        return {"chats": {}, "error": "status.json missing or unreadable: is bot.py running?"}


def _slug(title: str) -> str:
    return re.sub(r"[^\w-]+", "_", title).strip("_") or "chat"


def _card(title: str) -> dict | None:
    """Only return a card committed for the currently tracked conversation.
    The state file, not the possibly older status heartbeat, owns send/answer
    correlation. Legacy cards are deliberately unverified after upgrade."""
    f = REPLIES / _slug(title) / "latest.json"
    try:
        card = json.loads(f.read_text())
        state = json.loads((ROOT / "state.json").read_text())
        c = _status().get("chats", {}).get(title, {})
        st = state[c["id"]]
        task = st.get("reply_task", {})
        if (not card.get("verified") or card.get("id") != c["id"]
                or card.get("chat") != title or task.get("pending")
                or not card.get("user_key") or not card.get("answer_key")
                or card["user_key"] != st.get("verified_user_key")
                or st.get("card_sig", [])[:2] != [card["answer_key"], card["user_key"]]):
            return None
        # A matching task must agree on both request and normalized prompt.
        if task.get("user_key") == card["user_key"] and (
                card.get("request_id") != task.get("request_id")
                or card.get("prompt_sha256") != task.get("prompt_sha256")):
            return None
        return card
    except Exception:
        return None


def _resolve(chat: str) -> str:
    names = list(_status().get("chats", {}))
    low = {n.lower(): n for n in names}
    if chat.lower() in low:
        return low[chat.lower()]
    part = [n for n in names if chat.lower() in n.lower()]
    if len(part) == 1:
        return part[0]
    raise ValueError(f"unknown chat {chat!r}; known: {names}" if not part else f"ambiguous {chat!r}: {part}")


def _run(cmd: dict, timeout: float) -> dict:
    cid = task.put(cmd)
    end = time.time() + timeout
    while time.time() < end:
        f = RESULTS / (cid + ".json")
        if f.exists():
            return json.loads(f.read_text())
        time.sleep(1.5)
    return {"status": "queued", "id": cid, "note": f"no result in {timeout:.0f}s; poll with result(id)"}


def _cfg() -> dict:
    try:
        return json.loads(MODE.read_text())
    except Exception:
        return {"default": "manual", "fallback_min": None, "chats": {}}


@mcp.tool()
def chats() -> str:
    """All watched chats, one line each: mode, iterations, busy/awaiting/blocked. Cheap; call this first."""
    s = _status()
    out = [f"bot status at {s.get('at')}  pending commands: {len(s.get('pending', []))}"]
    if s.get("needs_human"):
        out.append(f"NEEDS A PERSON ({s['needs_human']}): sign in to ChatGPT in the browser window the bot opened; work resumes by itself")
    for t, c in s.get("chats", {}).items():
        flags = []
        if c.get("busy"): flags.append("busy")
        if c.get("reply_pending"): flags.append("reply identity pending")
        if c.get("awaiting_s") is not None: flags.append(f"AWAITING {c['awaiting_s'] // 60}m")
        if c.get("blocked_for_s"): flags.append(f"blocked {c['blocked_for_s'] // 60}m (ChatGPT error)")
        out.append(f"{t} [{c.get('mode')}] iters={c.get('iters')} " + " ".join(flags))
    return "\n".join(out)


@mcp.tool()
def pending() -> list[dict]:
    """Chats whose answer is finished and waits for my decision, with a short card each (head/tail of the answer, flags). Read the full text with read()."""
    out = []
    for t, c in _status().get("chats", {}).items():
        if c.get("awaiting_s") is not None:
            card = _card(t)
            if not card:
                continue
            card.pop("id", None); card.pop("file", None)
            card["awaiting_min"] = c["awaiting_s"] // 60
            out.append(card)
    return out


@mcp.tool()
def wait(timeout_s: int = 240) -> list[dict]:
    """Block until at least one chat awaits a decision (or timeout), then return pending(). Use it as the loop heartbeat; empty list = nothing yet."""
    end = time.time() + min(max(timeout_s, 5), 280)
    while True:
        p = pending()
        if p or time.time() >= end:
            return p
        time.sleep(5)


@mcp.tool()
def read(chat: str, offset: int = 0, limit: int = 4000, fresh: bool = False) -> str:
    """Text of the chat's last finished answer, in slices (offset/limit chars), so a long answer never floods the context. fresh=True makes the bot open the chat and re-read it."""
    t = _resolve(chat)
    f = None
    card = _card(t)
    if fresh or not card:
        r = _run({"kind": "read", "title": t}, 120)
        if r.get("status") != "done" or not r.get("verified"):
            return f"read unverified: {r}"
        f = Path(r["file"])
        card = r
    else:
        f = Path(card["file"])
    text = f.read_text()
    return (f"[{f.name}: chars {offset}-{min(offset + limit, len(text))} of {len(text)}; "
            f"request_id={card.get('request_id')}; user_key={card.get('user_key')}; "
            f"answer_key={card.get('answer_key')}; prompt_sha256={card.get('prompt_sha256')}]\n"
            + text[offset:offset + limit])


@mcp.tool()
def send(chat: str, text: str, count: bool = True, replace_draft: bool = False) -> dict:
    """Type a message into a watched chat like a person (clears its awaiting flag). count=False when it should not count as one of the 3 iterations. A busy chat is retried for up to 30 min; if it takes longer than 3 min here you get status=queued."""
    return _run({"kind": "send", "title": _resolve(chat), "text": text, "count": count, "replace_draft": replace_draft}, 180)


@mcp.tool()
def dismiss(chat: str) -> dict:
    """Clear the awaiting flag without sending anything (answer needs no reply, or the chat is parked)."""
    return _run({"kind": "dismiss", "title": _resolve(chat)}, 60)


@mcp.tool()
def handoff(chat: str) -> dict:
    """Two-step hand-off to a fresh chat '<title> N+1'. First call asks the chat for a continuation prompt; after its reply is awaiting, call again: the bot opens and tracks the new chat with that prompt. Pinning is used for auto mode."""
    return _run({"kind": "handoff", "title": _resolve(chat)}, 400)


@mcp.tool()
def new_chat(title: str, prompt: str) -> dict:
    """Create and track a new chat (GPT-6.2, max effort). Manual tasks stay unpinned."""
    return _run({"kind": "new_chat", "title": title, "prompt": prompt}, 420)


@mcp.tool()
def set_mode(mode: str, chat: str = "", fallback_min: int = -1) -> dict:
    """mode = manual (I decide every turn), auto (the bot sends random continue phrases) or paused (chat is not visited at all: waiting for the owner). chat='' sets the default for all chats, otherwise only that chat. fallback_min: in manual mode the bot acts as auto after this many minutes without my decision (0 = never, -1 = keep)."""
    if mode not in ("manual", "auto", "paused"):
        raise ValueError("mode must be manual, auto or paused")
    cfg = _cfg()
    cfg.setdefault("chats", {})
    if chat:
        cfg["chats"][_resolve(chat)] = mode
    else:
        cfg["default"] = mode
    if fallback_min >= 0:
        cfg["fallback_min"] = fallback_min or None
    tmp = MODE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1))
    os.replace(tmp, MODE)
    return cfg


@mcp.tool()
def result(id: str) -> dict:
    """Outcome of a command that send/handoff/new_chat returned as queued."""
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{4}", id):
        raise ValueError("invalid request id")
    f = RESULTS / (id + ".json")
    return json.loads(f.read_text()) if f.exists() else {"status": "pending"}


if __name__ == "__main__":
    mcp.run()
