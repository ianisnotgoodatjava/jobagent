"""Canonical application statuses, and normalization of hand-typed values.

You edit the Status column by hand, so the sheet contains things like
"reject", "Rejected ", "interviewing", "interviewed but rejected". Every
part of this project reads status through `normalize()` so a manual entry
is understood the same way one written by the CLI is.

Unrecognized text is returned as-is (lowercased): it is your note, and the
formatter leaves those rows uncolored rather than guessing.
"""

import re

APPLIED = "applied"
INTERVIEWING = "interviewing"
INTERVIEW_REJECTED = "interview-rejected"
REJECTED = "rejected"
OFFER = "offer"
# Applied, never heard back, and old enough that it is not coming. Kept
# separate from "rejected": nobody turned you down, so it says nothing about
# how the application was received — only that the sheet should stop counting
# it as live.
NO_RESPONSE = "no response"

CANONICAL = [APPLIED, INTERVIEWING, INTERVIEW_REJECTED, REJECTED, OFFER,
             NO_RESPONSE]

# Longest/most specific first — "interviewed but rejected" must not be read
# as plain "rejected", and it contains both words.
_ALIASES: list[tuple[tuple[str, ...], str]] = [
    (("interview-rejected", "interview rejected", "interviewed but rejected",
      "interviewed and rejected", "interviewed, rejected", "rejected after interview",
      "interview reject", "post-interview rejection"), INTERVIEW_REJECTED),
    (("interviewing", "interview", "interviewed", "in interview",
      "interview stage", "phone screen", "onsite"), INTERVIEWING),
    (("offer", "offered", "accepted"), OFFER),
    # Before "rejected", because "no response" contains neither word but
    # "closed - no response" would otherwise fall through to the raw text.
    (("no response", "no reply", "never heard back", "ghosted",
      "no answer"), NO_RESPONSE),
    (("rejected", "reject", "rejection", "declined", "denied"), REJECTED),
    (("applied", "apply", "submitted", "in progress", "pending"), APPLIED),
]


# How a canonical status is spelled when written back to the sheet. The sheet
# had "Applied" from one writer and "applied" from another, plus "Rejected"
# and "rejected", because each caller hardcoded its own literal. Write through
# `display()` and that cannot happen again; `normalize()` still reads anything.
DISPLAY = {
    APPLIED: "Applied",
    INTERVIEWING: "Interviewing",
    INTERVIEW_REJECTED: "Interview-Rejected",
    REJECTED: "Rejected",
    OFFER: "Offer",
    NO_RESPONSE: "No Response",
}


def display(raw: str) -> str:
    """The spelling to write to the sheet. Unrecognized text is left alone."""
    canonical = normalize(raw)
    return DISPLAY.get(canonical, (raw or "").strip())


def normalize(raw: str) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return ""
    for needles, canonical in _ALIASES:
        for n in needles:
            # Word-boundary, not substring: a plain `in` test read the "no"
            # inside "random note" as a rejection.
            if re.search(r"\b" + re.escape(n) + r"\b", s):
                return canonical
    return s


def is_open(raw: str) -> bool:
    """True when the application is still live — i.e. worth reaching out to."""
    return normalize(raw) in (APPLIED, INTERVIEWING)


def outreach_max_age_days() -> int:
    """How long after applying a cold email is still worth writing.

    About three months. By then the role is filled or forgotten even when no
    rejection ever arrived, and a note asking about it reads as stale.
    Before this window, drafts piled up for applications older than that,
    because every drafting path checked only the status, and they had to be
    deleted by hand. OUTREACH_MAX_AGE_DAYS in .env changes it.
    """
    import os

    try:
        return int(os.environ.get("OUTREACH_MAX_AGE_DAYS") or 92)
    except ValueError:
        return 92


def worth_outreach(row: dict, today=None) -> bool:
    """True when a sheet row is open and recent enough to draft outreach for.

    The one rule every drafting path and the draft cleanup share, so what
    gets drafted and what gets cleaned up cannot drift apart. A row with no
    readable applied date is judged on its status alone: an unknown date is
    not evidence that it is old.
    """
    import datetime

    from jobagent.core.date_utils import parse_date

    if not is_open(row.get("Status", "")):
        return False
    applied = parse_date(row.get("Applied Draes", "") or "")
    if applied is None:
        return True
    today = today or datetime.date.today()
    return (today - applied).days <= outreach_max_age_days()
