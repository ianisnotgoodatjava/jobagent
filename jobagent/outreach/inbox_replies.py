"""Important mail that wants an answer gets a reply drafted under it.

open_loops finds threads where the ball is in his court, but only threads he
started, and it only reports them. This answers them, and the mail he did not
start too: a recruiter writing first to ask for times, a hiring manager
asking a question, anything Gmail itself marks important from a person.

Nothing is sent. Each reply is an unsent draft inside the thread it answers,
so it sits under the message in Gmail and he reviews and sends it.

Which mail gets a draft. Every rule but the last is decided from Gmail, so a
re-run asks nothing twice:

  where      in the inbox, inside the window, and not Promotions, Social or
             Forums. A thread he has archived is a thread he has dealt with.
  whose      the last real message is someone else's, from a person: not a
             no-reply sender, an autoresponder, a calendar response or a
             mailing list (List-Unsubscribe, Precedence: bulk).
  pending    no draft of his already sits in the thread.
  seen       not judged on an earlier run (data/reply_drafts.json). A draft
             he deleted is a draft he did not want, so it is not rewritten.
  2026       nothing dated before 2026, like the rest of the project.
  why        it asks something (open_loops.needs_reply), it invites him to
             interview (interview_signals.invite_evidence), or Gmail marked
             it important or starred and it is addressed to him by name.
  the model  makes the final call -- "skip" is a real answer, for a rejection,
             an FYI, a thread that closes itself -- and writes the reply.

Where only he knows the answer -- which times work, a document, a decision --
the draft carries a gap in double brackets, [[like this]], rather than a
guess. The run lists every draft with a gap, so none goes out half-filled.
"""

import datetime
import re
import sys

from jobagent.core import sender_profile, storage
from jobagent.core.config import ME_RE
from jobagent.outreach import open_loops, reply_labels
from jobagent.sources import interview_signals
from jobagent.store import gmail_client

LEDGER = storage.location("reply_drafts")
CUTOFF = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)

# Gmail's tabs for mail nobody needs to answer. Updates is left in: recruiter
# mail from an ATS-linked address often lands there, and the person tests
# below keep the receipts out.
QUERY = ("in:inbox newer_than:{days}d -from:me "
         "-category:promotions -category:social -category:forums")

PLACEHOLDER_RE = re.compile(r"\[\[[^\]]{1,120}\]\]")

SYSTEM = """You draft ONE reply for {SENDER_NAME} to the last message in an \
email thread. He reviews it and sends it himself, so it must be ready to send \
except where only he knows the answer.

First decide whether the message needs an answer from him at all.
Answer "skip" for: a rejection, a newsletter or announcement, an FYI that asks \
nothing, a thread the other person has just closed politely ("thanks, best of \
luck"), anything automated, anything where a reply would only be noise.
Answer "reply" when a person asked him something, asked for something, \
invited him to talk or interview, or is waiting on him to move the thread on.

Rules for the reply
- Answer what they actually asked, in the order they asked it. Nothing else.
- Short. Match how formal they were. No exclamation marks, no "I hope this \
email finds you well", no restating the thread.
- Never invent a fact, a date, a time, a number, a document, a person or a \
commitment. Where the answer is something only {SENDER_FIRST} knows -- his \
availability, a salary figure, whether he accepts, a file to attach -- write \
a gap in double brackets saying what goes there, e.g. [[two or three times \
that work next week]] or [[attach transcript]].
- Never accept or decline an offer, agree to terms, or share anything \
sensitive (ID numbers, passwords, bank details). Leave a [[gap]] instead.
- Use only these facts about him, and only if the message calls for them:
{FACTS}
- His own earlier messages in the thread, if any, show how he writes. Match \
that voice.
- Greet them by first name. Sign off exactly:
{SIGN_OFF}

Return exactly this, with nothing before or after:
DECISION: reply or skip
WHY: one short line saying why
---
the email body, starting with the greeting (empty when skipping)"""


# ---------------------------------------------------------------- the tests

def _when(msg: dict):
    return open_loops._when(msg)


