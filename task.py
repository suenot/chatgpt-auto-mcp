"""Delegate work to the running bot (bot.py picks commands up within seconds, no restart needed).

  .venv/bin/python task.py new "logo ideas 1" tasks/logo-ideas-1.md [--no-pin] [--wait]   new chat, first message = file, renamed, pinned
  .venv/bin/python task.py send "research 2" "text to type" [--wait]                        type a message into a watched chat
  .venv/bin/python task.py status                                                         watched chats + pending commands
  .venv/bin/python task.py result <id>                                                    outcome of a command

A new chat becomes a normal watched chat: the bot keeps it moving and hands it off to "<title> 2" after 3 continues.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

from runtime_paths import ROOT

INBOX, RESULTS = ROOT / "inbox", ROOT / "results"


def put(cmd: dict) -> str:
    INBOX.mkdir(exist_ok=True)
    cmd["id"] = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    tmp = INBOX / (cmd["id"] + ".tmp")
    tmp.write_text(json.dumps(cmd, ensure_ascii=False))
    os.replace(tmp, INBOX / (cmd["id"] + ".json"))      # atomic: the bot never sees half a file
    return cmd["id"]


def wait(cid: str, timeout: float = 600) -> int:
    end = time.time() + timeout
    while time.time() < end:
        f = RESULTS / (cid + ".json")
        if f.exists():
            print(f.read_text())
            return 0 if json.loads(f.read_text()).get("status") == "done" else 1
        time.sleep(2)
    print("no result yet:", cid); return 2


def main(argv: list[str]) -> int:
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        print(__doc__); return 2
    cmd = args[0]
    if cmd == "new" and len(args) == 3:
        cid = put({"kind": "new_chat", "title": args[1], "prompt": Path(args[2]).read_text(), "pin": "--no-pin" not in flags})
    elif cmd == "send" and len(args) == 3:
        cid = put({"kind": "send", "title": args[1], "text": args[2]})
    elif cmd == "status":
        f = ROOT / "status.json"
        print(f.read_text() if f.exists() else "no status yet (bot not started with this version?)"); return 0
    elif cmd == "result" and len(args) == 2:
        return wait(args[1], 0.1)
    else:
        print(__doc__); return 2
    print("queued", cid)
    return wait(cid) if "--wait" in flags else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
