"""ChatGPT web UI operations (selectors verified against the live UI on 2026-11-29).

The SPA keeps hidden copies of every chat it showed (composer, messages), so every query here is
restricted to VISIBLE elements; never take the first match of a bare selector.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import random
import re
import time
from pathlib import Path

from humantype import insert_paragraphs, type_human
from runtime_paths import ROOT

HOME = "https://chatgpt.com/"
COMPOSER = '[contenteditable="true"][role="textbox"][aria-label="Ask ChatGPT"]'
MIN_GAP = 25.0           # seconds between two messages we send (any chat), so the account never looks like a burst
_last_sent = [0.0]
VCOMPOSER = COMPOSER + " >> visible=true"
PINNED_LINKS = '[data-sidebar-project-container-id="pinned"] a[href^="/c/"]'
IDLE_LABELS = {"Start Voice", "Send", "Send prompt"}
TOP_EFFORT = "high"        # slider has 3 stops (none, medium, high); "high" is the far right = maximum in this UI
log = logging.getLogger("bot")

VIS = "const vis = (e) => !!(e.offsetWidth || e.offsetHeight);"

STATUS_JS = """(sel) => {
  %s
  const comp = [...document.querySelectorAll(sel)].filter(vis)[0] || null;
  const root = comp ? (comp.closest('form') || comp.parentElement) : null;
  const trail = root ? root.querySelector('[data-composer-trailing-controls]') : null;
  const btns = trail ? [...trail.querySelectorAll('button')].map(b => ({l: b.getAttribute('aria-label') || '', t: b.getAttribute('data-testid') || '', d: b.getAttribute('aria-disabled') === 'true' || b.disabled})) : [];
  const units = [...document.querySelectorAll('[data-chatgpt-search-unit-key]')].filter(vis).filter(e => /:(user|assistant)$/.test(e.getAttribute('data-chatgpt-search-unit-key')));
  const last = units[units.length - 1];
  const users = units.filter(e => e.getAttribute('data-chatgpt-search-unit-key').endsWith(':user'));
  const user = users[users.length - 1];
  const role = last ? last.getAttribute('data-chatgpt-search-unit-key').split(':').pop() : null;
  const txt = last ? last.innerText : '';
  const eff = root ? root.querySelector('[data-selected-reasoning-effort]') : null;
  return {lastKey: last ? last.getAttribute('data-chatgpt-search-unit-key') : null,
          userKey: user ? user.getAttribute('data-chatgpt-search-unit-key') : null,
          userText: user ? user.innerText : '',
          unitKeys: units.map(e => e.getAttribute('data-chatgpt-search-unit-key')),
          composer: !!comp, draft: comp ? comp.innerText.replace(/\\n$/, '').trim() : null, btns, nUnits: units.length, role,
          textLen: txt.length, textTail: txt.slice(-80), effort: eff ? eff.dataset.selectedReasoningEffort : null, path: location.pathname,
          alerts: [...document.querySelectorAll('[role=alert]')].filter(vis).map(e => e.innerText.slice(0, 100))};
}""" % VIS

PINNED_JS = """() => [...document.querySelectorAll('[data-sidebar-project-container-id="pinned"] a[href^="/c/"]')]
  .map(a => ({id: a.getAttribute('href').split('/c/')[1], title: a.getAttribute('aria-label')}))"""

IMAGES_JS = """() => {
  %s
  const units = [...document.querySelectorAll('[data-chatgpt-search-unit-key$=":assistant"]')].filter(vis);
  const u = units[units.length - 1]; if (!u) return [];
  const imgs = [...u.querySelectorAll('[data-testid=generated-image-gallery] img, img[alt^="Generated image"]')];
  return [...new Set(imgs)].map(i => ({src: i.currentSrc || i.src, w: i.naturalWidth, h: i.naturalHeight}))
    .filter(i => i.src && i.w > 0);
}""" % VIS

FETCH_JS = """async (src) => {
  const r = await fetch(src, {credentials: 'include'});
  if (!r.ok) return {ok: false, status: r.status};
  const blob = await r.blob();
  const url = await new Promise((res, rej) => { const f = new FileReader(); f.onload = () => res(String(f.result)); f.onerror = () => rej(String(f.error)); f.readAsDataURL(blob); });
  return {ok: true, type: blob.type, b64: url.slice(url.indexOf(',') + 1)};
}"""

IMAGE_SIGS = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp", b"GIF8": ".gif"}

LAST_ASSISTANT_JS = """() => {
  %s
  const units = [...document.querySelectorAll('[data-chatgpt-search-unit-key]')].filter(vis)
    .filter(e => /:(user|assistant)$/.test(e.getAttribute('data-chatgpt-search-unit-key')));
  const u = units[units.length - 1];
  if (!u || !u.getAttribute('data-chatgpt-search-unit-key').endsWith(':assistant')) return null;
  const user = units.filter(e => e.getAttribute('data-chatgpt-search-unit-key').endsWith(':user')).pop();
  const codes = [...u.querySelectorAll('pre')].map(p => (p.querySelector('code') || p).innerText).sort((a, b) => b.length - a.length);
  return {key: u.getAttribute('data-chatgpt-search-unit-key'),
    userKey: user ? user.getAttribute('data-chatgpt-search-unit-key') : null,
    code: codes[0] || null, full: u.innerText.replace(/^ChatGPT said:\\s*/, '').trim()};
}""" % VIS

UNIT_KEYS_JS = """() => { %s return [...document.querySelectorAll('[data-chatgpt-search-unit-key]')].filter(vis).map(e => e.getAttribute('data-chatgpt-search-unit-key')); }""" % VIS

COMPOSER_TEXT_JS = """(sel) => { %s const c = [...document.querySelectorAll(sel)].filter(vis)[0]; return c ? c.innerText.trim() : null; }""" % VIS


RETRY_JS = """() => {
  %s
  const re = /^\\s*(try again|попробовать снова|попробовать еще раз|попробовать ещё раз)\\s*$/i;
  const b = [...document.querySelectorAll('button, a, [role=button]')].filter(vis).find(e => re.test(e.innerText || ''));
  if (!b) return null;
  const r = b.getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2};
}""" % VIS


SESSION_JS = """async () => {
  if (/just a moment|attention required|verify you are human/i.test(document.title || '')
      || document.querySelector('#challenge-form, iframe[src*="challenges.cloudflare.com"]')) return 'challenge';
  if (!/(^|\\.)chatgpt\\.com$/.test(location.hostname)) return 'login';
  try {
    const r = await fetch('/api/auth/session', {credentials: 'include', cache: 'no-store'});
    if (!r.ok) return null;
    const j = await r.json();
    return j && j.user ? 'ok' : 'login';
  } catch (e) { return null; }
}"""


def session_state(page) -> str | None:
    """'ok' when signed in, 'login' when signed out, 'challenge' on a bot-check page, None when unknown.
    Only the verdict leaves the page: the session JSON carries a token and is never returned."""
    try:
        r = page.evaluate(SESSION_JS)
    except Exception:
        return None
    return r if r in ("ok", "login", "challenge") else None


def needs_human(page) -> str | None:
    """'login' or 'challenge' when only a person can go on; None when signed in or unknown."""
    s = session_state(page)
    return s if s in ("login", "challenge") else None


def click_try_again(page) -> bool:
    """ChatGPT sometimes shows 'could not load this chat, try later' with a Try again button: click it like a person."""
    p = page.evaluate(RETRY_JS)
    if not p:
        return False
    page.mouse.move(p["x"] + random.uniform(-6, 6), p["y"] + random.uniform(-3, 3))
    time.sleep(random.uniform(0.3, 0.8))
    page.mouse.click(p["x"], p["y"])
    log.warning("clicked Try again")
    return True


def wait_for(page, js: str, arg=None, timeout: float = 30.0, poll: float = 0.5, what: str = "condition", retry: list | None = None) -> None:
    """Poll a JS predicate with evaluate (no rAF / actionability machinery). retry=[n]: press 'Try again' when the page
    shows it, at most n times in total (the counter is shared and decremented)."""
    start = time.time(); end = start + timeout; last_try = start
    while time.time() < end:
        if page.evaluate(js, arg):
            return
        if retry and retry[0] > 0 and time.time() - last_try > 6:
            last_try = time.time()
            try:
                if click_try_again(page):
                    retry[0] -= 1
            except Exception:
                pass
        time.sleep(poll)
    raise TimeoutError(f"timed out after {timeout:.0f}s waiting for {what}")


def prompt_digest(text: str) -> str:
    """Digest normalized visible prompt; no prompt body is persisted in state."""
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


# The chat view of a long message can drop a ``` line of the prompt (seen 2026-12-05 on
# a 37k-char prompt), so its exact digest never matches. The loose digest ignores
# code-fence markers only; every other character still has to match.
FENCE = re.compile(r"```[\w+.#-]*")


def loose_digest(text: str) -> str:
    return prompt_digest(FENCE.sub(" ", text))


def task_digests(text: str) -> dict:
    return {"prompt_sha256": prompt_digest(text), "prompt_loose": loose_digest(text)}


def user_clean(text: str) -> str:
    # The accessible message wrapper includes the ordinary UI heading.
    clean = re.sub(r"^(?:You said:|Вы сказали:)\s*", "", text.strip(), count=1)
    # Observed full prompt followed by the expanded/collapsed UI affordance.
    # Never accept a truncated prefix: the remaining digest must match exactly.
    clean = re.sub(r"\s+…\s+Show more$", "", clean)
    # A long message that status() expanded ends with the collapse control.
    return re.sub(r"\s+Show less$", "", clean)


def user_digest(text: str) -> str:
    return prompt_digest(user_clean(text))


def matches_prompt(s: dict, task: dict) -> bool:
    same = s.get("userHash") == task.get("prompt_sha256") or (
        bool(task.get("prompt_loose")) and s.get("userHashLoose") == task["prompt_loose"])
    return bool(s.get("userKey") and s["userKey"] != task.get("before_user_key")
                and (not task.get("user_key") or s["userKey"] == task["user_key"])
                and same)


def reply_signature(s: dict) -> tuple:
    return (s.get("lastKey"), s.get("userKey"), s.get("textLen"))


# ChatGPT collapses a long user message to its first lines plus "Show more", so
# its digest cannot match. Expand it (as a person would) and read it again.
EXPAND_USER_JS = """() => {
  %s
  const users = [...document.querySelectorAll('[data-chatgpt-search-unit-key$=":user"]')].filter(vis);
  const u = users[users.length - 1]; if (!u) return false;
  const b = [...u.querySelectorAll('button, [role=button]')].filter(vis).filter(e => /^show more$/i.test((e.innerText || '').trim())).pop();
  if (!b) return false;
  b.click();
  return true;
}""" % VIS


def status(page) -> dict:
    s = page.evaluate(STATUS_JS, COMPOSER)
    if re.search(r"Show more\s*$", s.get("userText", "")) and page.evaluate(EXPAND_USER_JS):
        time.sleep(0.6)
        s = page.evaluate(STATUS_JS, COMPOSER)
    tail = s.get("userText", "")
    s["userTail"], s["userLen"] = tail[-24:], len(tail)
    if os.environ.get("CHATGPT_AUTO_DIAG"):      # opt-in: keep the raw text to explain a digest mismatch
        s["userRaw"] = tail
    s["idle"] = bool(s["composer"]) and any(b["l"] in IDLE_LABELS and not b["d"] for b in s["btns"]) \
        and not any(re.search("stop", b["l"] + b["t"], re.I) for b in s["btns"])
    clean = user_clean(s.pop("userText", ""))
    s["userHash"], s["userHashLoose"] = prompt_digest(clean), loose_digest(clean)
    return s


TRY_AGAIN_CLICKS = 3      # per visit, in total; after that the bot backs off (see bot.BACKOFF)


def visit_chat(page, chat_id: str, rng: random.Random | None = None) -> None:
    """Open a fresh document, then settle at the conversation end.

    Sidebar SPA navigation has returned older mounted message windows while
    reporting the correct route and an idle composer. A full navigation drops
    those cached windows; never click a retry/generate button during reading.
    """
    if not re.fullmatch(r"[0-9a-zA-Z-]+", chat_id):
        raise ValueError("invalid chat id")
    page.goto(f"{HOME}c/{chat_id}", wait_until="domcontentloaded", timeout=60000)
    wait_for(page, "(id) => location.pathname === '/c/' + id", chat_id, 30, what="chat url")
    wait_for(page, "(sel) => { %s return [...document.querySelectorAll(sel)].some(vis); }" % VIS,
             COMPOSER, 60, what="visible composer")
    wait_for(page, "() => { %s return [...document.querySelectorAll('[data-chatgpt-search-unit-key]')].some(vis); }" % VIS,
             timeout=45, what="this chat's messages")
    if not settle_tail(page):
        raise TimeoutError("conversation tail did not settle")
    if page.evaluate("() => location.pathname") != f"/c/{chat_id}":
        raise RuntimeError("conversation route changed")


TAIL_SCROLL_JS = """() => {
  %s
  const u = [...document.querySelectorAll('[data-chatgpt-search-unit-key]')].filter(vis).pop();
  if (!u) return null;
  for(let e=u; e && e!==document.documentElement; e=e.parentElement) {
    const s=getComputedStyle(e);
    if (/(auto|scroll)/.test(s.overflowY) && e.scrollHeight>e.clientHeight+4) {
      e.scrollTop=e.scrollHeight;
      return {height:e.scrollHeight, top:e.scrollTop, client:e.clientHeight};
    }
  }
  return {height:0,top:0,client:0};
}""" % VIS


def settle_tail(page, attempts=8) -> bool:
    previous = None
    for _ in range(attempts):
        pos = page.evaluate(TAIL_SCROLL_JS)
        time.sleep(.8)
        s = status(page)
        sig = (s.get("lastKey"), s.get("userKey"), s.get("nUnits"), s.get("idle"),
               pos.get("height") if pos else None)
        if (pos is not None and pos["height"] - pos["top"] - pos["client"] <= 8
                and sig == previous and s.get("lastKey") and s.get("userKey")):
            return True
        previous = sig
    return False


SCROLL_JS = """() => {
  %s
  const units = [...document.querySelectorAll('[data-chatgpt-search-unit-key]')].filter(vis);
  const asst = units.filter(u => u.getAttribute('data-chatgpt-search-unit-key').endsWith(':assistant'));
  const last = asst[asst.length - 1] || units[units.length - 1];
  if (!last) return null;
  let e = last;
  while (e && e !== document.documentElement) {
    const cs = getComputedStyle(e);
    if (/(auto|scroll)/.test(cs.overflowY) && e.scrollHeight > e.clientHeight + 4) break;
    e = e.parentElement;
  }
  if (!e || e === document.documentElement) return null;
  const r = e.getBoundingClientRect();
  const lr = last.getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2, top: e.scrollTop, h: e.clientHeight, sh: e.scrollHeight,
          lastStart: lr.top - r.top + e.scrollTop};
}""" % VIS


def _settle(page, timeout: float = 8.0) -> dict | None:
    """Wait until the scroller's height stops changing (lazy-rendered history), then return its state."""
    s, last, since, end = page.evaluate(SCROLL_JS), None, time.time(), time.time() + timeout
    while s and time.time() < end:
        if s["sh"] != last:
            last, since = s["sh"], time.time()
        elif time.time() - since >= 1.5:
            break
        time.sleep(0.4)
        s = page.evaluate(SCROLL_JS)
    return s


