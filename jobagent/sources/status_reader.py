"""A model reads the email before any status is written from it.

The scanners find candidates with phrase rules, which are cheap and fast and
wrong in two ways that a list of phrases can never close:

  * wording nobody listed. "We will not be progressing your application",
    "your application was not retained" -- real rejections that left rows at
    'applied' for months.
  * wording whose meaning depends on the sentence around it. Lever's
    confirmation says "If you are not selected for this position, keep an eye
    on our jobs page"; a director wrote "we are currently past the
    initial interview phase"; your "thank you for your time" after a coffee
    chat reads exactly like the one after an interview. Each of these moved a
    row the wrong way, and a person reading the paragraph would not have.

So the rules still decide what to *look at*, and this decides what it
*means*. It answers in a fixed vocabulary, picks which of the candidate rows
the email is about, and must quote the sentence it relied on. The quote has
to appear in the email, or the verdict is discarded: a reason that is not in
the text is a guess.

Nothing is written on an unclear verdict, a disagreement, or a model that is
not available. Those are kept here and shown in the morning brief. A wrong
status is worse than a late one: a row wrongly closed stops outreach to a
live application, and a row wrongly marked 'interviewing' hides that nobody
ever called.

Each email is judged once. The verdict is kept against the email's id and
the set of rows it was asked about, so the three scheduled passes a day do
not pay for the same answer three times, and a new application at the same
firm (a changed set of rows) gets a fresh reading.
"""

import datetime
import json
import os
import re
from dataclasses import asdict, dataclass

from jobagent.core import storage
from jobagent.core import status as status_mod
from jobagent.sources import interview_signals

STORE = storage.location("status_reviews")

REJECTED = "rejected"                      # turned down, no interview
INTERVIEW_REJECTED = "interview_rejected"  # turned down after an interview
INTERVIEW = "interview"                    # an interview offered, scheduled or held
NETWORKING = "networking"                  # a conversation, not about a hiring decision
CONFIRMATION = "confirmation"              # application received; nothing decided
OTHER = "other"                            # about none of these rows, or none of the above
UNCLEAR = "unclear"

KINDS = (REJECTED, INTERVIEW_REJECTED, INTERVIEW, NETWORKING, CONFIRMATION,
         OTHER, UNCLEAR)

# How much of a message the model sees. Rejections are short; the cap is for
# the newsletter-length HTML some ATS templates send.
BODY_CHARS = 6000
THREAD_CHARS = 700
THREAD_MESSAGES = 8

SYSTEM = """You read one email from a job seeker's inbox and say what it \
means for their job applications. You are the last check before a \
spreadsheet of applications is changed, so precision matters more than \
coverage: if the email does not clearly say it, answer "unclear".

Answer with one of:
- "rejected": the employer declines this application, or says the role is \
filled, closed or cancelled, and there was no interview.
- "interview_rejected": the same, after the candidate had a real interview \
for the role (the email or the earlier thread shows one took place).
- "interview": an interview, phone screen or assessment for the role is \
offered, scheduled or has taken place.
- "networking": a conversation with someone at the firm (a coffee chat, an \
informational call, advice) that is not part of the hiring process for the \
application. A friendly "thanks for speaking with me" after such a chat is \
networking, not an interview.
- "confirmation": the application was received or is under review, nothing \
decided. Hypothetical wording ("if you are not selected...", "we will \
contact you to schedule an interview if...") is a confirmation, not a \
decision.
- "other": anything else, including an email about a different application \
than the rows listed.
- "unclear": you cannot tell.

Mail sent by the job seeker can show what happened (their own thank-you after \
an interview), but quoted text inside their mail is not a new decision.

Reply with only a JSON object, no prose:
{"kind": "...", "row": <the sheet row number this is about, or null>, \
"quote": "<the exact sentence from the email that decides it, copied \
verbatim>", "reason": "<one short sentence>"}"""


@dataclass
class Verdict:
    kind: str
    row: int | None
    quote: str
    reason: str
    asked: str = ""
    backend: str = ""

    @property
    def settled(self) -> bool:
        return self.kind not in (UNCLEAR,)