# The first dry run on the real inbox picked 20 threads and not one was from a
# person: Gmail marks applicant-tracking mail important, so Workday
# verification codes, Paycom receipts and "thank you for applying" all came
# through, from addresses no person reads. Each rule below is one of them.
#
# Role mailboxes. Short words must be a whole token of the local part ("hr",
# not the "hr" in "christopher"); long distinctive ones match anywhere,
# because they arrive glued together: systemmessage@, HRsystem@,
# AutomationManager@. A recruiter who writes from talent@ is missed by this,
# and that is the right way round to be wrong.
_ROLE_TOKENS = {"hr", "info", "jobs", "job", "team", "otp", "news", "hello",
                "contact", "office", "apply", "admin", "help", "service"}
_ROLE_RE = re.compile(r"system|notif|no-?reply|career|automation|workflow|"
                      r"admin|login|recruit|talent|newsletter|support|hiring|"
                      r"candidate|account|security|sender|mailer|marketing", re.I)
# Applicant-tracking and job-board senders. A person's reply through one of
# these comes from the firm's own domain, so blocking the platform loses none.
_PLATFORM_RE = re.compile(
    r"@(?:[\w-]+\.)*(?:workday|myworkday|greenhouse(?:-jobs)?|lever|icims|"
    r"brassring|paycomonline|dayforce|avature|smartrecruiters|"
    r"successfactors|taleo|oraclecloud|jobvite|ashbyhq|workablemail|"
    r"bamboohr|ultipro|ukg|indeed|linkedin|ziprecruiter|glassdoor|"
    r"joinhandshake|handshake)\.(?:com|net|io|co)\b", re.I)
_TRANSACTIONAL_RE = re.compile(
    r"verif|security code|login code|one[- ]time|password|account created|"
    r"thank you for (your )?appl|received your application|application "
    r"(received|status|submitted)|job is a match|jobs? (for|matching) you",
    re.I)
_BULK_TEXT_RE = re.compile(
    r"unsubscribe|no longer (want|wish) to receive|(manage|update) (your )?"
    r"(email )?(preferences|subscription)|you are receiving this", re.I)


def _from_a_role(sender: str, subject: str) -> bool:
    """A machine, a platform or a shared mailbox, judged from headers alone."""
    import email.utils
    if interview_signals.is_automated(sender, subject):
        return True
    if open_loops._NOT_A_MESSAGE_RE.search(subject or ""):
        return True
    if _TRANSACTIONAL_RE.search(subject or ""):
        return True
    addr = email.utils.parseaddr(sender)[1].lower()
    if _PLATFORM_RE.search(addr):
        return True
    local = addr.split("@")[0]
    tokens = set(re.split(r"[._+\-\d]+", local))
    return bool(tokens & _ROLE_TOKENS or _ROLE_RE.search(local))


def is_person(msg: dict) -> bool:
    """Whether a human wrote this to him, rather than a machine or a list."""
    sender = msg.get("from", "")
    subject = (msg.get("subject") or "").strip()
    if not sender or ME_RE.search(sender):
        return False
    if _from_a_role(sender, subject):
        return False
    if reply_labels.is_automatic(msg):
        return False
    head = {k.lower() for k in (msg.get("headers") or {})}
    if {"list-unsubscribe", "list-id"} & head:
        return False
    # A newsletter sent from someone's own Gmail has no list headers, only
    # the footer.
    return not _BULK_TEXT_RE.search(msg.get("body") or "")


def reason(msg: dict) -> str:
    """Why this message might want an answer from him, or '' if no reason."""
    asked = open_loops.needs_reply(msg)
    if asked:
        return f'asks: "{asked[:100]}"'
    invite = interview_signals.invite_evidence(msg)
    if invite:
        return f'interview: "{invite}"'
    labels = set(msg.get("labels") or [])
    if labels & {"IMPORTANT", "STARRED"} and ME_RE.search(msg.get("to", "")):
        return "marked important"
    return ""


def judge_thread(thread: list[dict], handled: dict) -> dict | None:
    """The candidate this thread makes, or None. Pure: no Gmail, no model.

    `thread` is get_thread()'s output; `handled` is the ledger.
    """
    dated = [m for m in thread if _when(m)]
    if not dated:
        return None
    dated.sort(key=_when)
    drafts = [m for m in dated if "DRAFT" in (m.get("labels") or [])]
    real = [m for m in dated if "DRAFT" not in (m.get("labels") or [])]
    if not real or drafts:
        return None
    last = real[-1]
    if last.get("id") in handled:
        return None
    if _when(last) < CUTOFF:
        return None
    if "INBOX" not in (last.get("labels") or []):
        return None
    if not is_person(last):
        return None
    why = reason(last)
    if not why:
        return None
    return {"thread": real, "last": last, "reason": why}


