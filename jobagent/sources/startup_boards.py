"""Startups that are hiring, and what they have open, read from their own boards.

The alert mail (job_alerts) is what LinkedIn and Handshake choose to send,
and it leans to large employers. A startup posts on its own careers page,
and almost every one hosts it on Greenhouse, Ashby or Lever, each of which
serves the board as public JSON with no key and no sign-in. So one pass:

  1. Which startups. The YC directory's companies marked hiring, read from
     yc-oss (a static mirror of it), kept to the places in JOB_PLACES and the
     industries in INDUSTRIES; plus any firm added by name
     (`jobagent startups --add`), kept in data/startup_boards.json.
  2. Where each posts. A board's address is a slug, guessed from the firm's
     website and name ("Northwind Capital", northwind.io -> northwind,
     northwindcapital, northwind-capital) and tried on each system in turn.
     Only the website's own name and the full name are guessed: a shorter
     slug is too often someone else's. Greenhouse also says whose board it
     is, and a board naming a different firm is passed over. What was found,
     or that nothing was, is kept for INDEX_DAYS.
  3. What is open. Every found board's postings, kept for POSTINGS_HOURS so
     the half-hourly feed reads the boards four times a day, not 48.
  4. What could fit. Full-time, in the US or remote, posted in the last
     MAX_AGE_DAYS, and not asking for more years than MAX_YEARS where the
     posting says. Each survivor carries a `boost` for an early-career title
     and for the functions a startup hires a quantitative generalist into.

Ranking past the boost, the check against the sheet and the push are
job_feed's, as for the alert mail. Nothing here applies or writes the sheet.
"""

import concurrent.futures
import datetime
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from jobagent.core import company_id
from jobagent.core import storage

ADDED = storage.location("startup_boards")
INDEX = storage.location("startup_index")
POSTINGS = storage.location("startup_postings")

YC_HIRING = "https://yc-oss.github.io/api/companies/hiring.json"
SYSTEMS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
}
# The page a person opens, for a firm with nothing listed yet.
BOARD_PAGE = {
    "greenhouse": "https://job-boards.greenhouse.io/{slug}",
    "ashby": "https://jobs.ashbyhq.com/{slug}",
    "lever": "https://jobs.lever.co/{slug}",
}

INDEX_DAYS = 30
POSTINGS_HOURS = 6
MAX_AGE_DAYS = 45
MAX_YEARS = 2

# A YC firm is kept if one of its offices, or its remote policy, is in one of
# the places this search is for (place_pattern)...
# ...and it works in one of these. Matched against YC's industry, sub-industry
# and tags together.
INDUSTRIES = re.compile(
    r"fintech|financ|banking|payments|trading|invest|asset management|"
    r"wealth|lending|credit|insurance|crypto|web3|accounting|real estate|"
    r"prediction market|capital markets|risk", re.I)


def place_pattern(raw: str | None = None):
    """The places this search is for, from JOB_PLACES in .env: a
    comma-separated list, "Chicago, Evanston, Remote". Unset, remote work
    only -- where someone wants to work is theirs to say, not this file's.
    job_feed ranks a posting in one of them up by the same pattern."""
    if raw is None:
        raw = os.environ.get("JOB_PLACES") or "remote"
    words = [re.escape(w.strip()) for w in raw.split(",") if w.strip()]
    if not words:
        return None
    return re.compile(r"\b(?:" + "|".join(words) + r")\b", re.I)


_FROM_ENV = object()

# --- where a posting is ------------------------------------------------------

_US = re.compile(
    r"united states|\busa?\b|u\.s\.|new york|\bnyc?\b|"
    r"san francisco|\bsf\b|bay area|los angeles|chicago|boston|"
    r"seattle|austin|miami|denver|atlanta|washington|philadelphia|"
    r"\b(?:ny|nj|ca|ma|il|tx|wa|co|fl|ga|dc|pa)\b", re.I)
_ABROAD = re.compile(
    r"london|\buk\b|united kingdom|england|ireland|dublin|canada|toronto|"
    r"vancouver|montreal|india|bangalore|bengaluru|hyderabad|mumbai|delhi|"
    r"singapore|hong kong|japan|tokyo|australia|sydney|melbourne|germany|"
    r"berlin|munich|france|paris|netherlands|amsterdam|spain|madrid|"
    r"barcelona|portugal|lisbon|poland|warsaw|israel|tel aviv|brazil|"
    r"são paulo|sao paulo|mexico|argentina|buenos aires|colombia|bogot|"
    r"switzerland|zurich|sweden|stockholm|denmark|copenhagen|estonia|"
    r"philippines|manila|nigeria|lagos|kenya|nairobi|dubai|uae|emea|apac|"
    r"latam|europe", re.I)
