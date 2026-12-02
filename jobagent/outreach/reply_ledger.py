"""Every first-touch outreach email he sent: when, what it said, who answered.

The corpus keeps a date and a body. That answers "how does he write" and
nothing about "when should this go out", because it has no clock time, no
thread state newer than its last rebuild, and no way to tell an email that
reached a person from one that bounced off a guessed address. Those are the
three things a send-time recommendation and a reply-weighted style need, so
this keeps them, one record per message:

  when     the moment Gmail sent it (internalDate), in New York time, and
           where that falls against US holidays and the season
  what     subject form, length, shape, the kind of hook, how specific to
           the person it is, how it asks for the call
  outcome  from the thread itself: a human reply (and whether from the person
           written to), a bounce, a "no longer with the firm" notice, an
           out-of-office, or silence -- and silence only counts once it is
           older than his own replies take to arrive

Then `units()` folds the copies of one email together. The same note sent to
three guessed addresses is one piece of writing that reached one person, so
it is one unit: delivered if any copy arrived, answered if any copy was.

Read-only against Gmail. Headers and thread state cache in
logs/outreach_ledger.json; only new messages and still-silent threads cost a
request on a rerun. The outcomes are also written into reply_labels' cache,
so the style profile and retrieval read the same labels this does.
"""

import collections
import datetime
import re
import statistics
import time
import zoneinfo

from jobagent.core import email_text, sender_profile, storage, us_holidays
from jobagent.core.config import NETWORKING_KEYWORDS
from jobagent.outreach import outreach_kind, reply_labels

CACHE = storage.location("outreach_ledger")
ET = zoneinfo.ZoneInfo("America/New_York")

# The default window: twelve months back from late November 2026, plus the
# November before it, so the 2025 holiday season has its run-up beside it.
SINCE = datetime.date(2025, 11, 1)

_MSG_HEADERS = ["Subject", "From", "To", "Cc", "Date"]
_THREAD_HEADERS = ["From", "To", "Subject", "Date", "Auto-Submitted",
                   "X-Autoreply", "X-Autorespond", "Precedence"]

# A silent thread is re-read when its last reading is older than this.
STALE_HOURS = 20

# Used when his history has too few replies to measure how long one takes.
FALLBACK_CUTOFF_DAYS = 21
MIN_CUTOFF_DAYS = 10


def _queries(since: datetime.date) -> list[str]:
    after = since.strftime("%Y/%m/%d")
    return [
        f'in:sent after:{after} subject:("inquiring about" OR "interested in")',
        f"in:sent after:{after} {NETWORKING_KEYWORDS}",
    ]


def load() -> dict:
    data = storage.read(CACHE, {}) or {}
    for key in ("messages", "threads", "bodies"):
        data.setdefault(key, {})
    return data


def _save(cache: dict) -> None:
    storage.write(CACHE, cache, indent=0, sort_keys=True)


def _headers(raw: dict) -> dict:
    return {h["name"].lower(): h["value"]
            for h in (raw.get("payload") or {}).get("headers", [])}


def _addresses(*fields: str) -> list[str]:
    out = []
    for field in fields:
        out += [a.lower() for a in re.findall(r"[\w.+'-]+@[\w.-]+\.\w+", field or "")]
    return list(dict.fromkeys(out))


def _corpus_bodies() -> dict:
    try:
        from jobagent.outreach import outreach_corpus
        return {r["id"]: r.get("body", "") for r in outreach_corpus.load()}
    except Exception:
        return {}