def read_through(page, rng: random.Random | None = None, max_seconds: float = 40.0) -> dict:
    """Look the chat over like a person before replying: reach the bottom, go back to where the agent's last answer
    starts (at most ~4 screens up), then scroll down in uneven wheel steps with pauses to the bottom.
    Sends nothing, edits nothing."""
    rng = rng or random.Random()
    t0 = time.time()
    s = _settle(page)
    if not s:
        return {"scrolled": False}
    page.mouse.move(s["x"] + rng.uniform(-80, 80), s["y"] + rng.uniform(-60, 60))
    time.sleep(rng.uniform(0.3, 0.8))
    jumps = 0
    while s and s["sh"] - s["top"] - s["h"] > 8 and jumps < 40 and time.time() - t0 < 25:      # fast: to the bottom
        page.mouse.wheel(0, rng.uniform(1200, 2200))
        time.sleep(rng.uniform(0.12, 0.3))
        s = page.evaluate(SCROLL_JS); jumps += 1
    s = _settle(page, 4.0)
    time.sleep(rng.uniform(0.5, 1.2))
    up_to = max(0.0, s["lastStart"] - rng.uniform(60, 160))
    up_to = max(up_to, s["top"] - 4 * s["h"])
    ups = 0
    while s and s["top"] > up_to + 20 and ups < 30:                                           # back up to the answer
        page.mouse.wheel(0, -min(s["top"] - up_to, rng.uniform(500, 900)))
        time.sleep(rng.uniform(0.15, 0.35))
        s = page.evaluate(SCROLL_JS); ups += 1
    time.sleep(rng.uniform(0.6, 1.4))
    t1, down = time.time(), 0
    while s and s["sh"] - s["top"] - s["h"] > 8 and down < 40 and time.time() - t1 < max_seconds:   # read down
        page.mouse.wheel(0, rng.uniform(220, 520))
        time.sleep(rng.uniform(0.5, 1.6))
        s = page.evaluate(SCROLL_JS); down += 1
    time.sleep(rng.uniform(0.5, 1.5))
    return {"scrolled": True, "jumps": jumps, "up": ups, "down": down, "seconds": round(time.time() - t0, 1),
            "at_bottom": bool(s) and s["sh"] - s["top"] - s["h"] <= 8}