_US_COUNTRY = re.compile(r"^(?:us|usa|united states(?: of america)?)$", re.I)


def in_us(location: str, country: str = "") -> bool:
    """Whether a posting can be done from the US. "New York or London" can;
    "Remote - UK" cannot. A posting that names no place at all is kept."""
    if country:
        return bool(_US_COUNTRY.match(country.strip()))
    if _US.search(location or ""):
        return True
    return not _ABROAD.search(location or "")


# --- what a posting asks for -------------------------------------------------

_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                 "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_YEARS = re.compile(
    r"(?<![\d.])(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"
    r"\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*\+?\s*)?(?:full[- ]time\s+)?years?"
    r"(?P<tail>[^.;\n]{0,90})", re.I)
_EXPERIENCE = re.compile(r"experience|background|work(?:ing)? in|track record",
                         re.I)


def years_asked(text: str) -> int | None:
    """The fewest years of experience the posting asks for, or None if it
    names none. "2+ years of experience ... 5 years preferred" is 2: the
    lower figure is the bar, the higher is a wish. A number of years not
    followed by experience ("founded 8 years ago") is not counted."""
    found = []
    for m in _YEARS.finditer(text or ""):
        if not _EXPERIENCE.search(m.group("tail")):
            continue
        raw = m.group(1).lower()
        found.append(int(raw) if raw.isdigit() else _WORD_NUMBERS[raw])
    found = [n for n in found if 0 < n <= 20]
    return min(found) if found else None


_TAGS = re.compile(r"<[^>]+>")


def _plain(markup: str) -> str:
    # Greenhouse sends its HTML escaped once more: unescape, strip, unescape.
    return html.unescape(_TAGS.sub(" ", html.unescape(markup or "")))


# --- ranking boost -----------------------------------------------------------

# Titles a startup gives someone in their first two years.
EARLY = re.compile(
    r"\b(?:new grad(?:uate)?|graduate|entry[- ]level|early[- ]career|junior|"
    r"associate|analyst|rotational|generalist|fellow(?:ship)?)\b", re.I)
# What a startup hires an analytical generalist to do: the functions next to
# the money, plus the analytical ones. fit_score already counts the markets
# words; these are the startup-shaped ones it has no reason to know.
FUNCTION = re.compile(
    r"\b(?:operations|ops|strategy|bizops|finance|fp&a|underwrit\w*|"
    r"pricing|capital markets|treasury|investment|trading|risk|"
    r"data analyst|analytics|economist|actuar\w*|chief of staff|"
    r"founder'?s associate)\b", re.I)
# Work this background is not for, however early the title.
NOT_THIS = re.compile(
    r"\b(?:engineer(?:ing)?|developer|designer|counsel|attorney|paralegal|"
    r"recruit(?:er|ing)|talent|people operations|people partner|hr|"
    r"human resources|nurse|physician|account executive|sdr|bdr|"
    r"sales development|business development representative)\b", re.I)


def boost(title: str) -> float:
    """What a startup posting adds to the keyword fit score."""
    if NOT_THIS.search(title or ""):
        return -3.0
    extra = 0.0
    if EARLY.search(title or ""):
        extra += 1.0
    if FUNCTION.search(title or ""):
        extra += 1.0
    return extra


# --- the three systems, read into one shape ----------------------------------