def collect(since: datetime.date = SINCE, refresh: bool = False,
            verbose: bool = True) -> dict:
    """Reads what is new since the last run, and re-reads silent threads."""
    from jobagent.store import gmail_client

    cache = load()
    msgs, threads, bodies = cache["messages"], cache["threads"], cache["bodies"]
    say = print if verbose else (lambda *a, **k: None)

    ids: dict = {}
    for query in _queries(since):
        for m in gmail_client.list_ids(query):
            ids[m["id"]] = m.get("threadId", "")
    new = [i for i in ids if i not in msgs]
    say(f"{len(ids)} sent message(s) match; {len(new)} not seen before", flush=True)
    for begin in range(0, len(new), 400):
        chunk = new[begin:begin + 400]
        raw = gmail_client.batch_get("messages", chunk, _MSG_HEADERS,
                                     strict=False)
        for mid, m in raw.items():
            h = _headers(m)
            msgs[mid] = {"thread": m.get("threadId", ""),
                         "ms": int(m.get("internalDate", 0)),
                         "subject": h.get("subject", ""),
                         "to": h.get("to", ""), "cc": h.get("cc", ""),
                         "labels": m.get("labelIds", [])}
        _save(cache)

    # Bodies: the corpus has most; only the rest are fetched, and only for
    # messages that could be a first touch at all.
    known = _corpus_bodies()
    need = []
    for mid, m in msgs.items():
        if mid in bodies:
            continue
        if mid in known and known[mid]:
            bodies[mid] = known[mid]
            continue
        if re.match(r"(?i)\s*(re|fwd?|fw)\s*:", m["subject"]):
            continue
        need.append(mid)
    if need:
        say(f"fetching {len(need)} body(ies) the corpus does not have", flush=True)
        raw = gmail_client.batch_get("messages", need, _MSG_HEADERS,
                                     include_body=True, strict=False)
        for mid, m in raw.items():
            bodies[mid] = gmail_client.body_of(m)
        _save(cache)

    # Threads, for the first touches only.
    now_ms = int(time.time() * 1000)
    stale = STALE_HOURS * 3600 * 1000
    first = [mid for mid, m in msgs.items() if _is_first_touch(m, bodies.get(mid, ""))]
    todo = []
    for mid in first:
        tid = msgs[mid]["thread"]
        entry = threads.get(tid)
        if entry is None or refresh:
            todo.append(tid)
        elif not entry.get("final") and now_ms - entry.get("read_ms", 0) > stale:
            todo.append(tid)
    todo = list(dict.fromkeys(todo))
    say(f"{len(first)} first-touch email(s); reading {len(todo)} thread(s)", flush=True)
    for begin in range(0, len(todo), 200):
        chunk = todo[begin:begin + 200]
        raw = gmail_client.batch_get("threads", chunk, _THREAD_HEADERS,
                                     strict=False)
        read_ms = int(time.time() * 1000)
        for tid, t in raw.items():
            out = []
            for m in t.get("messages", []):
                h = _headers(m)
                out.append({"id": m["id"], "internalDate": m.get("internalDate", "0"),
                            "from": h.get("from", ""), "to": h.get("to", ""),
                            "subject": h.get("subject", ""), "date": h.get("date", ""),
                            "snippet": m.get("snippet", ""),
                            "headers": {k: h[k] for k in
                                        ("auto-submitted", "x-autoreply",
                                         "x-autorespond", "precedence") if k in h}})
            threads[tid] = {"read_ms": read_ms, "messages": out}
        _save(cache)
        say(f"  {min(begin + 200, len(todo))}/{len(todo)} thread(s) read", flush=True)

    cache["read_ms"] = int(time.time() * 1000)
    own = reply_labels._own_addresses()
    outcomes = {}
    for mid in first:
        tid = msgs[mid]["thread"]
        entry = threads.get(tid)
        if not entry:
            continue
        result = _outcome(mid, msgs[mid], entry, own)
        # A reply or a bounce cannot be undone, so the thread need not be
        # read again for this email.
        entry["final"] = bool(result["replied"] or result["bounced"] or result["gone"])
        outcomes[mid] = {**result, "thread": tid}
    _save(cache)
    reply_labels.record(outcomes)
    return cache


def _is_first_touch(meta: dict, body: str) -> bool:
    if "SENT" not in (meta.get("labels") or ["SENT"]):
        return False
    return outreach_kind.kind({"subject": meta.get("subject", ""),
                               "body": body or ""}) == "outreach"


def _outcome(mid: str, meta: dict, thread: dict, own: set) -> dict:
    recipients = set(_addresses(meta.get("to", ""), meta.get("cc", "")))
    return reply_labels.read_thread(thread.get("messages", []), mid, own,
                                    recipients)


# ---------------------------------------------------------------------------
# Features. Pure functions of one email; tested without Gmail.