def pinned(page) -> list[dict]:
    return page.evaluate(PINNED_JS)


def last_assistant(page) -> dict | None:
    return page.evaluate(LAST_ASSISTANT_JS)


def extract_prompt(page) -> str | None:
    """The continuation prompt out of the last assistant message: the big code block if there is one, else the whole text."""
    m = last_assistant(page)
    if not m:
        return None
    full, code = m["full"], m["code"]
    if code and len(code) >= 200 and len(code) >= 0.5 * len(full):
        return code.strip()
    return full


def bump_title(title: str) -> str:
    """'draft3' -> 'draft4', 'notes 4' -> 'notes 5', 'ideas' -> 'ideas 2'."""
    m = re.match(r"^(.*?)(\d+)\s*$", title)
    if m:
        return f"{m.group(1)}{int(m.group(2)) + 1}"
    return f"{title} 2"


def clear_draft(page) -> None:
    """Empty the visible composer (select all, delete). Only for a draft we know is ours and stuck."""
    page.locator(VCOMPOSER).first.click()
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")
    time.sleep(0.5)


def insert_checked(page, text: str) -> None:
    """Insert text into the empty composer, then check the composer holds that text before anyone presses Enter.

    A line-by-line insert of a long prompt takes minutes, and meanwhile the page has put an older copy of the
    draft back into the composer (seen 2026-12-05: sent messages held the prompt's first 12-15k characters up to
    four times, then the rest). A composer that holds more than the prompt is cleared and filled again; after
    three tries nothing is sent. Small differences (how the composer shows markup) are sent as before."""
    want = len(" ".join(text.split()))
    for attempt in range(1, 4):
        insert_paragraphs(page, text)
        got = page.evaluate(COMPOSER_TEXT_JS, COMPOSER) or ""
        if prompt_digest(got) == prompt_digest(text) or loose_digest(got) == loose_digest(text):
            return
        n = len(" ".join(got.split()))
        if n <= want * 1.02:
            log.warning("composer text differs a little from the prompt (%d vs %d chars); sending", n, want)
            return
        log.warning("composer holds %d chars for a %d-char prompt (an old draft came back), try %d: clearing", n, want, attempt)
        clear_draft(page)
        if page.evaluate(COMPOSER_TEXT_JS, COMPOSER):
            break
    raise RuntimeError("the composer kept extra text; not sending")