def _date(value) -> str:
    """ISO date (YYYY-MM-DD) from an ISO string or epoch milliseconds."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)):
            moment = datetime.datetime.fromtimestamp(value / 1000,
                                                     datetime.timezone.utc)
        else:
            moment = datetime.datetime.fromisoformat(
                str(value).replace("Z", "+00:00"))
        return moment.date().isoformat()
    except (ValueError, OSError, OverflowError):
        return ""


def from_greenhouse(company: str, data: dict) -> list[dict]:
    jobs = []
    for j in (data or {}).get("jobs") or []:
        text = _plain(j.get("content", ""))
        jobs.append({
            "company": company, "title": (j.get("title") or "").strip(),
            "location": ((j.get("location") or {}).get("name") or "").strip(),
            "country": "", "url": j.get("absolute_url") or "",
            "posted": _date(j.get("first_published") or j.get("updated_at")),
            "type": "", "pay": "", "years": years_asked(text),
        })
    return jobs


def from_ashby(company: str, data: dict) -> list[dict]:
    jobs = []
    for j in (data or {}).get("jobs") or []:
        if j.get("isListed") is False:
            continue
        places = [j.get("location") or ""] + [
            (s or {}).get("location") or "" for s in j.get("secondaryLocations") or []]
        if j.get("isRemote") and not any("remote" in p.lower() for p in places):
            places.append("Remote")
        country = (((j.get("address") or {}).get("postalAddress") or {})
                   .get("addressCountry") or "")
        comp = j.get("compensation") or {}
        jobs.append({
            "company": company, "title": (j.get("title") or "").strip(),
            "location": " / ".join(p for p in places if p),
            # A posting open in more than one place has one address; the
            # place names decide then.
            "country": country if len(places) == 1 else "",
            "url": j.get("jobUrl") or "", "posted": _date(j.get("publishedAt")),
            "type": j.get("employmentType") or "",
            # The summary can run on into a paragraph of caveats after a
            # bullet; the range is the part before it.
            "pay": (comp.get("compensationTierSummary")
                    or comp.get("scrapeableCompensationSalarySummary")
                    or "").split(" • ")[0].strip(),
            "years": years_asked(j.get("descriptionPlain") or ""),
        })
    return jobs


def _lever_pay(salary: dict | None) -> str:
    if not salary or not salary.get("min"):
        return ""
    lo, hi = salary["min"], salary.get("max") or salary["min"]
    money = f"${lo / 1000:.0f}K – ${hi / 1000:.0f}K"
    return money if (salary.get("currency") or "USD") == "USD" else ""


def from_lever(company: str, data: list) -> list[dict]:
    jobs = []
    for j in data or []:
        cats = j.get("categories") or {}
        places = cats.get("allLocations") or [cats.get("location") or ""]
        if j.get("workplaceType") == "remote":
            places = list(places) + ["Remote"]
        text = " ".join([j.get("descriptionPlain") or "",
                         j.get("additionalPlain") or ""] +
                        [_plain(item.get("content", ""))
                         for item in j.get("lists") or []])
        jobs.append({
            "company": company, "title": (j.get("text") or "").strip(),
            "location": " / ".join(p for p in places if p),
            "country": (j.get("country") or "") if len(places) == 1 else "",
            "url": j.get("hostedUrl") or "", "posted": _date(j.get("createdAt")),
            "type": cats.get("commitment") or "",
            "pay": _lever_pay(j.get("salaryRange")),
            "years": years_asked(text),
        })
    return jobs


READ = {"greenhouse": from_greenhouse, "ashby": from_ashby, "lever": from_lever}


# --- which postings could fit ------------------------------------------------

_NOT_FULL_TIME = re.compile(r"intern|part|contract|temp|season|freelance", re.I)


def could_fit(job: dict, today: datetime.date | None = None,
              max_age_days: int = MAX_AGE_DAYS,
              max_years: int = MAX_YEARS) -> bool:
    """The hard cuts. Everything past them is ranking, not filtering."""
    if not job.get("title") or not job.get("url"):
        return False
    if _NOT_FULL_TIME.search(job.get("type") or ""):
        return False
    if not in_us(job.get("location", ""), job.get("country", "")):
        return False
    if job.get("years") is not None and job["years"] > max_years:
        return False
    if job.get("posted"):
        today = today or datetime.date.today()
        age = (today - datetime.date.fromisoformat(job["posted"])).days
        if age > max_age_days:
            return False
    return True


# --- finding the boards ------------------------------------------------------

class Unreachable(RuntimeError):
    """A board could not be read, as opposed to not existing."""


def get_json(url: str, timeout: int = 25):
    """The parsed JSON at `url`; None if there is nothing there (404).

    The systems refuse urllib's default User-Agent (Ashby answers 403), so a
    plain one is sent. Anything other than a 404 raises Unreachable, so a
    network blip is never recorded as "this firm has no board".
    """
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; jobagent)",
        "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise Unreachable(f"{exc.code} from {url}") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise Unreachable(f"{type(exc).__name__} from {url}") from exc


# Hosts that are not the firm's own site, so their name is not its name.
_NOT_THEIR_SITE = re.compile(
    r"angel\.co|wellfound|linkedin|ycombinator|crunchbase|facebook|twitter|"
    r"x\.com|github|notion\.site|medium\.com|substack|google\.", re.I)


def slugs(name: str, website: str = "") -> list[str]:
    """Board slugs worth trying for a firm, most likely first."""
    out = []
    host = urllib.parse.urlparse(
        website if "//" in (website or "") else f"//{website or ''}").netloc
    host = host.lower().removeprefix("www.")
    if host and not _NOT_THEIR_SITE.search(host):
        out.append(re.sub(r"[^a-z0-9-]", "", host.split(".")[0]))
    words = re.findall(r"[a-z0-9]+", (name or "").lower())
    if words:
        out += ["".join(words), "-".join(words)]
    seen = []
    for s in out:
        if s and s not in seen:
            seen.append(s)
    return seen


# Words a firm's name carries in one place and drops in another: "Northwind AI"
# on YC is "Northwind" on its board. Anything else that differs is a different
# firm: "Lakeside" is not "Lakeside Dental Group".
_NAME_TAIL = re.compile(r"(?:ai|hq|labs?|technologies|technology|tech|app|"
                        r"finance|financial|inc)$")


def same_firm(a: str, b: str) -> bool:
    a, b = company_id.key(a), company_id.key(b)
    if not a or not b:
        return False
    return a == b or _NAME_TAIL.sub("", a) == b or _NAME_TAIL.sub("", b) == a


def _theirs(company: str, system: str, data) -> bool:
    """Whether a board that answered is this firm's. Only Greenhouse says
    whose it is; the other two are taken on the slug."""
    if system != "greenhouse":
        return True
    named = {j.get("company_name") or ""
             for j in (data or {}).get("jobs") or []} - {""}
    return not named or any(same_firm(company, n) for n in named)


def find_board(company: str, website: str = "", fetch=get_json):
    """(system, slug, data) for the firm's board, or None if it has none on
    any of the three. Raises Unreachable if a system could not be asked."""
    for slug in slugs(company, website):
        for system, url in SYSTEMS.items():
            data = fetch(url.format(slug=urllib.parse.quote(slug)))
            if data is None:
                continue
            if _theirs(company, system, data):
                return system, slug, data
    return None


# --- which firms -------------------------------------------------------------

def yc_firms(companies: list[dict], industries=INDUSTRIES,
             places=_FROM_ENV) -> list[dict]:
    """The hiring YC firms in the places and industries this search is for.
    `companies` is yc-oss's hiring list; `places` is place_pattern() unless
    given, and None for anywhere."""
    if places is _FROM_ENV:
        places = place_pattern()
    firms = []
    for c in companies or []:
        if c.get("status") not in (None, "", "Active"):
            continue
        where = " ".join([c.get("all_locations") or ""] +
                         list(c.get("regions") or []))
        if places is not None and not places.search(where):
            continue
        what = " ".join([c.get("industry") or "", c.get("subindustry") or ""] +
                        list(c.get("industries") or []) +
                        list(c.get("tags") or []))
        if industries is not None and not industries.search(what):
            continue
        firms.append({"company": c.get("name") or "",
                      "website": c.get("website") or "",
                      "about": c.get("one_liner") or "",
                      "size": c.get("team_size"),
                      "source": f"YC {c.get('batch') or ''}".strip()})
    return [f for f in firms if f["company"]]


def added_firms() -> list[dict]:
    """Firms added by hand, each {"company", optional "website", optional
    "board": "system:slug" for a board whose slug cannot be guessed}."""
    return list(storage.read(ADDED, []) or [])


def add_firm(company: str, website: str = "", board: str = "") -> dict:
    entry = {"company": company.strip()}
    if website:
        entry["website"] = website.strip()
    if board:
        system, _, slug = board.partition(":")
        if system not in SYSTEMS or not slug:
            raise ValueError(f"board should be one of {', '.join(SYSTEMS)}"
                             f" and a slug, as greenhouse:northwind")
        entry["board"] = f"{system}:{slug}"
    key = company_id.key(company)

    def change(current):
        kept = [f for f in current or []
                if company_id.key(f.get("company", "")) != key]
        return kept + [entry]
    storage.update(ADDED, change, default=[])
    # A changed entry must be looked up again, not served from the index.
    storage.update(INDEX, lambda cur: {k: v for k, v in (cur or {}).items()
                                       if k != key}, default={})
    storage.write(POSTINGS, {})
    return entry


def firms(any_industry: bool = False, fetch=get_json) -> list[dict]:
    """Every firm this search watches: the YC list, then the added ones,
    which win where the two name the same firm."""
    try:
        yc = yc_firms(fetch(YC_HIRING) or [],
                      industries=None if any_industry else INDUSTRIES)
    except Unreachable as exc:
        print(f"  YC list unreachable ({exc}); using added firms only")
        yc = []
    by_key = {company_id.key(f["company"]): f for f in yc}
    for f in added_firms():
        key = company_id.key(f["company"])
        by_key[key] = {**by_key.get(key, {}), **f, "source": "added"}
    return [f for k, f in by_key.items() if k]


# --- one pass ----------------------------------------------------------------

def _stale(stamp: str, limit: datetime.timedelta,
           now: datetime.datetime) -> bool:
    try:
        return now - datetime.datetime.fromisoformat(stamp) > limit
    except (TypeError, ValueError):
        return True


def _read_firm(firm: dict, known: dict | None, now: datetime.datetime,
               fetch) -> tuple[dict, list[dict]]:
    """(index entry, postings) for one firm. Uses the board the index or
    the added entry names, and looks for one only when neither does or the
    index's answer is old."""
    company = firm["company"]
    entry = {"company": company, "checked": now.isoformat(timespec="seconds")}
    if firm.get("board"):
        system, _, slug = firm["board"].partition(":")
        data = fetch(SYSTEMS[system].format(slug=urllib.parse.quote(slug)))
        found = (system, slug, data) if data is not None else None
    elif known and not _stale(known.get("checked"),
                              datetime.timedelta(days=INDEX_DAYS), now):
        if not known.get("system"):
            return known, []
        data = fetch(SYSTEMS[known["system"]].format(
            slug=urllib.parse.quote(known["slug"])))
        # A board that has gone is looked for again next time.
        found = ((known["system"], known["slug"], data)
                 if data is not None else None)
        if found is None:
            return dict(entry, checked=""), []
        entry["checked"] = known["checked"]
    else:
        found = find_board(company, firm.get("website", ""), fetch=fetch)
    if not found:
        return dict(entry, system="", slug=""), []
    system, slug, data = found
    jobs = READ[system](company, data)
    return dict(entry, system=system, slug=slug, open=len(jobs)), jobs