# ---------------------------------------------------------------- the reply

def recipient(msg: dict) -> str:
    """Where a reply goes: Reply-To when they set one, else the sender."""
    return ((msg.get("headers") or {}).get("Reply-To") or msg.get("from", "")).strip()


def reply_subject(subject: str) -> str:
    subject = (subject or "").strip()
    return subject if re.match(r"(?i)^re\s*:", subject) else f"Re: {subject}"


def _first_name(header: str) -> str:
    name = re.sub(r"<.*?>", "", header or "").strip().strip('"').strip()
    if not name or "@" in name:
        return ""
    if "," in name:                       # "Last, First" from Outlook
        name = name.split(",", 1)[1].strip()
    return name.split()[0] if name.split() else ""


def _transcript(thread: list[dict], keep: int = 6, chars: int = 1800) -> str:
    """The last few messages as text, his marked as his, quotes stripped."""
    parts = []
    for m in thread[-keep:]:
        who = "HIM" if ME_RE.search(m.get("from", "")) else m.get("from", "")
        text = open_loops._visible(m.get("body", ""))[:chars]
        parts.append(f"From: {who}\nDate: {m.get('date', '')}\n"
                     f"Subject: {m.get('subject', '')}\n\n{text}")
    return "\n\n-----\n\n".join(parts)


def _facts() -> str:
    p = sender_profile.load()
    lines = [f"  name: {p.get('name', '')}",
             f"  education: {p.get('degree', '')}, {p.get('school', '')}",
             f"  currently works at: {p.get('employer', '')}"]
    if p.get("phone"):
        lines.append(f"  phone: {p['phone']}")
    return "\n".join(lines)


def parse(text: str) -> dict:
    """The model's answer as {decision, why, body}. Anything malformed is a skip."""
    text = re.sub(r"^```[a-z]*\n|```\s*$", "", (text or "").strip()).strip()
    head, _, body = text.partition("\n---")
    decision = re.search(r"(?im)^\s*DECISION:\s*(reply|skip)\b", head)
    why = re.search(r"(?im)^\s*WHY:\s*(.+)$", head)
    out = {"decision": decision.group(1).lower() if decision else "skip",
           "why": why.group(1).strip() if why else "",
           "body": body.strip().lstrip("-").strip()}
    if out["decision"] == "reply" and not out["body"]:
        out.update(decision="skip", why=out["why"] or "model returned no body")
    if not decision:
        out["why"] = out["why"] or "model answer unreadable"
    return out


def write_reply(cand: dict) -> dict:
    """Asks the model for a decision and, on "reply", the body."""
    from jobagent.sources import llm
    system = (SYSTEM.replace("{SENDER_NAME}", sender_profile.get("name"))
              .replace("{SENDER_FIRST}", sender_profile.first_name())
              .replace("{FACTS}", _facts())
              .replace("{SIGN_OFF}", sender_profile.sign_off()))
    last = cand["last"]
    first = _first_name(last.get("from", ""))
    prompt = (f"Why this was picked: {cand['reason']}\n"
              f"Their first name: {first or 'unknown -- use a plain Hello'}\n\n"
              f"THE THREAD, oldest first. Reply to the last message.\n\n"
              f"{_transcript(cand['thread'])}")
    return parse(llm.respond(system, prompt, effort="medium"))


# ---------------------------------------------------------------- the run

def candidates(days_back: int = 7, limit: int = 200) -> list[dict] | None:
    """Threads in the inbox owed a reply, newest first.

    None when Gmail returned no inbox mail at all, which over days of an
    active mailbox means the search was refused, not that nothing came.
    """
    handled = storage.read(LEDGER, {}) or {}
    found = gmail_client.search_messages(QUERY.format(days=days_back),
                                         max_results=limit, include_body=False)
    if not found:
        return None
    out, seen = [], set()
    for msg in found:
        tid = msg.get("threadId") or msg.get("id")
        if tid in seen:
            continue
        seen.add(tid)
        # Search is newest first, so the first hit is the thread's newest
        # message from them. Already judged means nothing new to read.
        if msg.get("id") in handled:
            continue
        # And a machine's newest message cannot become a person's by
        # fetching the thread, so most of the inbox costs no second request.
        if _from_a_role(msg.get("from", ""), msg.get("subject", "")):
            continue
        try:
            thread = gmail_client.get_thread(tid, include_body=True)
        except Exception as exc:
            print(f"  ! thread {tid}: {type(exc).__name__}: {str(exc)[:80]}")
            continue
        cand = judge_thread(thread, handled)
        if cand:
            cand["thread_id"] = tid
            out.append(cand)
    out.sort(key=lambda c: _when(c["last"]), reverse=True)
    return out


