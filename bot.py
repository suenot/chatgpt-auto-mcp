"""Collect replies from MCP tasks and continue chats in auto mode in one Camoufox tab.

Run:  .venv/bin/python bot.py [--dry-run] [--only "research 2"] [--show]     Stop: touch STOP, or Ctrl+C
The browser runs hidden. A window opens only when ChatGPT needs a person (sign-in or a bot check), and closes
again once that is done. --show (or CHATGPT_AUTO_SHOW=1) keeps the window visible the whole time.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import time
from dataclasses import dataclass
from datetime import datetime

import chatgpt as cg
import checks
from common import ROOT, launch
from pathlib import Path

REACT_DELAY = (30.0, 120.0)        # seconds from the end of an answer to our reply
ITERATIONS = 3                     # continues per chat before asking for a hand-off prompt
REVISIT = (45.0, 90.0)             # seconds before the same chat is looked at again
DWELL = (2.0, 6.0)                 # pause after reading a chat before moving to the next one
MESSAGES = [
    "да, круто, мне нравится, продолжай",
    "давай делай дальше",
    "отлично, мне нравится, продолжай",
    "супер, двигайся дальше",
    "хорошо, давай дальше",
    "да, все круто, продолжай",
    "мне нравится, делай дальше",
    "ок, класс, продолжай",
    "отлично, идем дальше",
    "хорошо, продолжай в том же духе",
    "круто, давай следующий шаг",
    "да, мне нравится как идет, продолжай",
    "супер, продолжай работу",
    "вижу, что получается, давай дальше",
    "нормально, продолжай",
    "отличная работа, двигаемся дальше",
    "ага, хорошо, делай следующее",
    "да, годится, продолжай",
    "класс, не останавливайся, давай дальше",
    "хорошо получилось, продолжай",
    "все устраивает, делай дальше",
    "ок, принято, продолжай",
    "здорово, давай дальше",
    "мне все нравится, продолжай",
    "прекрасно, переходи к следующему",
    "так держать, продолжай",
    "хорошо, идем дальше по плану",
    "да, отлично, давай следующее",
    "супер, мне нравится, продолжай делать",
    "понял, круто, двигайся дальше",
    "годно, продолжай",
    "да, все хорошо, дальше",
    "отлично, продолжай с того места, где остановился",
    "ну класс, давай дальше",
    "хорошо, действуй дальше",
    "окей, мне нравится, продолжай",
    "продолжай. это очень сложная тема, но ты справишься, я верю в тебя",
    "дальше двигайся по плану",
]
HANDOFF_REQUEST = "опиши мне промпт для продолжения работы в другом чате"
STATE_FILE = ROOT / "state.json"
STOP_FILE = ROOT / "STOP"
INBOX = ROOT / "inbox"             # commands from task.py (JSON, one per file); the bot moves each to inbox/done/
RESULTS = ROOT / "results"         # <id>.json written by the bot when a command ends
STATUS_FILE = ROOT / "status.json"
MODE_FILE = ROOT / "mode.json"       # {"default": "auto"|"manual", "fallback_min": 30|null, "chats": {"<title>": "auto"|"manual"}}
REPLIES = ROOT / "replies"           # replies/<chat>/<n>.md = finished answers captured in manual mode, latest.json = the card
# a chat that fails to load (after its Try again clicks) is left alone for longer each time: 1 min, 3, 10, 20, 30, 60 min, 2 h, 4 h, 6 h (then 6 h again)
BACKOFF = [60, 180, 600, 1200, 1800, 3600, 7200, 14400, 21600]
SEND_RETRY_FOR = 30 * 60           # a "send" to a busy chat is retried for this many seconds
LOG_FILE = ROOT / "logs" / "bot.log"
SESSION_CHECK_EVERY = 30 * 60      # seconds between sign-in checks while all goes well
SIGN_IN_RETRY = 5 * 60             # the sign-in window was closed unfinished: open it again after this long


class NeedHuman(Exception):
    """ChatGPT shows a sign-in page or a bot check: only a person can go on."""


def log(*a):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} " + " ".join(str(x) for x in a)
    print(line, flush=True)
    LOG_FILE.parent.mkdir(exist_ok=True)
    with LOG_FILE.open("a") as f:
        f.write(line + "\n")


@dataclass
class Chat:
    id: str
    title: str
    next_visit: float = 0.0
    last_busy: float | None = None      # when a visit last saw it generating
    last_visit: float | None = None
    sched_sig: tuple | None = None      # (nUnits, textLen) of the answer we scheduled a reply for
    due: float | None = None
    warned: bool = False
    fail_streak: int = 0                # consecutive failed visits of this chat
    blocked_until: float = 0.0          # no visits (and no replies) before this time


class State:
    def __init__(self):
        self.d = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}

    def chat(self, cid: str, title: str = "") -> dict:
        c = self.d.setdefault(cid, {"title": title, "iters": 0, "handoff_requested": False, "retired": False, "effort": None})
        if title:
            c["title"] = title
        return c

    def save(self):
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=1))
        os.replace(tmp, STATE_FILE)


class Bot:
    def __init__(self, ctx, dry: bool, only: str | None):
        self.ctx, self.dry, self.only = ctx, dry, only
        self.state = State()
        self.chats: dict[str, Chat] = {}
        self.page = ctx.pages[0] if ctx.pages else ctx.new_page()
        self.rng = random.Random()
        self.fails = 0
        self.loaded_at = time.time()
        self.session_checked = 0.0

    def check_session(self, force: bool = False):
        """Raise NeedHuman when ChatGPT is signed out or shows a bot check. Cheap, but not run on every loop."""
        if not force and time.time() - self.session_checked < SESSION_CHECK_EVERY:
            return
        self.session_checked = time.time()
        why = cg.needs_human(self.page)
        if why:
            raise NeedHuman(why)

    def online(self) -> bool:
        try:
            return bool(self.page.evaluate("() => navigator.onLine"))
        except Exception:
            return False

    def recover(self):
        """Network was down or the page is stuck: wait for the network, reload home, retry later."""
        wait = min(30 * self.fails, 300)
        log("recover: waiting %ds, then reloading home" % wait)
        time.sleep(wait)
        try:
            self.page.goto(cg.HOME, wait_until="commit", timeout=60000)
            self.page.wait_for_selector(cg.VCOMPOSER, timeout=60000)
            log("recover: home is back")
            self.fails = 0
        except Exception as e:
            log("recover failed:", str(e).splitlines()[0][:120])

    def one_tab(self):
        for p in list(self.ctx.pages):
            if p is not self.page:
                log("closing stray tab", p.url[:60])
                try: p.close()
                except Exception: pass

    def refresh_chats(self):
        try:
            pins = cg.pinned(self.page)
        except Exception as e:
            log("pinned list failed:", str(e)[:100])
            pins = None

        if pins is not None:
            for pin in pins:
                self.state.chat(pin["id"], pin["title"])

        watched = {pin["id"] for pin in pins or []}
        if pins is None:
            watched.update(self.chats)
        watched.update(cid for cid, st in self.state.d.items() if st.get("tracked"))

        for cid, st in self.state.d.items():
            title = st["title"]
            if cid not in watched or st["retired"] or (self.only and title != self.only):
                self.chats.pop(cid, None)
            elif cid in self.chats:
                self.chats[cid].title = title
            else:
                log("watch", title, cid, "iters=%d" % st["iters"])
                self.chats[cid] = Chat(cid, title)
        self.state.save()

    # ---- manual (orchestrated) mode ----------------------------------------
    def mode_cfg(self) -> dict:
        try:
            return json.loads(MODE_FILE.read_text())
        except Exception:
            return {}

    def mode_of(self, c: Chat) -> str:
        return self.configured_mode(c.title, self.state.chat(c.id).get("inherited_mode"))

    def configured_mode(self, title: str, inherited: str | None = None) -> str:
        m = self.mode_cfg()
        return m.get("chats", {}).get(title) or inherited or m.get("default") or "manual"

    @staticmethod
    def slug(title: str) -> str:
        return re.sub(r"[^\w-]+", "_", title).strip("_") or "chat"

    def begin_task(self, c: Chat, text: str, before: dict, request_id=None):
        """Invalidate the old card BEFORE sending; ambiguous submit stays pending."""
        st = self.state.chat(c.id)
        st["reply_task"] = {"request_id": request_id,
                            **cg.task_digests(text),
                            "before_user_key": before.get("userKey"),
                            "user_key": None, "pending": True}
        st["awaiting_since"] = None
        self.state.save()
        self.write_status()

    def reply_matches(self, c: Chat, s: dict) -> bool:
        st = self.state.chat(c.id)
        if s.get("path") != f"/c/{c.id}" or not s.get("idle") or s.get("role") != "assistant":
            return False
        if not s.get("lastKey") or not s.get("userKey"):
            return False
        task = st.get("reply_task")
        if task and task.get("pending"):
            return cg.matches_prompt(s, task)
        # Never regress to a window before the last verified answer. A later
        # user turn is allowed only if the previous user key precedes it.
        floor = st.get("verified_user_key")
        if floor and floor != s["userKey"]:
            keys = s.get("unitKeys", [])
            if floor not in keys or s["userKey"] not in keys or keys.index(floor) >= keys.index(s["userKey"]):
                return False
        return True

    def explain_unverified(self, c: Chat, s: dict, where: str):
        """Log why a finished-looking reply is not taken; with CHATGPT_AUTO_DIAG keep the message text too."""
        task = self.state.chat(c.id).get("reply_task") or {}
        why = ("path" if s.get("path") != f"/c/{c.id}" else "not idle" if not s.get("idle")
               else "role=%s" % s.get("role") if s.get("role") != "assistant"
               else "no keys" if not (s.get("lastKey") and s.get("userKey"))
               else "prompt digest differs" if task.get("pending") and not cg.matches_prompt(s, task)
               else "unstable page")
        log("reply unverified", c.title, where, why, "user_len=%d user_tail=%r" % (s.get("userLen", -1), s.get("userTail", "")))
        if s.get("userRaw"):
            diag = ROOT / "logs" / "diag"
            diag.mkdir(mode=0o700, parents=True, exist_ok=True)
            f = diag / f"{c.id}.txt"
            f.touch(mode=0o600)
            f.write_text(s["userRaw"])

    def read_single_turn(self, c: Chat, s: dict, cmd: dict) -> dict:
        """Save the answer of a chat that has one question and one finished answer, even when the question's text does
        not match the prompt we meant to send (a prompt that went out with extra copies of its start). One turn means no
        older answer can be taken for this one; the result says verified=false so the orchestrator checks it by hand."""
        if s.get("path") != f"/c/{c.id}" or not s.get("idle") or s.get("role") != "assistant" or s.get("nUnits") != 2:
            self.explain_unverified(c, s, "read single turn")
            return {"status": "failed", "error": "not a finished one-turn chat (units=%s role=%s idle=%s)" % (s.get("nUnits"), s.get("role"), s.get("idle"))}
        m = cg.last_assistant(self.page)
        after = cg.status(self.page)
        if not m or m.get("key") != s["lastKey"] or cg.reply_signature(after) != cg.reply_signature(s):
            return {"status": "retry"}
        d = REPLIES / self.slug(c.title); d.mkdir(parents=True, exist_ok=True)
        f = d / ("read-unverified-" + cmd.get("id", str(time.time_ns())) + ".md")
        f.write_text(m["full"])
        log("read single turn", c.title, "chars=%d user_len=%d (prompt not matched)" % (len(m["full"]), s.get("userLen", -1)))
        return {"status": "done", "chat_id": c.id, "chars": len(m["full"]), "verified": False,
                "reason": "one-turn chat; its question does not match the prompt digest", "user_len": s.get("userLen"),
                "user_key": s["userKey"], "answer_key": s["lastKey"], "file": str(f)}

    def verified_answer(self, c: Chat, s: dict):
        if not self.reply_matches(c, s):
            return None
        m = cg.last_assistant(self.page)
        if not m or m.get("key") != s["lastKey"] or m.get("userKey") != s["userKey"]:
            return None
        after = cg.status(self.page)
        if not self.reply_matches(c, after) or cg.reply_signature(after) != cg.reply_signature(s):
            return None
        return m

    def capture(self, c: Chat, sig: tuple):
        """A finished answer in manual mode: save it, leave a short card, and wait for the orchestrator (MCP) to decide."""
        s = cg.status(self.page)
        m = self.verified_answer(c, s)
        if not m or cg.reply_signature(s) != sig:
            return
        st = self.state.chat(c.id)
        task = st.get("reply_task")
        matched = bool(task) and cg.matches_prompt(s, task)
        request_id = task.get("request_id") if matched else None
        full = m["full"]
        n = st["replies"] = st.get("replies", 0) + 1
        d = REPLIES / self.slug(c.title); d.mkdir(parents=True, exist_ok=True)
        path = d / f"{n:04d}.md"
        path.write_text(full)
        pictures = self.save_pictures(d / f"{n:04d}-img")
        tail = full[-400:]
        card = {"verified": True, "user_key": s["userKey"], "answer_key": s["lastKey"],
                "request_id": request_id, "prompt_sha256": task["prompt_sha256"] if matched else s["userHash"],
                "chat": c.title, "id": c.id, "n": n, "at": datetime.now().isoformat(timespec="seconds"), "chars": len(full), "iters": st["iters"],
                "ends_with_question": "?" in tail, "code_chars": len(m["code"] or ""), "head": full[:300],
                "tail": tail if len(full) > 700 else "", "file": str(path), "pictures": pictures}
        tmp = d / "latest.tmp"
        tmp.write_text(json.dumps(card, ensure_ascii=False, indent=1))
        os.replace(tmp, d / "latest.json")
        st["card_sig"], st["awaiting_since"] = list(sig), time.time()
        st["verified_user_key"] = s["userKey"]
        if task and cg.matches_prompt(s, task):
            task["user_key"], task["pending"] = s["userKey"], False
        self.state.save()
        log("CARD", c.title, "n=%d chars=%d question=%s" % (n, len(full), card["ends_with_question"]))

    def save_pictures(self, dest) -> list[dict]:
        """Pictures of the finished answer: original bytes, a technical check (alpha, border) and a light/dark preview."""
        try:
            saved = cg.download_images(self.page, dest)
        except Exception as e:
            log("pictures: download failed", str(e).splitlines()[0][:120])
            return []
        out = []
        for p in saved:
            try:
                info = checks.analyze(p["file"])
                prev = checks.theme_preview(p["file"], Path(p["file"]).with_suffix("").as_posix() + ".themes.jpg")
                out.append({**p, "check": info, "preview": prev})
                log("picture", p["file"], "note=%s" % info.get("note", "ok"))
            except Exception as e:
                out.append({**p, "check_error": str(e).splitlines()[0][:150]})
        return out

    def manual_visit(self, c: Chat, sig: tuple, now: float):
        st = self.state.chat(c.id)
        if st.get("card_sig") != list(sig) or st.get("reply_task", {}).get("pending"):
            self.capture(c, sig)
            return
        fb = self.mode_cfg().get("fallback_min")
        since = st.get("awaiting_since")
        if fb and since and now - since > fb * 60:
            log("FALLBACK: no decision for %d min, acting as auto" % fb, c.title)
            st["awaiting_since"] = None
            self.act(c)

    def pick(self) -> Chat | None:
        if not self.chats:
            return None
        now = time.time()
        live = [c for c in self.chats.values() if c.blocked_until <= now and self.mode_of(c) != "paused"]
        soon = [c for c in live if c.due and c.due <= now + 8]
        if soon:
            return min(soon, key=lambda c: c.due)
        if not live:
            return None
        c = min(live, key=lambda c: c.next_visit)
        return c if c.next_visit <= now else None

    # ---- commands from task.py (realtime delegation) -----------------------
    def write_status(self):
        now = time.time()
        d = {"at": datetime.now().isoformat(timespec="seconds"), "pending": sorted(p.stem for p in INBOX.glob("*.json")) if INBOX.exists() else [],
             "chats": {c.title: {"id": c.id, "iters": self.state.chat(c.id)["iters"], "busy": c.last_busy is not None,
                                 "reply_in_s": round(c.due - now) if c.due else None,
                                 "blocked_for_s": round(c.blocked_until - now) if c.blocked_until > now else None, "fail_streak": c.fail_streak,
                                 "mode": self.mode_of(c), "reply_pending": bool(self.state.chat(c.id).get("reply_task", {}).get("pending")), "awaiting_s": round(now - self.state.chat(c.id)["awaiting_since"]) if self.state.chat(c.id).get("awaiting_since") else None,
                                 "last_seen_s_ago": round(now - c.last_visit) if c.last_visit else None} for c in self.chats.values()}}
        tmp = STATUS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
        os.replace(tmp, STATUS_FILE)

    def process_inbox(self):
        """Run at most one queued command, only when no chat is about to be answered."""
        if not INBOX.exists() or any(c.due and c.due <= time.time() + 15 and c.blocked_until <= time.time() for c in self.chats.values()):
            return
        now = time.time()
        ready = []
        for f in sorted(INBOX.glob("*.json")):
            try:
                cmd = json.loads(f.read_text())
            except Exception as e:
                log("inbox: bad file", f.name, str(e)[:80]); f.rename(f.with_suffix(".bad")); continue
            if cmd.get("not_before", 0) <= now:
                ready.append((cmd.get("not_before", 0), f.name, f, cmd))
        # Fresh commands first, then retries in the order they became due: a command that keeps
        # coming back (a read of a chat that stays unverified) must not starve the queue behind it.
        for _, _, f, cmd in sorted(ready, key=lambda r: (r[0], r[1]))[:1]:
            (INBOX / "done").mkdir(exist_ok=True); RESULTS.mkdir(exist_ok=True)
            os.replace(f, INBOX / "done" / f.name)          # taken: never run twice, even if the bot dies mid-way
            cid = cmd.get("id", f.stem)
            log("COMMAND", cid, cmd.get("kind"), repr(cmd.get("title", ""))[:60])
            try:
                res = self.run_command(cmd)
            except Exception as e:
                res = {"status": "failed", "error": str(e)[:300]}
                log("COMMAND FAILED", cid, str(e)[:300])
                try: cg.dump_page(self.page, f"cmd-{cid}")
                except Exception: pass
            if res.get("status") == "retry":                # chat busy: put the same command back for later
                cmd["not_before"] = time.time() + 60
                cmd.setdefault("first_try", time.time())
                if time.time() - cmd["first_try"] > SEND_RETRY_FOR:
                    res = {"status": "failed", "error": "chat stayed busy too long"}
                else:
                    (INBOX / f.name).write_text(json.dumps(cmd, ensure_ascii=False)); return
            if res.get("status") == "done" and cmd.get("kind") in ("new_chat", "handoff"):
                self.write_status()
            res.update(id=cid, kind=cmd.get("kind"), at=datetime.now().isoformat(timespec="seconds"))
            (RESULTS / f"{cid}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
            log("COMMAND", cid, res.get("status"), res.get("chat_id", ""), res.get("error", ""))
            return

    def run_command(self, cmd: dict) -> dict:
        kind = cmd.get("kind")
        if kind == "new_chat":
            title, prompt = cmd["title"].strip(), cmd["prompt"].strip()
            if not title or len(prompt) < 20:
                return {"status": "failed", "error": "title or prompt missing"}
            if any(c.title == title for c in self.chats.values()):
                return {"status": "failed", "error": f"a watched chat named {title!r} already exists"}
            if self.dry:
                return {"status": "dry-run"}
            pin = self.configured_mode(title) == "auto" and cmd.get("pin", True)
            new_id, _ = self.spawn(prompt, title, pin=pin)
            self.state.chat(new_id)["reply_task"]["request_id"] = cmd.get("id")
            self.state.save()
            return {"status": "done", "chat_id": new_id, "title": title, "pinned": pin,
                    "prompt_sha256": cg.prompt_digest(prompt), "reply_pending": True}
        if kind == "adopt":
            chat_id, title = cmd.get("chat_id", "").strip(), cmd.get("title", "").strip()
            if not chat_id or not title:
                return {"status": "failed", "error": "chat_id or title missing"}
            if self.dry:
                return {"status": "dry-run"}
            return self.adopt(chat_id, title)
        if kind == "send":
            c = next((c for c in self.chats.values() if c.title.lower() == cmd["title"].strip().lower()), None)
            if not c:
                return {"status": "failed", "error": f"no watched chat named {cmd['title']!r}"}
            if self.dry:
                return {"status": "dry-run"}
            cg.visit_chat(self.page, c.id, self.rng)
            s = cg.status(self.page)
            if not s["idle"]:
                return {"status": "retry"}
            if s["draft"] and cmd.get("replace_draft"):
                log("replacing stuck draft in", c.title, repr(s["draft"][:40]))
                cg.clear_draft(self.page)
            elif s["draft"]:
                return {"status": "failed", "error": "draft in composer, not overwriting (pass replace_draft)"}
            st = self.state.chat(c.id)
            if st.get("reply_task", {}).get("pending"):
                # If a previous send was not conclusively answered, do not append
                # another task or retry an ambiguous submission automatically.
                if self.verified_answer(c, s):
                    self.capture(c, cg.reply_signature(s))
                if st.get("reply_task", {}).get("pending"):
                    return {"status": "retry"}
            if not self.verified_answer(c, s):
                return {"status": "retry"}
            self.begin_task(c, cmd["text"], s, cmd.get("id"))
            try:
                confirmed = cg.send_message(self.page, cmd["text"], paste=True, rng=self.rng)
                sent = cg.status(self.page) if confirmed else {}
            except Exception:
                return {"status": "unverified", "error": "submission outcome unknown; do not resend; inspect chat"}
            if not confirmed:
                return {"status": "unverified", "error": "submission not confirmed; do not resend; inspect chat"}
            if not cg.matches_prompt(sent, st["reply_task"]):
                return {"status": "unverified", "error": "new prompt identity not confirmed; do not resend"}
            st["reply_task"]["user_key"] = sent["userKey"]
            c.sched_sig, c.due = None, None
            st["awaiting_since"] = None
            if cmd.get("count", True):
                st["iters"] += 1
            self.state.save()
            self.write_status()
            return {"status": "done", "chat_id": c.id, "user_key": sent["userKey"],
                    "prompt_sha256": st["reply_task"]["prompt_sha256"]}
        if kind in ("read", "dismiss", "handoff"):
            c = next((c for c in self.chats.values() if c.title.lower() == cmd["title"].strip().lower()), None)
            if not c:
                return {"status": "failed", "error": f"no watched chat named {cmd['title']!r}"}
            st = self.state.chat(c.id)
            if kind == "dismiss":
                st["awaiting_since"] = None; self.state.save()
                return {"status": "done", "chat_id": c.id}
            if self.dry:
                return {"status": "dry-run"}
            cg.visit_chat(self.page, c.id, self.rng)
            s = cg.status(self.page)
            if not s["idle"]:
                return {"status": "retry"}
            if kind == "read":
                m = self.verified_answer(c, s)
                if not m and cmd.get("accept_single_turn"):
                    return self.read_single_turn(c, s, cmd)
                if not m:
                    self.explain_unverified(c, s, "read")
                    return {"status": "retry"}
                if st.get("card_sig") != list(cg.reply_signature(s)) or st.get("reply_task", {}).get("pending"):
                    self.capture(c, cg.reply_signature(s))
                if st.get("reply_task", {}).get("pending"):
                    return {"status": "retry"}
                d = REPLIES / self.slug(c.title); d.mkdir(parents=True, exist_ok=True)
                # Use a unique immutable file for each read receipt.
                f = d / ("read-" + cmd.get("id", str(time.time_ns())) + ".md")
                f.write_text(m["full"])
                self.write_status()
                return {"status": "done", "chat_id": c.id, "chars": len(m["full"]),
                        "verified": True, "user_key": s["userKey"], "answer_key": s["lastKey"],
                        "prompt_sha256": st["reply_task"]["prompt_sha256"] if cg.matches_prompt(s, st.get("reply_task", {})) else s["userHash"],
                        "request_id": st.get("reply_task", {}).get("request_id") if cg.matches_prompt(s, st.get("reply_task", {})) else None,
                        "file": str(f)}
            if not self.verified_answer(c, s):
                return {"status": "retry"}
            # handoff: first call asks the chat for a continuation prompt, second call (after its reply) opens the new chat
            if not st["handoff_requested"]:
                if s["draft"]:
                    return {"status": "failed", "error": "draft in composer, not overwriting"}
                self.begin_task(c, HANDOFF_REQUEST, s, cmd.get("id"))
                if not cg.send_message(self.page, HANDOFF_REQUEST, paste=True, rng=self.rng):
                    return {"status": "unverified", "error": "handoff submission not confirmed; do not resend"}
                sent = cg.status(self.page)
                if not cg.matches_prompt(sent, st["reply_task"]):
                    return {"status": "unverified", "error": "handoff prompt identity not confirmed"}
                st["reply_task"]["user_key"] = sent["userKey"]
                st["handoff_requested"], st["awaiting_since"] = True, None
                c.sched_sig, c.due = None, None
                self.state.save()
                return {"status": "done", "chat_id": c.id, "note": "prompt requested; call handoff again after the reply"}
            self.handoff(c)
            return {"status": "done" if st.get("retired") else "failed", "error": st.get("handoff_error", "") if not st.get("retired") else "", "title": cg.bump_title(c.title)}
        return {"status": "failed", "error": f"unknown command kind {kind!r}"}

    def spawn(self, prompt: str, title: str, *, pin: bool, inherited_mode: str | None = None) -> tuple[str, dict]:
        """Create and track a renamed chat with the supplied first message. Raises on any failed step;
        the new chat id is put in the message so a half-made chat can be fixed by hand, never retried blindly."""
        page = self.page
        new_id, cfg = cg.create_chat(page, prompt, self.rng)
        log("new chat", new_id, cfg)
        try:
            for _ in range(90):                      # wait until the sidebar lists it
                if cg.row_title(page, new_id): break
                time.sleep(1)
            else:
                raise RuntimeError("new chat row did not appear in sidebar")
            time.sleep(self.rng.uniform(4, 9))
            self.rename_with_retry(new_id, title)
            if pin:
                cg.pin_chat(page, new_id)
                time.sleep(2)
            if cg.row_title(page, new_id) != title or (pin and not cg.is_pinned(page, new_id)):
                raise RuntimeError("not renamed/pinned as expected: %r pinned=%s" % (cg.row_title(page, new_id), cg.is_pinned(page, new_id)))
        except Exception as e:
            raise RuntimeError(f"chat {new_id} was created but: {e}") from e
        n = self.state.chat(new_id, title)
        n["effort"] = cfg.get("effort")
        n["tracked"] = not pin
        n["reply_task"] = {"request_id": None, **cg.task_digests(prompt),
                           "before_user_key": None, "user_key": None, "pending": True}
        if inherited_mode is not None:
            n["inherited_mode"] = inherited_mode
        self.state.save()
        if not self.only or title == self.only:
            self.chats[new_id] = Chat(new_id, title)
        return new_id, cfg

    def rename_with_retry(self, chat_id: str, title: str, attempts: int = 3) -> None:
        """Rename through the sidebar menu. Its menu button sometimes misses a click, which used to leave a chat that
        was created and asked but not tracked; try again a few times before giving up."""
        for attempt in range(1, attempts + 1):
            try:
                cg.rename_chat(self.page, chat_id, title)
                actual = cg.row_title(self.page, chat_id)
                if actual == title:
                    return
                try: rows = cg.row_count(self.page, chat_id)
                except Exception: rows = -1
                log("rename not applied", chat_id, "attempt %d" % attempt, "title=%r rows=%d" % ((actual or "")[:60], rows))
            except Exception as e:
                log("rename failed", chat_id, "attempt %d:" % attempt, str(e).splitlines()[0][:120])
            try: self.page.keyboard.press("Escape")
            except Exception: pass
            time.sleep(self.rng.uniform(2, 5))

    def adopt(self, chat_id: str, title: str) -> dict:
        """Track a chat that was created and asked but not renamed (a failed new_chat names its id), so its answer can be
        read with a read command. The prompt digest is unknown here, so reads go through accept_single_turn."""
        if chat_id in self.chats or self.state.d.get(chat_id, {}).get("tracked"):
            return {"status": "failed", "error": f"chat {chat_id} is already watched"}
        if any(c.title == title for c in self.chats.values()):
            return {"status": "failed", "error": f"a watched chat named {title!r} already exists"}
        if not cg.row_title(self.page, chat_id):
            cg.visit_chat(self.page, chat_id, self.rng)
            for _ in range(30):
                if cg.row_title(self.page, chat_id): break
                time.sleep(1)
            else:
                return {"status": "failed", "error": f"chat {chat_id} is not in the sidebar"}
        self.rename_with_retry(chat_id, title)
        if cg.row_title(self.page, chat_id) != title:
            return {"status": "failed", "error": f"chat {chat_id} was not renamed"}
        n = self.state.chat(chat_id, title)
        n["title"], n["tracked"] = title, True
        # No digest of the prompt is known, so no answer counts as verified; read with accept_single_turn.
        n["reply_task"] = {"request_id": None, "pending": True, "adopted": True}
        self.state.save()
        if not self.only or title == self.only:
            self.chats[chat_id] = Chat(chat_id, title)
        self.write_status()
        return {"status": "done", "chat_id": chat_id, "title": title}

    # ---- one visit -------------------------------------------------------
    def visit(self, c: Chat):
        now = time.time()
        try:
            cg.visit_chat(self.page, c.id, self.rng)
            s = cg.status(self.page)
            time.sleep(2.5)
            s2 = cg.status(self.page)
        except Exception as e:
            self.fails += 1
            try:
                info = self.page.evaluate("() => [location.pathname, navigator.onLine, !!document.querySelector('[contenteditable]')]")
                cg.dump_page(self.page, f"visit-{c.id}")
            except Exception:
                info = "page unreachable"
            log("visit failed", c.title, "fails=%d" % self.fails, info, str(e).splitlines()[0][:120])
            c.next_visit = time.time() + self.rng.uniform(*REVISIT)
            if self.online():                               # the chat itself will not load (not our network): back off
                wait = BACKOFF[min(c.fail_streak, len(BACKOFF) - 1)]
                c.fail_streak += 1
                c.blocked_until = time.time() + wait * self.rng.uniform(0.9, 1.1)
                log("backoff", c.title, "streak=%d, next try in %.0f min" % (c.fail_streak, wait / 60))
                self.fails = 0
            elif self.fails >= 2:
                self.recover()
            return
        self.fails = 0
        c.fail_streak, c.blocked_until = 0, 0.0
        c.next_visit = time.time() + self.rng.uniform(*REVISIT)
        prev_visit, c.last_visit = c.last_visit, now
        log("seen", c.title, "idle=%s role=%s units=%d len=%d effort=%s draft=%r" % (s2["idle"], s2["role"], s2["nUnits"], s2["textLen"], s2["effort"], (s2["draft"] or "")[:20]))
        if s2["alerts"]:
            log("ALERT on", c.title, s2["alerts"])
        if not s2["idle"] or cg.reply_signature(s) != cg.reply_signature(s2):
            sig = str(sorted((b["l"], b["t"]) for b in s2["btns"]))
            if c.last_busy is None:
                log("busy", c.title, sig)
            if s2["idle"]:
                log("unstable", c.title, "sig1=%s sig2=%s" % (cg.reply_signature(s), cg.reply_signature(s2)))
            c.last_busy, c.due, c.sched_sig = now, None, None
            return
        if s2["role"] != "assistant":
            if not c.warned:
                log("skip", c.title, "last message is not from the assistant (role=%s)" % s2["role"])
                c.warned = True
            return
        c.warned = False
        if s2["effort"] in ("low", "medium", "high"):
            self.state.chat(c.id)["effort"] = s2["effort"]
        if not self.reply_matches(c, s2):
            self.explain_unverified(c, s2, "visit")
            c.last_busy, c.due, c.sched_sig = None, None, None
            return
        c.last_busy = None
        sig = cg.reply_signature(s2)
        if self.mode_of(c) == "manual":
            c.due = None
            return self.manual_visit(c, sig, now)
        if self.state.chat(c.id).get("reply_task", {}).get("pending"):
            self.capture(c, sig)
            if self.state.chat(c.id).get("reply_task", {}).get("pending"):
                return
        if sig != c.sched_sig:
            # finished somewhere between the last visit that saw it busy and now
            est = c.last_busy + (now - c.last_busy) / 2 if c.last_busy else now
            self.state.chat(c.id)["awaiting_since"] = None
            c.due = max(est + self.rng.uniform(*REACT_DELAY), now + self.rng.uniform(3, 10))
            c.sched_sig, c.last_busy = sig, None
            log("finished", c.title, "react in %.0fs" % (c.due - now), "iters=%d" % self.state.chat(c.id)["iters"])
        if c.due and now >= c.due:
            if s2["draft"]:
                log("draft in composer, postpone", c.title)
                c.due = now + 30
                return
            self.act(c)

    def pick_message(self) -> str:
        """Random continue-phrase, never one of the last 12 sent (any chat), so no chat sees the same wording twice in a row."""
        recent = self.__dict__.setdefault("recent_msgs", [])
        text = self.rng.choice([m for m in MESSAGES if m not in recent])
        recent.append(text)
        del recent[:-12]
        return text

    def act(self, c: Chat):
        st = self.state.chat(c.id)
        c.due = None
        if st["handoff_requested"]:
            return self.handoff(c)
        if st["iters"] >= ITERATIONS:
            text, kind = HANDOFF_REQUEST, "handoff-request"
        else:
            text, kind = self.pick_message(), "continue"
        try:
            log("read", c.title, cg.read_through(self.page, self.rng))      # look over what the agent did, scroll to the bottom
        except Exception as e:
            log("read-through failed", c.title, str(e)[:120])
        log("SEND", kind, c.title, repr(text), "(dry-run)" if self.dry else "")
        if self.dry:
            return
        try:
            s = cg.status(self.page)
            if not self.verified_answer(c, s):
                return
            self.begin_task(c, text, s)
            ok = cg.send_message(self.page, text, paste=True, rng=self.rng)
            if ok:
                sent = cg.status(self.page)
                ok = cg.matches_prompt(sent, st["reply_task"])
                if ok:
                    st["reply_task"]["user_key"] = sent["userKey"]
        except Exception as e:
            log("send failed", c.title, str(e)[:200]); return
        if not ok:
            log("send not confirmed", c.title); return
        if kind == "handoff-request":
            st["handoff_requested"] = True
        else:
            st["iters"] += 1
        c.sched_sig = None
        st["awaiting_since"] = None
        self.state.save()
        log("sent", kind, c.title, "iters=%d" % st["iters"])

    def handoff(self, c: Chat):
        st = self.state.chat(c.id)
        # The caller has verified the current reply; direct calls still use
        # the same guarded tail rather than an earlier assistant message.
        prompt = cg.extract_prompt(self.page)
        if not prompt or len(prompt) < 200:
            log("HANDOFF: prompt missing/too short, asking again later", c.title, len(prompt or ""))
            st["handoff_requested"] = False; st["iters"] = ITERATIONS
            self.state.save(); return
        new_title = cg.bump_title(c.title)
        log("HANDOFF", c.title, "->", new_title, "prompt chars:", len(prompt), "(dry-run)" if self.dry else "")
        if self.dry:
            return
        page = self.page
        try:
            mode = self.mode_of(c)
            pin = self.configured_mode(new_title, mode) == "auto"
            new_id, _ = self.spawn(prompt, new_title, pin=pin, inherited_mode=mode)
            if pin and cg.is_pinned(page, c.id):
                cg.unpin_chat(page, c.id)
                if cg.is_pinned(page, c.id):
                    raise RuntimeError("old chat still pinned")
        except Exception as e:
            log("HANDOFF FAILED:", c.title, str(e)[:300])
            st["handoff_error"] = str(e)[:200]
            try: page.screenshot(path=str(ROOT / "logs" / f"handoff-fail-{int(time.time())}.png"))
            except Exception: pass
            return
        st["retired"] = True
        self.state.save()
        self.chats.pop(c.id, None)
        log("HANDOFF DONE", c.title, "->", new_title, new_id)

    # ---- main loop ---------------------------------------------------------
    def run(self):
        self.page.goto(cg.HOME, wait_until="domcontentloaded", timeout=60000)
        time.sleep(3)
        self.check_session(force=True)
        try:
            self.page.wait_for_selector(cg.VCOMPOSER, timeout=60000)
        except Exception:
            self.check_session(force=True)
            raise
        time.sleep(2)
        while True:
            if STOP_FILE.exists():
                log("STOP file found, exiting"); return
            try:
                self.check_session()
                self.one_tab()
                if time.time() - self.loaded_at > 3 * 3600 and not any(c.due for c in self.chats.values()):
                    log("hourly-ish reload of home to drop cached chat views")
                    self.page.goto(cg.HOME, wait_until="commit", timeout=60000)
                    self.page.wait_for_selector(cg.VCOMPOSER, timeout=60000)
                    self.loaded_at = time.time()
                if not self.online():
                    self.fails += 1
                    log("offline, waiting")
                    time.sleep(self.rng.uniform(20, 40)); continue
                self.refresh_chats()
                self.write_status()
                self.process_inbox()
                c = self.pick()
                if c is None:
                    time.sleep(self.rng.uniform(2, 5)); continue
                self.visit(c)
                time.sleep(self.rng.uniform(*DWELL))
            except NeedHuman:
                raise
            except Exception as e:                      # never die on a flaky network or a page glitch
                log("loop error:", type(e).__name__, str(e).splitlines()[0][:150])
                self.fails += 1
                self.check_session(force=True)          # a signed-out page looks like a glitch from here
                time.sleep(self.rng.uniform(10, 20))


def mark_needs_human(why: str | None) -> None:
    """Put the reason into status.json so chats() shows it; Bot.write_status drops it on the next heartbeat."""
    try:
        d = json.loads(STATUS_FILE.read_text())
    except Exception:
        d = {"chats": {}, "pending": []}
    d["at"] = datetime.now().isoformat(timespec="seconds")
    d["needs_human"] = why
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    os.replace(tmp, STATUS_FILE)


def sign_in(why: str) -> bool:
    """Show a window on ChatGPT and wait until the owner has signed in (or passed the check), then close it.
    False when the STOP file appears meanwhile."""
    log("ChatGPT needs a person (%s): opening a visible window" % why)
    mark_needs_human(why)
    try:
        with launch(headless=False) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.goto(cg.HOME, wait_until="domcontentloaded", timeout=60000)
            except Exception as e:
                log("sign-in window: home did not load:", str(e).splitlines()[0][:150])
            while True:
                if STOP_FILE.exists():
                    log("STOP file found, exiting"); return False
                time.sleep(5)
                if not ctx.pages:
                    log("sign-in window closed before signing in; opening it again in %d min" % (SIGN_IN_RETRY // 60))
                    break
                page = ctx.pages[-1]
                if cg.session_state(page) == "ok":
                    log("signed in, hiding the window")
                    time.sleep(3)                   # let the site finish writing its cookies
                    mark_needs_human(None)
                    return True
    except Exception as e:                          # no display (a server): sign in with login.py where there is one
        log("cannot open the sign-in window (%s); trying again in %d min" % (str(e).splitlines()[0][:120], SIGN_IN_RETRY // 60))
    for _ in range(SIGN_IN_RETRY):
        if STOP_FILE.exists():
            log("STOP file found, exiting"); return False
        time.sleep(1)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", help="watch only the chat with this exact title")
    ap.add_argument("--show", action="store_true", help="keep the browser window visible (default: hidden until ChatGPT needs a sign-in)")
    a = ap.parse_args()
    show = a.show or os.environ.get("CHATGPT_AUTO_SHOW") == "1"
    log("start", "dry-run" if a.dry_run else "LIVE", "only=%s" % a.only, "window=%s" % ("visible" if show else "hidden"))
    while True:
        with launch(headless=not show) as ctx:
            try:
                Bot(ctx, a.dry_run, a.only).run()
                return
            except NeedHuman as e:
                why = str(e)
        if not sign_in(why):
            return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("interrupted")