def refresh(any_industry: bool = False, force: bool = False,
            fetch=get_json, workers: int = 8,
            now: datetime.datetime | None = None) -> list[dict]:
    """Every posting on every watched board, read fresh when the last read
    is older than POSTINGS_HOURS (or `force`), from the cache otherwise.
    Unfiltered: could_fit and the ranking are the caller's."""
    now = now or datetime.datetime.now()
    cached = storage.read(POSTINGS, {}) or {}
    if (not force and cached.get("jobs") is not None
            and cached.get("any_industry", False) == any_industry
            and not _stale(cached.get("fetched"),
                           datetime.timedelta(hours=POSTINGS_HOURS), now)):
        return cached["jobs"]

    watched = firms(any_industry=any_industry, fetch=fetch)
    index = storage.read(INDEX, {}) or {}
    jobs, unreachable = [], 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_read_firm, f,
                               index.get(company_id.key(f["company"])),
                               now, fetch): f for f in watched}
        for future in concurrent.futures.as_completed(futures):
            firm = futures[future]
            try:
                entry, found = future.result()
            except Unreachable:
                unreachable += 1
                continue
            entry.update({k: firm[k] for k in ("website", "about", "size",
                                                "source") if firm.get(k)})
            index[company_id.key(firm["company"])] = entry
            for job in found:
                job["firm_open"] = len(found)
            jobs += found
    storage.write(INDEX, index)
    storage.write(POSTINGS, {"fetched": now.isoformat(timespec="seconds"),
                             "any_industry": any_industry, "jobs": jobs})
    boards = sum(1 for f in watched
                 if index.get(company_id.key(f["company"]), {}).get("system"))
    print(f"  {len(watched)} startup(s) watched, {boards} with a board found, "
          f"{len(jobs)} posting(s) open"
          + (f", {unreachable} unreachable this time" if unreachable else ""))
    return jobs


def fetch(any_industry: bool = False, force: bool = False,
          today: datetime.date | None = None) -> list[dict]:
    """The postings that pass the hard cuts, each with its `boost`, in the
    shape job_alerts.fetch returns so job_feed can take both."""
    out = []
    for job in refresh(any_industry=any_industry, force=force):
        if could_fit(job, today=today):
            out.append(dict(job, boost=boost(job["title"]), source="startup"))
    return out


def board_list() -> list[dict]:
    """The index as rows for display: firms with a board, most open first."""
    rows = [dict(v, page=BOARD_PAGE[v["system"]].format(slug=v["slug"]))
            for v in (storage.read(INDEX, {}) or {}).values()
            if v.get("system")]
    return sorted(rows, key=lambda r: -(r.get("open") or 0))