def pace() -> None:
    """Wait until MIN_GAP seconds have passed since our last sent message."""
    left = _last_sent[0] + MIN_GAP - time.time()
    if left > 0:
        log.info("pace: waiting %.0f s before the next message", left)
        time.sleep(left)


def send_message(page, text: str, *, paste: bool = False, rng: random.Random | None = None) -> bool:
    """Type (or paste) text into the visible composer and press Enter. True if the message went out."""
    rng = rng or random.Random()
    pace()
    page.locator(VCOMPOSER).first.click()
    if page.evaluate(COMPOSER_TEXT_JS, COMPOSER):
        return False                       # somebody's draft: never overwrite it
    before = status(page)
    expected = {"before_user_key": before.get("userKey"), **task_digests(text)}
    if paste:
        insert_checked(page, text)
    else:
        type_human(page, text, rng)
    time.sleep(rng.uniform(0.4, 1.6))      # reread before sending
    page.keyboard.press("Enter")
    _last_sent[0] = time.time()
    for _ in range(20):
        time.sleep(1)
        s = status(page)
        if matches_prompt(s, expected) and not s["draft"]:
            return True
    return False


def _effort(page):
    return page.evaluate("() => { %s const e = [...document.querySelectorAll('[data-selected-reasoning-effort]')].filter(vis)[0]; return e ? e.dataset.selectedReasoningEffort : null; }" % VIS)