# Time-of-day windows in New York time. Named by their range, so a report
# can say "08:00-11:00 ET" rather than a label someone has to look up.
WINDOWS = (
    ("05:00-08:00", 5, 8),
    ("08:00-11:00", 8, 11),
    ("11:00-14:00", 11, 14),
    ("14:00-17:00", 14, 17),
    ("17:00-21:00", 17, 21),
    ("21:00-05:00", 21, 29),
)
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def window(hour: int) -> str:
    for name, start, end in WINDOWS:
        if start <= hour < end or start <= hour + 24 < end:
            return name
    return WINDOWS[-1][0]


def timing(sent: datetime.datetime) -> dict:
    """When an email went, in New York time, and how near a holiday."""
    local = sent.astimezone(ET)
    day = local.date()
    return {
        "sent_et": local.isoformat(timespec="minutes"),
        "weekday": DAYS[local.weekday()],
        "hour": local.hour,
        "window": window(local.hour),
        "weekend": local.weekday() >= 5,
        "business_hours": local.weekday() < 5 and 8 <= local.hour < 18,
        **us_holidays.context(day),
    }


_SIGN_OFF = re.compile(r"(?im)^\s*(best regards|best|sincerely|warm regards|"
                       r"kind regards|regards|thank you|thanks)\s*,?\s*$")
_ARTIFACT = re.compile(r"[᐀-ᙿ]")

# Hook kinds, tried in this order; the first that matches names the email.
# They are the openings his own emails actually use, read off the corpus.
_HOOKS = (
    ("referral", r"\b(recommended (that )?i (reach out|connect|contact)|suggested "
                 r"(that )?i (reach out|connect|contact)|referred me|(spoke|spoken) "
                 r"with \w+|passed along your)"),
    # Generic on purpose: which school or place he shares with someone is
    # personal and lives in profile.json, not here.
    ("shared background", r"\b(fellow (alum|graduate|\w+ (alum|graduate|student))|"
                          r"alumn(us|a|i|ae)\b|as an? \w+ alum|we both|"
                          r"also (studied|grew up|went to|attended))"),
    ("their work", r"\b(came across your (work|research|report|article|piece|"
                   r"paper|commentary|coverage|publication|post|interview|talk|"
                   r"presentation|podcast|webinar|note|analysis)|"
                   r"(read|enjoyed|saw) your (recent )?(work|research|report|"
                   r"article|piece|paper|commentary|post|note|analysis|interview)|"
                   r"your (recent )?(report|article|piece|paper|commentary|"
                   r"publication|podcast|webinar|panel|presentation) on|"
                   r"your work (on|covering|around|in the|at the intersection))"),
    ("their background", r"\b(came across your (profile|background|experience)|"
                         r"your (background|experience|expertise|career|journey) "
                         r"(in|as|at|with|across|within|building|transition))"),
    ("the team or firm", r"\b(learning more about (the|your) [\w&\- ]{0,40}"
                         r"(team|desk|group|business|platform|practice)|"
                         r"(the|your) team'?s (work|approach)|the firm'?s)"),
)


def hook(text: str) -> str:
    low = text.lower()
    for name, pattern in _HOOKS:
        if re.search(pattern, low):
            return name
    return "general interest"


def specificity(text: str) -> int:
    """How far the email is about this one person rather than the field.

    2  names something they did: a report, their coverage, a deal, a talk
    1  names their background, title or career, but not their work
    0  about the desk, the firm or the field only
    """
    kind = hook(text)
    low = text.lower()
    if kind in ("their work", "referral") or re.search(
            r"\byour (recent )?(work|research|coverage|report|article|"
            r"commentary|analysis|deal|transaction|publication)s?\b", low):
        return 2
    if kind == "their background" or re.search(
            r"\byour (background|experience|expertise|career|role|"
            r"profile|journey|path)\b", low):
        return 1
    return 0


def _blocks(body: str) -> list[str]:
    text = _ARTIFACT.sub("", email_text.unwrap(body or "")).replace("\r\n", "\n")
    return [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]