def enabled() -> bool:
    """STATUS_READER=off in .env turns the check off; the rules alone then
    decide, as they did before it existed."""
    return (os.environ.get("STATUS_READER") or "on").strip().lower() not in (
        "off", "0", "false", "no")


# --- what the model is shown -------------------------------------------------

def _text(msg: dict) -> str:
    body = msg.get("body") or msg.get("snippet") or ""
    body = re.sub(r"<style.*?</style>", " ", body, flags=re.S | re.I)
    body = re.sub(r"https?://\S+", "", body)
    return re.sub(r"\s+", " ", interview_signals.plain_text(body)).strip()


def _row_line(row: dict) -> str:
    applied = row.get("Applied Date") or row.get("Applied Draes") or "?"
    return (f"row {row['row_number']}: {row.get('Company', '')} -- "
            f"{row.get('Position', '')} (applied {applied}, "
            f"now {row.get('Status', '')})")


def build_prompt(msg: dict, rows: list[dict], thread: list[dict] | None = None,
                 proposed: str = "") -> str:
    parts = ["Applications this email might be about:"]
    parts += [f"  {_row_line(r)}" for r in rows]
    if proposed:
        parts.append(f"\nThe phrase rules suggested: {proposed}. Judge for "
                     f"yourself; they are often wrong.")
    earlier = [m for m in (thread or []) if m.get("id") != msg.get("id")]
    if earlier:
        parts.append("\nEarlier in the same thread, oldest first:")
        for m in earlier[-THREAD_MESSAGES:]:
            parts.append(f"  [{m.get('date', '')[:22]}] from {m.get('from', '')[:60]}"
                         f" -- {m.get('subject', '')[:90]}\n"
                         f"    {_text(m)[:THREAD_CHARS]}")
    parts.append(
        "\nThe email to judge:\n"
        f"From: {msg.get('from', '')}\n"
        f"Date: {msg.get('date', '')}\n"
        f"Subject: {msg.get('subject', '')}\n\n"
        f"{_text(msg)[:BODY_CHARS]}")
    return "\n".join(parts)


# --- reading the answer -------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def parse(raw: str, msg: dict, rows: list[dict],
          thread: list[dict] | None = None) -> Verdict:
    """The model's answer, checked. Anything that does not hold up becomes
    'unclear' rather than being trusted: an unknown kind, a row that was not
    offered, or a quote that is not in the mail it claims to quote."""
    match = re.search(r"\{.*\}", raw or "", re.S)
    try:
        data = json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        data = {}
    kind = str(data.get("kind") or "").strip().lower()
    quote = str(data.get("quote") or "").strip()
    reason = str(data.get("reason") or "").strip()[:200]
    try:
        row = int(data["row"]) if data.get("row") not in (None, "") else None
    except (TypeError, ValueError):
        row = None

    if kind not in KINDS:
        return Verdict(UNCLEAR, None, quote, f"unreadable answer: {raw[:80]!r}")
    if row is not None and row not in {r["row_number"] for r in rows}:
        return Verdict(UNCLEAR, None, quote, f"picked row {row}, which was not offered")
    if kind in (REJECTED, INTERVIEW_REJECTED, INTERVIEW):
        haystack = _norm(" ".join(_text(m) for m in [msg, *(thread or [])]))
        if not quote or _norm(quote) not in haystack:
            return Verdict(UNCLEAR, row, quote, "quote is not in the email")
        if row is None and len(rows) == 1:
            row = rows[0]["row_number"]
        if row is None:
            return Verdict(UNCLEAR, None, quote, "did not say which row")
    return Verdict(kind, row, quote, reason)


# --- the ledger ---------------------------------------------------------------

def _row_key(row: dict) -> str:
    return "|".join([row.get("Company", ""), row.get("Position", ""),
                     row.get("Applied Date") or row.get("Applied Draes") or ""])


def _cache_key(msg: dict, rows: list[dict]) -> str:
    return msg.get("id", "") + "#" + ";".join(sorted(_row_key(r) for r in rows))


def _load() -> dict:
    return storage.read(STORE, {}) or {}


