"""Reads the job-alert emails already in the inbox into postings.

find-jobs asked a model to search the web, once a night. It needed a model
and a quota, and when it had both it reported nothing: five runs in October
found zero postings between them. Meanwhile LinkedIn and Handshake were
mailing a dozen matched postings a day into the same inbox this project
already reads. This turns those emails into postings, with no model and no
scraping -- it only reads mail that was sent to you.

Two layouts, both plain text:

  LinkedIn    Title / Company / Location / [N school alumni] / View job: URL
              in blocks separated by a dashed line. Every LinkedIn job email
              uses it: "apply now to", "is hiring for", "New jobs similar
              to", "Jobs that match your profile".
  Handshake   Company / Title / "$pay • Full-Time • Location (mode)". The
              text part has no per-job link, so the link is the email itself.

LinkedIn's links can come wrapped by a mail provider's link scanner, and carry a
one-time sign-in token (otpToken). Only the job id is kept, and the link is
rebuilt as https://www.linkedin.com/jobs/view/<id>: the token must never
travel further than the inbox, and a push notification is further.
"""

import re
import urllib.parse

# Mail about jobs that is not a job: your own applications, saved-search
# housekeeping, network noise. The application confirmations are app_scanner's.
QUERY = ("(from:jobs-noreply@linkedin.com OR from:jobalerts-noreply@linkedin.com"
         " OR from:joinhandshake.com)"
         ' -subject:"your application" -subject:"application was sent"'
         ' -subject:"application to"')

_DASHES = re.compile(r"^\s*-{8,}\s*$", re.M)
_VIEW = re.compile(r"View job:\s*(\S+)")
_LI_ID = re.compile(r"jobs(?:/|_)view(?:/|_)(\d{6,})")
_ALUMNI = re.compile(r"^\d+\s+(?:school\s+)?(?:alum|alumni|connection)", re.I)
# Lines in a LinkedIn block that are never the title, company or place.
# Whole-line labels are matched whole: "New" alone is a badge, "New York" is
# a location.
_LI_NOISE = re.compile(
    r"^(?:(?:actively recruiting|promoted|easy apply|be an early applicant|"
    r"your (?:other )?saved jobs?|apply now|new|\$[\d,.kK/yr –-]+)\s*$|"
    r".*(?:is still available|you might be interested|match your profile|"
    r"based on your|recommendations based|expand your search|"
    r"jobs similar to).*$)",
    re.I)
_HS_META = re.compile(r"(?:^|\s)•\s*(?:Full-Time|Part-Time|Internship|Contract|"
                      r"Temporary|Fellowship)", re.I)
_HS_STOP = re.compile(r"^(?:view (?:more jobs|job)|update your|want better)", re.I)


def linkedin_url(raw: str) -> str:
    """The canonical job link, with every tracking and sign-in token gone.

    Handles both a bare LinkedIn link and the scanner's rewrite of it, where
    "/" became "_" and the original sits in a u= parameter.
    """
    text = urllib.parse.unquote(raw or "")
    m = _LI_ID.search(text)
    return f"https://www.linkedin.com/jobs/view/{m.group(1)}" if m else ""


def _lines(block: str) -> list[str]:
    return [ln.strip() for ln in block.splitlines() if ln.strip()]


def parse_linkedin(body: str) -> list[dict]:
    """[{title, company, location, url, job_id}] from a LinkedIn job email."""
    jobs = []
    # Each posting ends at its own "View job:" line, so the text between one
    # View job and the next is exactly one posting plus whatever header the
    # email put before its first posting.
    pieces = _VIEW.split(body or "")
    # pieces: [text0, url0, text1, url1, ..., tail]
    for i in range(0, len(pieces) - 1, 2):
        text, url = pieces[i], pieces[i + 1]
        link = linkedin_url(url)
        if not link:
            continue
        # Only the lines after the last divider belong to this job; links in
        # them belong to section headers ("Remote jobs <URL>").
        text = re.sub(r"\S*https?://\S+", "\n", _DASHES.split(text)[-1])
        lines = [ln for ln in _lines(text)
                 if not ln.lower().startswith(("view all", "see all"))
                 and not _ALUMNI.match(ln) and not _LI_NOISE.match(ln)]
        # Section headers can still sit above the first posting; the
        # posting itself is always the last three lines.
        if len(lines) < 2:
            continue
        if len(lines) >= 3:
            title, company, location = lines[-3:]
        else:
            (title, company), location = lines, ""
        jobs.append({"title": title, "company": company, "location": location,
                     "url": link, "job_id": _LI_ID.search(link).group(1),
                     "source": "linkedin"})
    return jobs


def parse_handshake(body: str) -> list[dict]:
    """[{title, company, location, pay}] from a Handshake job email."""
    lines = _lines(body or "")
    jobs = []
    for i, line in enumerate(lines):
        if i < 2 or not _HS_META.search(line):
            continue
        company, title = lines[i - 2], lines[i - 1]
        if _HS_STOP.match(company) or _HS_STOP.match(title):
            continue
        parts = [p.strip() for p in line.split("•")]
        pay = parts[0] if parts and "$" in parts[0] else ""
        location = parts[-1] if len(parts) > 1 else ""
        jobs.append({"title": title, "company": company, "location": location,
                     "pay": pay, "url": "", "job_id": "",
                     "source": "handshake"})
    return jobs


def parse(message: dict) -> list[dict]:
    """Postings in one message as gmail_client returns it (with body)."""
    sender = (message.get("from") or "").lower()
    body = message.get("body") or ""
    if "linkedin.com" in sender:
        jobs = parse_linkedin(body)
    elif "handshake" in sender:
        jobs = parse_handshake(body)
    else:
        return []
    for job in jobs:
        job["message_id"] = message.get("id", "")
        job["received"] = message.get("date", "")
        if not job["url"] and job["message_id"]:
            # No per-job link in the text: open the email itself.
            job["url"] = ("https://mail.google.com/mail/u/0/#all/"
                          f"{job['message_id']}")
    return jobs


def fetch(hours: int = 48, limit: int = 60) -> list[dict]:
    """Every posting in the job-alert mail of the last `hours`, newest first."""
    from jobagent.store import gmail_client
    days = max(1, -(-hours // 24))
    messages = gmail_client.search_messages(
        f"{QUERY} newer_than:{days}d", max_results=limit, include_body=True)
    jobs = []
    for message in messages:
        jobs.extend(parse(message))
    return jobs
