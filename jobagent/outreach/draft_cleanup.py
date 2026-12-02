"""Deletes outreach drafts for companies with nothing left worth an email:
every application there rejected, or open but older than the outreach
window (status.worth_outreach, about three months).

There is no point networking into a role that is already closed, and a
stale draft sitting in Drafts is easy to send by accident — which nearly
happened repeatedly: drafts were written to desks at Thorwick, U.S.
Bank, Ashwick, Dunford and ZBG *after* those rejections had arrived,
because the rejection had not been detected yet and the row still read
"applied".

This deletes at company level, not row level, and only when nothing is
still live there. Q.R. Bank rejected three roles while others stayed open;
deleting a draft because one role closed would have thrown away a contact
still worth writing to.

Matching is by recipient domain first, falling back to the company name in
the subject. Address domains are the reliable half — jroe@torvalebank
is unambiguous — while subjects carry the company for firms whose mail
domain does not resemble their name.

Only unsent drafts are touched; anything already sent lives in Sent and is
out of reach here by construction.
"""

import datetime
import re
from email.utils import parsedate_to_datetime

from jobagent.store import gmail_client
from jobagent.store import sheets
from jobagent.core import status as status_mod
from jobagent.core.company_match import slug as company_slug
from jobagent.core.date_utils import parse_date
from jobagent.sources.link_finder import CONFIRMATION_PHRASES
from jobagent.sources.rejection_scanner import _is_real_rejection

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

# The first outreach this tool wrote. Older drafts are out of its reach.
_OLDEST_OUTREACH = datetime.date(2026, 1, 1)


def _written_before(date_header: str, cutoff: datetime.date) -> bool:
    """Whether a draft's Date header is before `cutoff`.

    An unreadable date counts as old: the cost of leaving a draft alone is
    one stale email in Drafts, and the cost of a wrong delete is permanent.
    """
    try:
        return parsedate_to_datetime(date_header).date() < cutoff
    except (TypeError, ValueError, IndexError):
        return True


def _svc():
    """The shared, cached Gmail client.

    Built a fresh one per call before, which re-read token.json and refetched
    the discovery document every time -- and draft_cleanup calls it once per
    sweep inside a pipeline that already holds a client.
    """
    return gmail_client._service()


def _drafts() -> list[dict]:
    """Every draft with a recipient: {id, addr, domain, subject}.

    The listing itself lives in gmail_client.draft_headers, which batches the
    per-draft metadata fetches and caches them for the run. This used to issue
    one request per draft here, and findability did the same again a moment
    later in the same pipeline — together enough to exhaust the per-minute
    quota and leave the sweep throwing 403s after the dry run had already
    done the work.
    """
    out = []
    for draft in gmail_client.draft_headers():
        match = _EMAIL_RE.search(draft["to"])
        if not match:
            continue
        # Drafts from before 2026 predate this tool and are not its own. A
        # firm being closed says nothing about them, and a deleted draft
        # cannot be brought back with its date.
        if _written_before(draft.get("date", ""), _OLDEST_OUTREACH):
            continue
        addr = match.group(0).lower()
        out.append({
            "id": draft["id"],
            "addr": addr,
            "domain": addr.split("@")[1].split(".")[0],
            "subject": draft["subject"],
        })
    return out


def _same_company(a: str, b: str) -> bool:
    """Whether two sheet spellings are the same employer.

    Delegates to company_id, which answers this exactly and consults the
    alias table for the pairs no rule can settle -- "lumacore" and "Banc of
    Calverde", "Gargate" and "Gargate Fenworth".

    It used to merge on a shared prefix, which is dangerous in this module
    above all others: this function decides whether to delete a draft, and a
    false merge means one spelling reads as fully rejected while the other
    still has a live application, taking its drafts with it. "Russell
    Investments" and "Corvale Elmmoor" are different firms that a prefix rule
    cannot tell apart.
    """
    from jobagent.core import company_id
    return company_id.same(a, b)


def dead_companies(rows: list[dict] | None = None, today=None) -> list[str]:
    """Companies with nothing left worth an email.

    Every application there is closed (rejected, or silent long enough to be
    marked no response) or still open but older than the outreach window --
    status.worth_outreach, the same rule the drafting paths use. Only
    rejections counted here before, so a draft to a firm applied to in the
    spring stayed in Drafts for as long as no rejection came, and the pile
    had to be cleared by hand.

    A row in any other state -- an offer, or a status that is your own note
    -- keeps its company out of this list: nothing says it is over.
    """
    ended = (status_mod.REJECTED, status_mod.INTERVIEW_REJECTED,
             status_mod.NO_RESPONSE)
    finished, live = {}, set()
    for row in (sheets.list_rows() if rows is None else rows):
        company = (row.get("Company") or "").strip()
        if not company:
            continue
        slug = company_slug(company)
        raw = row.get("Status", "")
        if status_mod.worth_outreach(row, today):
            live.add(slug)
        elif status_mod.is_open(raw) or status_mod.normalize(raw) in ended:
            finished[slug] = company
        else:
            live.add(slug)
    return [name for slug, name in finished.items()
            if not any(_same_company(slug, other) for other in live)]


def _latest(messages: list[dict]):
    """Newest parseable date in a set of messages, or None."""
    import datetime as _dt
    best = None
    for msg in messages:
        try:
            when = parsedate_to_datetime(msg.get("date", ""))
        except (TypeError, ValueError):
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        if best is None or when > best:
            best = when
    return best