def read_best(page, model: str = "GPT-6.2") -> dict:
    """Read-only check of the composer pill: effort at the top of the scale. The model is not shown on the pill; it is
    verified once by setup_best.py and by the checked radio when configure_best runs."""
    effort = _effort(page)
    return {"model": model, "model_ok": None, "slider": None, "effort": effort, "ok": effort == TOP_EFFORT}


def configure_best(page, model: str = "GPT-6.2") -> dict:
    """On the composer of a fresh chat: pick the model and push Thinking effort to the far right of the slider.

    Returns what the UI reports; ok is True only if the model is checked and the slider sits on its last position.
    """
    pill = "[data-composer-model-picker] button >> visible=true"
    page.locator(pill).first.click()
    time.sleep(0.9)
    radio = page.locator('[role=menuitemradio] >> visible=true').filter(has_text=model).first
    model_ok = False
    if radio.count():
        if radio.get_attribute("aria-checked") != "true":
            radio.click()
            time.sleep(0.8)
            page.locator(pill).first.click()          # the menu closes after a pick: reopen for the slider
            time.sleep(0.9)
            radio = page.locator('[role=menuitemradio] >> visible=true').filter(has_text=model).first
        model_ok = radio.count() > 0 and radio.get_attribute("aria-checked") == "true"
    slider = page.locator("[role=slider]").first
    slider.focus()
    for _ in range(4):                                  # more presses than positions: it stops at the end
        page.keyboard.press("ArrowRight")
        time.sleep(0.35)
    now, top = slider.get_attribute("aria-valuenow"), slider.get_attribute("aria-valuemax")
    effort = _effort(page)
    page.keyboard.press("Escape")
    time.sleep(0.4)
    return {"model": model, "model_ok": model_ok, "slider": f"{now}/{top}", "effort": effort,
            "ok": model_ok and now is not None and now == top}