def content(subject: str, body: str) -> dict:
    """What an email says and how, as flags and small numbers."""
    blocks = _blocks(body)
    text = " ".join(blocks)
    flat = re.sub(r"\s+", " ", text)
    low = flat.lower()
    words = len(flat.split())
    # The body proper: not the greeting line, not the sign-off and name.
    prose = [b for b in blocks
             if not re.match(r"(?i)^(dear|hi|hello)\b[^\n]{0,40},?$", b)
             and not _SIGN_OFF.match(b.split("\n")[0])
             and len(b.split()) > 3]
    subj = re.sub(r"\s+", " ", (subject or "").strip()).lower()
    usual = sender_profile.subject_prefix().lower()
    if usual and subj.startswith(usual):
        subject_form = "usual"                     # "<prefix> X at Y"
    elif usual and subj.startswith(usual.replace("inquiring about", "interested in")):
        subject_form = "usual, Interested in"
    elif re.search(r"inquiring about|interested in", subj):
        subject_form = "other ...about X at Y"
    else:
        subject_form = "other"
    area = re.search(r"(?i)(?:inquiring about|interested in)\s+(.+?)\s+at\s+", subj)
    greet = re.match(r"(?i)\s*(dear|hi|hello)\b", blocks[0]) if blocks else None
    sign = next((m.group(1).lower() for b in blocks[-3:]
                 for m in [_SIGN_OFF.match(b.split("\n")[0])] if m), "")
    first = sender_profile.first_name() or "\\w+"
    # The employer's first word: "Acme Re" is written "Acme" as often as not.
    employer = (sender_profile.get("employer").split() or [""])[0].lower()
    if re.search(r"if you (have|might have|happen to have) 15.20 minutes", low):
        ask = "If you have 15-20 minutes"
    elif re.search(r"\b(brief|quick|short) 15.20.minute", low):
        ask = "a brief 15-20 minute call"
    elif re.search(r"\bopen to\b", low) and "15" in low:
        ask = "if you'd be open to"
    elif re.search(r"15.20 minutes", low):
        ask = "other 15-20 minutes"
    else:
        ask = "no minutes ask"
    return {
        "words": words,
        "paragraphs": len(prose),
        "subject_form": subject_form,
        "subject_area_words": len(area.group(1).split()) if area else 0,
        "greeting": (greet.group(1).capitalize() if greet else "none"),
        "hope_well": bool(re.search(r"i hope you(’|')?re doing well", low)),
        "self_intro": bool(re.search(rf"my name is {first.lower()}", low)),
        "mentions_employer": bool(employer and re.search(
            rf"\b{re.escape(employer)}\b", low)),
        "hook": hook(flat),
        "specificity": specificity(flat),
        "mentions_posting": bool(re.search(
            r"\b(opening|posting|position|the role|this role|applied|application)\b", low)),
        "personal_story": bool(re.search(
            r"\b(grew up|my family|family background|always been (passionate|"
            r"drawn|interested|fascinated))\b", low)),
        "asks_career_path": bool(re.search(r"career (path|journey)|how you (got|built|"
                                           r"started)|advice", low)),
        "ask": ask,
        "names_a_window": bool(re.search(r"(coming|next (few|couple of)) weeks|"
                                         r"sometime|whenever (it'?s )?convenient", low)),
        "offers_in_person": bool(re.search(r"in[- ]person|coffee|meet", low)),
        "mentions_resume": "resume" in low or "résumé" in low,
        "thanks_line": bool(re.search(r"thank you (so much |very much )?for "
                                      r"your time", low)),
        "looks_forward": "look forward to" in low,
        "sign_off": sign or "none",
        "questions": flat.count("?"),
    }


# ---------------------------------------------------------------------------
# Records and units.

def records(cache: dict | None = None) -> list[dict]:
    """One record per first-touch message, with features and outcome."""
    cache = cache if cache is not None else load()
    msgs, threads, bodies = cache["messages"], cache["threads"], cache["bodies"]
    try:
        own = reply_labels._own_addresses()
    except RuntimeError:
        own = set()
    out = []
    for mid, meta in msgs.items():
        # Not yet fetched (Gmail refused it this run): left for the next run
        # rather than measured as an empty email.
        if mid not in bodies:
            continue
        body = bodies[mid]
        if not _is_first_touch(meta, body):
            continue
        thread = threads.get(meta["thread"])
        if thread is None:
            continue
        sent = datetime.datetime.fromtimestamp(meta["ms"] / 1000, tz=ET)
        result = _outcome(mid, meta, thread, own)
        to = _addresses(meta.get("to", ""))
        out.append({
            "id": mid, "thread": meta["thread"], "ms": meta["ms"],
            "to": to, "domain": to[0].partition("@")[2] if to else "",
            "subject": meta.get("subject", ""), "body": body,
            "read_ms": thread.get("read_ms", 0),
            **result,
            "days_to_reply": ((result["replied_ms"] - meta["ms"]) / 86400000
                              if result["replied"] else None),
            **timing(sent),
            **content(meta.get("subject", ""), body),
        })
    out.sort(key=lambda r: r["ms"])
    return out