def _confirmations_by_company(days_back: int = 120) -> dict:
    """slug -> newest genuine application-confirmation date, over all mail.

    Fetched once for the whole sweep. Doing it per company meant one Gmail
    search per candidate — 132 of them on this mailbox, which turned a
    cleanup into a multi-minute crawl for an answer that comes from the same
    result set every time.
    """
    from jobagent.core import confirmation_parser

    phrases = " OR ".join(f'"{ph}"' for ph in CONFIRMATION_PHRASES)
    try:
        messages = gmail_client.search_messages(
            f"newer_than:{days_back}d ({phrases})",
            include_body=True, max_results=400)
    except Exception:
        return {}

    newest: dict = {}
    for msg in messages:
        # Parsed, not name-matched. Matching the company name against the
        # subject read JRS's daily rating alerts as applications to Brincroft,
        # because JRS is Brincroft Bond Rating Agency — which would have
        # protected Brincroft's drafts forever.
        parsed = confirmation_parser.parse(msg)
        if not parsed:
            continue
        # A rejection parses as a confirmation for the same company —
        # "Application Status with Brincroft" comes from Brincroft Talent Acquisition
        # and names the role — so without this the newest no reads as a newer
        # application and the company is protected forever.
        if _is_real_rejection(msg):
            continue
        when = _latest([msg])
        if when is None:
            continue
        slug = company_slug(parsed.company)
        if slug and (slug not in newest or when > newest[slug]):
            newest[slug] = when
    return newest


def has_newer_application(company: str, confirmations: dict | None = None,
                          rows: list | None = None,
                          days_back: int = 120) -> bool:
    """True when Gmail holds an application this company's sheet rows predate.

    The sheet is derived data and lags reality: a confirmation only becomes a
    row once app_scanner has parsed it, and this project keeps finding
    applications the parser missed — LinkedIn Easy Apply, SuccessFactors,
    iCIMS display names. Rosworth was the expensive case. Its one row was a
    rejected July role, so the company read as fully closed and its draft was
    deleted; a second application had gone in on 31 August and was simply not
    on the sheet.

    The test is about staleness rather than outcome: if the mailbox shows an
    application newer than the newest one the sheet knows about, the sheet is
    behind and nothing should be deleted on it. Comparing against rejection
    dates instead was tried and fails — rejections rarely carry the
    confirmation phrases this query needs, so they never come back and every
    company looks live.
    """
    if confirmations is None:
        confirmations = _confirmations_by_company(days_back)
    want = company_slug(company)

    sent = None
    for slug, when in confirmations.items():
        if _same_company(slug, want) and (sent is None or when > sent):
            sent = when
    if sent is None:
        return False

    if rows is None:
        rows = sheets.list_rows()
    applied = [parse_date(row.get("Applied Draes", ""))
               for row in rows
               if _same_company(company_slug(row.get("Company") or ""), want)]
    applied = [d for d in applied if d]
    if not applied:
        return True
    return sent.date() > max(applied)


def matches(company: str, draft: dict) -> bool:
    """Whether a draft is addressed to this company.

    By recipient domain first -- prefix either way, so brindlewood.com
    matches Brindlewood Clean Energy -- and failing that by the company name
    in the subject. The length floors stop a two-letter slug claiming a
    whole domain and a short name matching inside a longer word.
    """
    slug = company_slug(company)
    if len(slug) < 3:
        return False
    domain = draft["domain"]
    by_domain = domain == slug or (
        min(len(domain), len(slug)) >= 6
        and (domain.startswith(slug) or slug.startswith(domain)))
    by_subject = (len(company) >= 4
                  and company.lower() in draft["subject"].lower())
    return by_domain or by_subject


def run(dry_run: bool = False) -> None:
    dead = dead_companies()
    if not dead:
        print("No companies where every application is closed or past the "
              f"{status_mod.outreach_max_age_days()}-day outreach window.")
        return

    # Second gate, against Gmail rather than the sheet. See
    # has_newer_application: the sheet lags, and deleting on a stale read is
    # what cost the Rosworth draft.
    print(f"Checking {len(dead)} closed-looking companies against Gmail "
          f"for newer applications...", flush=True)
    confirmations = _confirmations_by_company()
    rows = sheets.list_rows()
    live = [c for c in dead if has_newer_application(c, confirmations, rows)]
    if live:
        for company in sorted(live):
            print(f"  keeping {company} — a newer application exists in Gmail "
                  f"that the sheet does not have")
        dead = [c for c in dead if c not in set(live)]
    print()

    svc = _svc()
    drafts = _drafts()
    print(f"{len(dead)} company/companies closed or past the "
          f"{status_mod.outreach_max_age_days()}-day window; "
          f"{len(drafts)} draft(s) with a recipient.\n", flush=True)

    # Every company on the sheet that is not being cleaned up. A draft that
    # also matches one of them stays: the matching is by name and domain
    # prefix, and a closed "Harwell" row would otherwise take the drafts to
    # Harwell International, applied to the week before.
    dead_set = set(dead)
    keep = {(r.get("Company") or "").strip() for r in rows} - dead_set - {""}

    removed = 0
    for company in sorted(dead):
        if len(company_slug(company)) < 3:
            continue
        for draft in list(drafts):
            if not matches(company, draft):
                continue
            other = next((c for c in keep if matches(c, draft)), None)
            if other:
                print(f"  keeping   -> {draft['addr']:38s} "
                      f"(also matches {other}, still live)")
                drafts.remove(draft)
                continue

            if dry_run:
                print(f"  would delete -> {draft['addr']:38s} "
                      f"({company}) {draft['subject'][:40]}")
            else:
                gmail_client.delete_draft(
                    draft["id"], f"cleanup-drafts: {company} closed", svc=svc)
                print(f"  deleted -> {draft['addr']:38s} "
                      f"({company}) {draft['subject'][:40]}")
            drafts.remove(draft)
            removed += 1

    print(f"\n{'Would delete' if dry_run else 'Deleted'} {removed} draft(s) "
          f"to companies that said no or went past the outreach window.")