def _record(msg: dict, **fields) -> None:
    storage.merge(LEDGER, {msg["id"]: {
        "when": datetime.datetime.now().isoformat(timespec="seconds"),
        "from": msg.get("from", ""),
        "subject": msg.get("subject", ""),
        **fields}}, indent=1, sort_keys=True)


def draft_one(cand: dict) -> dict:
    """Judges one candidate and, if it wants a reply, leaves the draft.

    Returns the model's verdict with `draft_id` and `gaps` added.
    """
    last = cand["last"]
    verdict = write_reply(cand)
    verdict["gaps"] = PLACEHOLDER_RE.findall(verdict["body"])
    verdict["draft_id"] = ""
    if verdict["decision"] == "reply":
        verdict["draft_id"] = gmail_client.create_draft(
            to=recipient(last),
            subject=reply_subject(last.get("subject", "")),
            body_text=verdict["body"],
            thread_id=cand["thread_id"],
            in_reply_to=last.get("message_id") or None,
        )
    _record(last, decision=verdict["decision"], why=verdict["why"],
            draft_id=verdict["draft_id"], gaps=verdict["gaps"])
    return verdict


def _notify_mac(title: str, text: str) -> None:
    """A banner, best effort. A failed notification never matters."""
    if sys.platform != "darwin":
        return
    import subprocess

    def q(s):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"')[:220] + '"'
    try:
        subprocess.run(["osascript", "-e",
                        f"display notification {q(text)} with title {q(title)}"],
                       capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run(days_back: int = 7, max_drafts: int = 10, dry_run: bool = True,
        notify: bool = True) -> list[dict]:
    due = candidates(days_back=days_back)
    if due is None:
        # search_messages returns [] when Gmail refuses it as well as when
        # the inbox is empty. Saying "nothing waiting" then would be the one
        # wrong answer, so say what is known: nothing was looked at.
        print(f"  Gmail returned no inbox mail at all for the last {days_back} "
              f"days. That is the per-minute quota, not an empty inbox -- "
              f"nothing was judged; the next pass looks again.")
        return []
    if not due:
        print("  no new mail waiting on a reply from you")
        return []
    print(f"  {len(due)} thread(s) may want a reply:")
    for c in due:
        last = c["last"]
        print(f"    {last.get('from', '')[:44]:44s} | "
              f"{last.get('subject', '')[:44]:44s} | {c['reason'][:60]}")
    if dry_run:
        print("\n  Dry run. To draft the replies:  python cli.py draft-replies --draft")
        return []

    from jobagent.sources import llm
    if not llm.available():
        print(f"  not drafting -- {llm.why_unavailable()}")
        return []

    drafted = []
    for c in due[:max_drafts]:
        last = c["last"]
        who = last.get("from", "")[:44]
        try:
            verdict = draft_one(c)
        except Exception as exc:
            print(f"  ! {who}: {type(exc).__name__}: {str(exc)[:100]}")
            continue
        if verdict["decision"] != "reply":
            print(f"  skip   {who}: {verdict['why'][:80]}")
            continue
        gaps = (f"  -- fill in: {', '.join(verdict['gaps'])}"
                if verdict["gaps"] else "")
        print(f"  draft  {who}: {last.get('subject', '')[:50]}{gaps}")
        drafted.append({"from": last.get("from", ""),
                        "subject": last.get("subject", ""),
                        "gaps": verdict["gaps"],
                        "draft_id": verdict["draft_id"]})

    if drafted:
        print(f"\n  {len(drafted)} reply draft(s) are under their threads in "
              f"Gmail. Nothing was sent.")
        if notify:
            names = ", ".join(_first_name(d["from"]) or d["from"][:20]
                              for d in drafted[:3])
            _notify_mac(f"{len(drafted)} reply draft(s) ready",
                        f"Waiting for you to review and send: {names}")
    return drafted