def _remember(key: str, msg: dict, rows: list[dict], verdict: Verdict,
              source: str) -> None:
    entry = {
        **asdict(verdict),
        "msg_id": msg.get("id", ""),
        "subject": (msg.get("subject") or "")[:140],
        "from": (msg.get("from") or "")[:80],
        "date": msg.get("date", ""),
        "rows": [_row_line(r) for r in rows],
        # The chosen row's status when asked: a rejection read against a row
        # that is already closed needs nothing from you.
        "row_status": next((r.get("Status", "") for r in rows
                            if r["row_number"] == verdict.row), ""),
        "source": source,
        "applied": False,
    }

    def put(data):
        data[key] = entry
        return data

    storage.update(STORE, put, {}, indent=1, sort_keys=True)


def mark_applied(msg: dict, rows: list[dict]) -> None:
    """Record that the sheet was changed from this verdict, so it stops
    showing as a question in the brief."""
    key = _cache_key(msg, rows)

    def put(data):
        if key in data:
            data[key]["applied"] = True
        return data

    storage.update(STORE, put, {}, indent=1, sort_keys=True)


# --- the one call -------------------------------------------------------------

def judge(msg: dict, rows: list[dict], thread=None,
          proposed: str = "", source: str = "", respond=None) -> Verdict | None:
    """What this email means for these rows, or None if no model answered.

    `respond` is llm.respond unless a test passes its own. A failure is not
    remembered, so the next pass asks again.
    """
    if not rows:
        return None
    key = _cache_key(msg, rows)
    cached = _load().get(key)
    if cached:
        return Verdict(cached["kind"], cached.get("row"), cached.get("quote", ""),
                       cached.get("reason", ""), cached.get("asked", ""),
                       cached.get("backend", ""))
    if respond is None:
        from jobagent.sources import llm
        if not llm.available():
            return None
        respond = llm.respond
    # The thread can be passed as a callable, so a cached verdict costs no
    # Gmail call.
    if callable(thread):
        thread = thread()
    try:
        raw = respond(SYSTEM, build_prompt(msg, rows, thread, proposed),
                      effort="medium", max_attempts=2)
    except Exception as exc:
        print(f"    status reader failed ({str(exc)[:100]}); nothing written for "
              f"\"{(msg.get('subject') or '')[:50]}\"", flush=True)
        return None
    verdict = parse(raw, msg, rows, thread)
    verdict.asked = datetime.date.today().isoformat()
    try:
        from jobagent.sources import llm
        verdict.backend = llm.last_used
    except Exception:
        pass
    _remember(key, msg, rows, verdict, source)
    return verdict


def note(verdict: Verdict, when: str) -> str:
    """The Result-column note for a change made on this verdict."""
    label = {REJECTED: "Rejected", INTERVIEW_REJECTED: "Rejected after interview",
             INTERVIEW: "Interview"}.get(verdict.kind, verdict.kind)
    quote = verdict.quote if len(verdict.quote) <= 160 else verdict.quote[:157] + "..."
    return f"{label} {when}: \"{quote}\""


def questions(days: int = 14, today: datetime.date | None = None) -> list[dict]:
    """Verdicts that did not become a sheet change, recent first: the reader
    was unsure, or it disagreed with the rules. These are for you to look at."""
    today = today or datetime.date.today()
    since = (today - datetime.timedelta(days=days)).isoformat()
    out = []
    for entry in _load().values():
        if entry.get("applied") or (entry.get("asked") or "") < since:
            continue
        if entry.get("kind") in (CONFIRMATION, NETWORKING, OTHER):
            # Settled, and settled as "nothing to change". The rules were
            # wrong; the reader caught it. Not a question for you.
            continue
        closed = status_mod.normalize(entry.get("row_status", "")) in (
            status_mod.REJECTED, status_mod.INTERVIEW_REJECTED)
        if entry.get("kind") in (REJECTED, INTERVIEW_REJECTED) and closed:
            continue
        out.append({k: entry.get(k) for k in
                    ("asked", "kind", "row", "quote", "reason", "subject",
                     "from", "rows", "source")})
    return sorted(out, key=lambda e: e.get("asked") or "", reverse=True)