def reply_cutoff(recs: list[dict]) -> dict:
    """How long silence must last before it counts as no reply.

    The 90th percentile of his own reply times, never under MIN_CUTOFF_DAYS:
    an email younger than that is pending, outside every rate.
    """
    days = sorted(r["days_to_reply"] for r in recs
                  if r.get("days_to_reply") is not None and r["days_to_reply"] >= 0)
    if len(days) < 8:
        return {"n": len(days), "median": None, "p90": None,
                "cutoff": FALLBACK_CUTOFF_DAYS, "measured": False}
    p90 = days[min(len(days) - 1, int(len(days) * 0.9))]
    return {"n": len(days), "median": round(statistics.median(days), 1),
            "p90": round(p90, 1), "cutoff": max(MIN_CUTOFF_DAYS, int(p90 + 0.999)),
            "measured": True}


def units(recs: list[dict], cutoff_days: float | None = None) -> list[dict]:
    """One unit per piece of writing that reached someone, with `status`.

    status is "replied", "silent", "pending", "bounced" or "gone". A copy to a
    guessed address that bounced is not a second email; when every copy
    bounced, the unit is "bounced" and stays out of the reply rate.
    """
    if cutoff_days is None:
        cutoff_days = reply_cutoff(recs)["cutoff"]
    groups = collections.defaultdict(list)
    for r in recs:
        groups[reply_labels._key(r)].append(r)
    out = []
    for copies in groups.values():
        copies.sort(key=lambda r: r["ms"])
        # A message to several addresses that drew one bounce may still have
        # reached the others, so only a single-address bounce is undelivered.
        arrived = [c for c in copies if c["replied"] or not (
            c["gone"] or (c["bounced"] and len(c["to"]) <= 1))]
        if not arrived:
            unit = dict(copies[0])
            unit["status"] = "gone" if any(c["gone"] for c in copies) else "bounced"
        else:
            replied = [c for c in arrived if c["replied"]]
            unit = dict(replied[0] if replied else arrived[0])
            # The clock that matters is when the first copy that arrived went.
            first = arrived[0]
            for key in ("ms", "sent_et", "weekday", "hour", "window", "weekend",
                        "business_hours", "nearest_holiday", "days_from_holiday",
                        "within_2_days", "holiday_week", "holiday_season",
                        "bridge_day", "holiday"):
                unit[key] = first[key]
            if replied:
                unit["status"] = "replied"
            else:
                age = (min(c["read_ms"] for c in arrived) - first["ms"]) / 86400000
                unit["status"] = "pending" if age < cutoff_days else "silent"
        unit["copies"] = len(copies)
        out.append(unit)
    out.sort(key=lambda u: u["ms"])
    return out


def decided(us: list[dict]) -> list[dict]:
    """The units with an answer either way: replied or silent long enough."""
    return [u for u in us if u["status"] in ("replied", "silent")]


def run(since: datetime.date = SINCE, refresh: bool = False) -> list[dict]:
    cache = collect(since=since, refresh=refresh)
    recs = records(cache)
    us = units(recs)
    counts = collections.Counter(u["status"] for u in us)
    print(f"\n{len(recs)} first-touch message(s), {len(us)} distinct email(s): "
          + ", ".join(f"{k} {v}" for k, v in counts.most_common()))
    missing = missing_count(cache)
    if missing:
        print(f"{missing} message(s) or thread(s) Gmail refused this run; "
              f"run again to fill them in.")
    return us


def missing_count(cache: dict) -> int:
    """Messages without a body, and first touches without a thread."""
    msgs, bodies, threads = cache["messages"], cache["bodies"], cache["threads"]
    no_body = sum(1 for mid, m in msgs.items() if mid not in bodies
                  and not re.match(r"(?i)\s*(re|fwd?|fw)\s*:", m["subject"]))
    no_thread = sum(1 for mid, m in msgs.items() if mid in bodies
                    and _is_first_touch(m, bodies[mid]) and m["thread"] not in threads)
    return no_body + no_thread