def row(page, chat_id: str):
    return page.locator(f'[data-sidebar-archive-chatgpt-id="{chat_id}"]').first


def row_count(page, chat_id: str) -> int:
    return page.locator(f'[data-sidebar-archive-chatgpt-id="{chat_id}"]').count()


def row_title(page, chat_id: str) -> str | None:
    r = row(page, chat_id)
    return r.get_attribute("aria-label") if r.count() else None


def _menu_click(page, chat_id: str, item: str) -> None:
    r = row(page, chat_id)
    r.hover()
    time.sleep(0.4)
    r.locator('button[aria-label="Chat actions"]').click()
    time.sleep(0.7)
    page.get_by_role("menuitem").filter(has_text=item).first.click()
    time.sleep(0.8)


def focused_element(page) -> dict | None:
    """Tag, role and editability of the element that has keyboard focus."""
    return page.evaluate("""() => { const e = document.activeElement;
        return e ? {tag: e.tagName, editable: !!e.isContentEditable, id: e.id || ''} : null; }""")


def rename_chat(page, chat_id: str, new_title: str) -> None:
    _menu_click(page, chat_id, "Rename")
    # Type only into the rename field. A missed menu click leaves focus on the message box, and typing there
    # followed by Enter would send the title to the chat as a message.
    focus = focused_element(page)
    if not focus or focus.get("tag") != "INPUT":
        page.keyboard.press("Escape")
        raise RuntimeError(f"rename field not focused: {focus!r}")
    page.keyboard.press("Meta+a")
    type_human(page, new_title)
    time.sleep(0.5)
    page.keyboard.press("Enter")
    time.sleep(1.2)


