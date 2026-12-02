"""New postings from the job-alert mail, pushed to your phone.

Runs every half hour from its own launchd job (run_feed.sh), separately from
the heavy pass at 06:00, 12:00 and 17:00: a posting is worth most in its
first day, and the heavy pass is too slow and too far apart for that.

One pass:
  1. read the LinkedIn and Handshake job-alert mail of the last two days;
  2. drop what is already on the sheet, what was already pushed, and what is
     senior or an internship;
  3. rank the rest with the same keyword fit score that decides which
     applications get researched;
  4. push the best few one by one, each opening the posting when tapped,
     and fold any more into one summary push.

Nothing here applies, logs an application or writes to the sheet. A pushed
posting is a suggestion; it becomes a row the usual way, when the
confirmation email arrives after you submit.
"""

import datetime
import os
import re

from jobagent.core import app_identity
from jobagent.core import company_id
from jobagent.core import storage
from jobagent.sources import job_alerts
from jobagent.sources import startup_boards
from jobagent.store import push

PUSHED = storage.location("pushed_jobs")

# Titles this search is not for: senior roles, and internships (the search
# is for full-time roles).
_NOT_FOR_ME = re.compile(
    r"\b(?:senior|sr\.?|vice president|vp|director|principal|managing|"
    r"head of|manager|lead|intern|internship|co-?op|summer 20\d\d)\b", re.I)
# Places rank a posting up, never in or out: JOB_PLACES in .env, the same
# list the startup search keeps firms by (startup_boards.place_pattern).


def wanted(title: str) -> bool:
    return bool(title) and not _NOT_FOR_ME.search(title)


def score(job: dict) -> float:
    """Fit for ranking: the research ranking's keyword score, plus any boost
    the posting's source gave it (startup_boards does), plus half a point for
    a place in JOB_PLACES, so a tie goes to where you want to be."""
    from jobagent.outreach import batch_outreach
    fit = batch_outreach.fit_score({"Position": job.get("title", "")})
    fit += job.get("boost", 0.0)
    places = startup_boards.place_pattern()
    if places and places.search(job.get("location") or ""):
        fit += 0.5
    return fit


def _key(job: dict) -> str:
    return app_identity.key(job.get("company", ""), job.get("title", ""))


def select(jobs: list[dict], tracked: set, pushed: set,
           min_fit: float) -> tuple[list[dict], list[dict]]:
    """(to push, best first; everything judged). Pure, for testing.

    Judged includes the ones that did not make it, so a posting is weighed
    once: the same job arrives again in tomorrow's alert email.
    """
    seen, judged, keep = set(), [], []
    for job in jobs:
        key = _key(job)
        if key in seen or key in pushed or key in tracked:
            continue
        seen.add(key)
        job = dict(job, key=key, fit=score(job))
        judged.append(job)
        if wanted(job["title"]) and job["fit"] >= min_fit:
            keep.append(job)
    keep.sort(key=lambda j: -j["fit"])
    return keep, judged


def _tracked(rows: list[dict]) -> tuple[set, set]:
    apps = {app_identity.key(r.get("Company", ""), r.get("Position", ""))
            for r in rows}
    firms = {company_id.key(r.get("Company", "")) for r in rows}
    return apps, firms


def message_for(job: dict, firms: set) -> str:
    bits = [job.get("location") or "location not given"]
    if job.get("pay"):
        bits.append(job["pay"])
    if job.get("source") == "startup" and job.get("firm_open"):
        bits.append(f"{job['firm_open']} open there")
    bits.append(f"fit {job['fit']:g}")
    line = " · ".join(bits)
    if company_id.key(job.get("company", "")) in firms:
        line += "\nYou have applied to this firm before."
    return line