def pin_chat(page, chat_id: str) -> None:
    _menu_click(page, chat_id, "Pin")


def unpin_chat(page, chat_id: str) -> None:
    r = row(page, chat_id)
    r.hover()
    time.sleep(0.4)
    r.locator('button[aria-label="Unpin chat"]').click()
    time.sleep(1.0)


def is_pinned(page, chat_id: str) -> bool:
    return page.locator(f'[data-sidebar-project-container-id="pinned"] [data-sidebar-archive-chatgpt-id="{chat_id}"]').count() > 0


def create_chat(page, prompt: str, rng: random.Random | None = None) -> tuple[str, dict]:
    """Fresh chat on GPT-6.2 at maximum effort: paste the prompt, send. Returns (new chat id, settings the UI showed)."""
    rng = rng or random.Random()
    page.goto(HOME, wait_until="commit", timeout=60000)      # full load: no stale hidden composers
    wait_for(page, "(sel) => { %s return [...document.querySelectorAll(sel)].some(vis); }" % VIS, COMPOSER, 60, what="home composer")
    time.sleep(2.5)
    cfg = read_best(page)                  # normal path: the account default is already GPT-6.2 + max effort, do not touch the picker
    if not cfg["ok"]:
        log.warning("home default is not best (%s): fixing once", cfg)
        cfg = configure_best(page)
        if not cfg["ok"]:
            raise RuntimeError(f"could not set best model / max effort, not sending: {cfg}")
    pace()
    page.locator(VCOMPOSER).first.click()
    if page.evaluate(COMPOSER_TEXT_JS, COMPOSER):
        clear_draft(page)                  # a draft the home page kept from an earlier visit: never send it along
    insert_checked(page, prompt)
    time.sleep(rng.uniform(2.0, 6.0))      # skim the pasted text
    page.keyboard.press("Enter")
    _last_sent[0] = time.time()
    for _ in range(90):
        time.sleep(1)
        m = re.match(r"^/c/([0-9a-f-]{20,})", page.evaluate("() => location.pathname"))
        if m:
            return m.group(1), cfg
    raise RuntimeError("new chat url did not appear")


def dump_page(page, name: str) -> None:
    """Save the page HTML and a screenshot to logs/dump-<name>.{html,png} for diagnosing a failed step."""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:80]
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    try:
        (logs / f"dump-{safe}.html").write_text(page.content(), encoding="utf-8")
    except Exception as e:
        log.warning("dump html failed: %s", str(e).splitlines()[0][:120])
    try:
        page.screenshot(path=str(logs / f"dump-{safe}.png"))
    except Exception as e:
        log.warning("dump screenshot failed: %s", str(e).splitlines()[0][:120])


def last_images(page) -> list[dict]:
    """Pictures in the last assistant answer: [{src, w, h}] (src is a blob: URL inside the session)."""
    return page.evaluate(IMAGES_JS)


def image_ext(data: bytes) -> str | None:
    for sig, ext in IMAGE_SIGS.items():
        if data.startswith(sig):
            return ext
    return None


def download_images(page, dest: Path) -> list[dict]:
    """Save every picture of the last answer as original bytes to dest/NN.ext (in-page fetch, then element screenshot).
    Returns [{file, how}] for the pictures that were saved."""
    out = []
    for img in last_images(page):
        how, data = None, None
        try:
            r = page.evaluate(FETCH_JS, img["src"])
            if r.get("ok"):
                data, how = base64.b64decode(r["b64"]), "fetch"
        except Exception as e:
            log.info("in-page fetch failed: %s", str(e).splitlines()[0][:120])
        if not data or not image_ext(data):
            try:
                el = page.locator(f'img[src="{img["src"]}"]').first
                data, how = el.screenshot(type="png"), "screenshot"
            except Exception as e:
                log.warning("picture not saved: %s", str(e).splitlines()[0][:120])
                continue
        ext = image_ext(data) or ".png"
        dest.mkdir(parents=True, exist_ok=True)
        f = dest / f"{len(out) + 1:02d}{ext}"
        f.write_bytes(data)
        out.append({"file": str(f), "how": how})
    return out