def run(hours: int = 48, min_fit: float = 2.0, max_push: int = 6,
        dry_run: bool = False, startups: bool = False) -> list[dict]:
    from jobagent.store import sheets

    print(f"JOB FEED — {datetime.datetime.now():%Y-%m-%d %H:%M}"
          f"{'  (dry-run)' if dry_run else ''}")
    jobs = job_alerts.fetch(hours=hours)
    from_mail = len(jobs)
    if startups:
        jobs += startup_boards.fetch()
    rows = sheets.list_rows()
    apps, firms = _tracked(rows)
    pushed = set(storage.read(PUSHED, []) or [])
    keep, judged = select(jobs, apps, pushed, min_fit)
    where = (f"{from_mail} in the alert mail, {len(jobs) - from_mail} on "
             f"startup boards" if startups else f"{len(jobs)} in the alert mail")
    print(f"  {where}, {len(judged)} new, "
          f"{len(keep)} at fit {min_fit:g} or better")

    sent = []
    for job in keep[:max_push]:
        title = f"{job['title']} — {job['company']}"
        ok = push.send(title, message_for(job, firms), click=job["url"],
                       priority=4 if job["fit"] >= 3 else 3,
                       tags=["briefcase"], dry_run=dry_run)
        print(f"  {'pushed' if ok else 'listed'}: {title[:70]} "
              f"(fit {job['fit']:g})")
        if ok:
            sent.append(job)

    rest = keep[max_push:]
    if rest:
        lines = [f"{j['title']} — {j['company']} ({j['fit']:g})"
                 for j in rest[:15]]
        if len(rest) > 15:
            lines.append(f"and {len(rest) - 15} more")
        push.send(f"{len(rest)} more matching posting(s)", "\n".join(lines),
                  priority=2, tags=["briefcase"], dry_run=dry_run)

    # Only a run that actually reached the phone marks what it judged, so a
    # pass with ntfy down or unset leaves the postings for the next one.
    if not dry_run and (sent or not keep):
        storage.add(PUSHED, {j["key"] for j in judged}, keep_last=6000)
    return keep


def startups(min_fit: float = 2.0, limit: int = 40, any_industry: bool = False,
             refresh: bool = False, new_firms_only: bool = False,
             show_boards: bool = False) -> list[dict]:
    """The startup postings worth a look, best first, printed and saved to
    the recommendations folder. Pushes nothing and marks nothing pushed: a
    look at the list leaves the feed to push the same postings."""
    from jobagent.store import sheets

    print(f"STARTUPS HIRING — {datetime.datetime.now():%Y-%m-%d %H:%M}")
    jobs = startup_boards.fetch(any_industry=any_industry, force=refresh)
    apps, firms = _tracked(sheets.list_rows())
    keep, judged = select(jobs, apps, set(), min_fit)
    if new_firms_only:
        keep = [j for j in keep
                if company_id.key(j.get("company", "")) not in firms]
    print(f"  {len(jobs)} could fit, {len(judged)} not on the sheet, "
          f"{len(keep)} at fit {min_fit:g} or better\n")

    if show_boards:
        for b in startup_boards.board_list()[:60]:
            print(f"  {b.get('open', 0):>3} open  {b['company'][:28]:<28} "
                  f"{b['page']}")
        print()

    lines = []
    for job in keep[:limit]:
        head = f"{job['fit']:>4g}  {job['title']} — {job['company']}"
        print(head)
        print(f"      {message_for(job, firms).replace(chr(10), ' ')}")
        print(f"      {job['url']}")
        lines.append(f"- **{job['title']}** — {job['company']} "
                     f"(fit {job['fit']:g}; {message_for(job, firms)})"
                     f"\n  {job['url']}")
    if not keep:
        print("  nothing at that fit; try --min-fit 1 or --any-industry")

    out = os.path.join(storage.directory("recommendations"),
                       f"startups-{datetime.date.today():%Y-%m-%d}.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"# Startups hiring — {datetime.date.today():%Y-%m-%d}\n\n"
                + "\n".join(lines) + "\n")
    print(f"\n  saved to {out}")
    return keep


def add_startups(names: list[str]) -> None:
    """Adds firms to the startup search. Each is "Name", "Name=site.com" or
    "Name=greenhouse:slug" for a board whose slug cannot be guessed."""
    for raw in names:
        name, _, extra = raw.partition("=")
        board = extra if ":" in extra and not extra.startswith("http") else ""
        site = "" if board else extra
        entry = startup_boards.add_firm(name, website=site, board=board)
        print(f"  added {entry['company']}"
              + (f" ({entry.get('board') or entry.get('website')})"
                 if entry.get("board") or entry.get("website") else ""))
