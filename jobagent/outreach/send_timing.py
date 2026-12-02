"""When to send: which days, hours and weeks his first-touch emails got answered.

Measured from reply_ledger, one unit per email that reached someone, with
silence counted only once it is older than his replies take to arrive. Every
rate is shrunk toward his overall rate (core/beta_rates), so a weekday with
nine emails cannot read as a 40% day.

The data has a hard limit worth saying up front: he chooses when to send,
and the choice is not random. Batches go out at whatever hour suits the
season, to different firms in different markets. So
a gap between two windows is at best a hint, and the recommendation only
moves off conventional guidance when a gap is large, credible at
beta_rates.CLAIM, and survives comparing like with like inside each quarter.

Where the data cannot decide, the recommendation is the conventional one,
and says so:

  CONVENTIONAL   Tuesday to Thursday, 08:00-11:00 in the recipient's
                 morning (US Eastern for most finance desks), not on a federal
                 holiday, the working day either side of one, or a bridge
                 day, and not between 20 December and 2 January.

That is the common guidance for cold professional email -- arrive near the
top of the inbox when the reader is starting the day, not into a weekend or
a holiday backlog -- and nothing here measured it. The tool never sends;
this only says when he might press Send on a draft.
"""

import collections
import datetime

from jobagent.core import beta_rates as br, us_holidays
from jobagent.outreach import reply_ledger
from jobagent.outreach.reply_ledger import DAYS, ET, WINDOWS

CONVENTIONAL_DAYS = ("Tue", "Wed", "Thu")
CONVENTIONAL_WINDOW = ("08:00-11:00", 8, 11)
# The Christmas-to-New-Year stretch when offices empty, inclusive.
DEAD_ZONE = ((12, 20), (1, 2))

# Holidays that empty offices for a long weekend, so the working day either
# side is lost too: travel out, and a backlog on the way back. The others --
# Columbus Day and Veterans Day above all, when banks and the stock market
# stay open -- block only the day itself.
MAJOR = {"New Year's Day", "Memorial Day", "Independence Day", "Labor Day",
         "Thanksgiving", "Christmas Day"}

# Below CLAIM but worth a mention beside conventional timing that agrees.
LEAN = 0.90

# A split has to cover this many decided emails on both sides before it is
# allowed to change a recommendation. Below it, the interval is too wide to
# move on whatever the point estimate says.
MIN_ARM = 25


def _quarter(unit: dict) -> str:
    day = datetime.date.fromisoformat(unit["sent_et"][:10])
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


def split(units: list[dict], test, base: tuple) -> dict:
    """Group A (test true) against everyone else, raw and within quarters."""
    a = [u for u in units if test(u)]
    b = [u for u in units if not test(u)]
    hits = lambda us: sum(u["status"] == "replied" for u in us)
    out = {"group": br.summary(hits(a), len(a), base),
           "rest": br.summary(hits(b), len(b), base)}
    if a and b:
        out["vs_rest"] = br.compare(hits(a), len(a), hits(b), len(b), base)
        strata = collections.defaultdict(lambda: [[], []])
        for u in units:
            strata[_quarter(u)][0 if test(u) else 1].append(u)
        out["within_quarter"] = br.pooled_compare(
            [(hits(x), len(x), hits(y), len(y)) for x, y in strata.values()], base)
        both = (out["vs_rest"]["p_better"], out["within_quarter"]["p_better"])
        if min(len(a), len(b)) < MIN_ARM:
            out["verdict"] = "too few"
        else:
            raw, inner = (br.verdict(p) for p in both)
            out["verdict"] = raw if raw == inner else "unclear"
    else:
        out["verdict"] = "too few"
    return out


def analyse(units: list[dict] | None = None) -> dict:
    """Shrunk reply rates by weekday, window and holiday proximity."""
    if units is None:
        recs = reply_ledger.records()
        cutoff = reply_ledger.reply_cutoff(recs)
        units = reply_ledger.units(recs, cutoff["cutoff"])
    else:
        cutoff = None
    done = reply_ledger.decided(units)
    hits = sum(u["status"] == "replied" for u in done)
    base = br.prior(hits, len(done))
    status = collections.Counter(u["status"] for u in units)
    result = {
        "cutoff": cutoff,
        "status": dict(status),
        "decided": len(done),
        "replies": hits,
        "overall": br.summary(hits, len(done), base),
        "span": ((done[0]["sent_et"][:10], done[-1]["sent_et"][:10])
                 if done else None),
        "weekday": {d: split(done, lambda u, d=d: u["weekday"] == d, base)
                    for d in DAYS},
        "window": {w: split(done, lambda u, w=w: u["window"] == w, base)
                   for w, _, _ in WINDOWS},
        "slices": {
            "Tue-Thu": split(done, lambda u: u["weekday"] in CONVENTIONAL_DAYS, base),
            "weekend": split(done, lambda u: u["weekend"], base),
            "business hours (Mon-Fri 08:00-18:00)":
                split(done, lambda u: u["business_hours"], base),
            "Tue-Thu 08:00-11:00": split(
                done, lambda u: u["weekday"] in CONVENTIONAL_DAYS
                and u["window"] == CONVENTIONAL_WINDOW[0], base),
        },
        "holiday": {
            "holiday season (Thanksgiving-New Year)":
                split(done, lambda u: u["holiday_season"], base),
            "week with a federal holiday":
                split(done, lambda u: u["holiday_week"], base),
            "within 2 days of a holiday":
                split(done, lambda u: u["within_2_days"], base),
            "bridge day (e.g. Friday after Thanksgiving)":
                split(done, lambda u: u["bridge_day"], base),
        },
    }
    result["by_day_and_window"] = _grid(done, base)
    return result


def _grid(done: list[dict], base: tuple) -> dict:
    cells = collections.defaultdict(lambda: [0, 0])
    for u in done:
        cell = cells[(u["weekday"], u["window"])]
        cell[0] += u["status"] == "replied"
        cell[1] += 1
    return {f"{d} {w}": br.summary(h, n, base) for (d, w), (h, n) in cells.items()}


# ---------------------------------------------------------------------------
# The recommendation.

def _measured_days(stats: dict | None) -> tuple[tuple, str]:
    """The days to recommend, and whether his own data moved them."""
    days = list(CONVENTIONAL_DAYS)
    moved = []
    for d, s in ((stats or {}).get("weekday") or {}).items():
        if s.get("verdict") == "higher" and d not in days and d not in ("Sat", "Sun"):
            days.append(d)
            moved.append(f"+{d}")
        elif s.get("verdict") == "lower" and d in days and len(days) > 1:
            days.remove(d)
            moved.append(f"-{d}")
    order = {d: i for i, d in enumerate(DAYS)}
    return tuple(sorted(days, key=order.get)), ", ".join(moved)


def _measured_window(stats: dict | None) -> tuple[tuple, str]:
    windows = (stats or {}).get("window") or {}
    best = [w for w, s in windows.items() if s.get("verdict") == "higher"]
    conventional = windows.get(CONVENTIONAL_WINDOW[0], {})
    if best and conventional.get("verdict") != "higher":
        name = best[0]
        _, start, end = next(x for x in WINDOWS if x[0] == name)
        if 7 <= start and end <= 18:       # only ever a working-hours window
            return (name, start, end), name
    return CONVENTIONAL_WINDOW, ""


def _dead_zone(day: datetime.date) -> bool:
    (m1, d1), (m2, d2) = DEAD_ZONE
    return (day.month, day.day) >= (m1, d1) or (day.month, day.day) <= (m2, d2)


def blocked(day: datetime.date) -> str:
    """Why a day is a poor one to land in an inbox, or "" if it is fine."""
    if day.weekday() >= 5:
        return "weekend"
    if us_holidays.is_holiday(day):
        return us_holidays.nearest(day)[0]
    if us_holidays.bridge_day(day):
        return "bridge day"
    one = datetime.timedelta(days=1)
    for step in (one, -one):
        nxt = day + step
        while nxt.weekday() >= 5:
            nxt += step
        if us_holidays.is_holiday(nxt):
            name = us_holidays.nearest(nxt)[0]
            if name in MAJOR:
                return f"next to {name}"
    if _dead_zone(day):
        return "Christmas-New Year"
    return ""


def recommend(now: datetime.datetime | None = None,
              stats: dict | None = None) -> dict:
    """The next send window at or after `now`, and the reasoning."""
    now = (now or datetime.datetime.now(ET)).astimezone(ET)
    days, day_moves = _measured_days(stats)
    (wname, start, end), window_move = _measured_window(stats)
    basis = "measured" if (day_moves or window_move) else "conventional"
    for offset in range(0, 45):
        day = now.date() + datetime.timedelta(days=offset)
        if DAYS[day.weekday()] not in days or blocked(day):
            continue
        begin = datetime.datetime(day.year, day.month, day.day, start, tzinfo=ET)
        finish = datetime.datetime(day.year, day.month, day.day, end, tzinfo=ET)
        if finish <= now:
            continue
        begin = max(begin, now.replace(second=0, microsecond=0))
        return {
            "start": begin, "end": finish,
            "days": days, "window": wname, "basis": basis,
            "label": f"{DAYS[day.weekday()]} {day:%b} {day.day}, "
                     f"{begin:%H:%M}-{finish:%H:%M} ET",
            "skipped": _skipped(now.date(), day),
            "moves": ", ".join(m for m in (day_moves, window_move) if m),
        }
    return {"start": None, "end": None, "days": days, "window": wname,
            "basis": basis, "label": "no window in the next six weeks",
            "skipped": [], "moves": ""}


def _skipped(first: datetime.date, chosen: datetime.date) -> list[str]:
    """The reasons the days before `chosen` were passed over, once each."""
    seen = []
    day = first
    while day < chosen:
        why = blocked(day)
        if why and why != "weekend" and why not in seen:
            seen.append(why)
        day += datetime.timedelta(days=1)
    return seen


_STATS: dict = {}


def cached_stats() -> dict | None:
    """The analysis over the ledger on disk, once per process; None if empty."""
    if "value" not in _STATS:
        try:
            stats = analyse()
            _STATS["value"] = stats if stats["decided"] else None
        except Exception:
            _STATS["value"] = None
    return _STATS["value"]


def send_line(now: datetime.datetime | None = None) -> str:
    """One line for a draft's header: when to press Send, and on what basis."""
    stats = cached_stats()
    rec = recommend(now, stats)
    if rec["basis"] == "conventional":
        why = "conventional timing"
        # Say so when his own mail leans the same way without proving it: a
        # reader deciding whether to wait until Tuesday deserves the number.
        lean = ((stats or {}).get("slices") or {}).get("Tue-Thu 08:00-11:00") or {}
        vs = lean.get("vs_rest") or {}
        if vs.get("p_better", 0) >= LEAN:
            g, r = lean["group"], lean["rest"]
            why += (f"; his replies lean the same way, {g['rate']:.0%} of "
                    f"{g['n']} against {r['rate']:.0%} of {r['n']}, not proven")
        else:
            why += "; his own replies do not single out a better day or hour"
    else:
        why = f"moved from conventional by his own replies ({rec['moves']})"
    skipped = (f"; skipping {', '.join(rec['skipped'])}" if rec["skipped"] else "")
    return f"{rec['label']}  ({why}{skipped})"


def announce() -> None:
    """Printed after a run that left drafts: when to press Send on them."""
    try:
        line = send_line()
    except Exception as exc:          # timing advice must never stop a run
        line = f"unavailable ({type(exc).__name__})"
    print(f"When to send: {line}")


# ---------------------------------------------------------------------------
# Reporting.

def _fmt(s: dict) -> str:
    if not s["n"]:
        return "   n=0"
    return (f"{s['rate']:5.1%} [{s['low']:4.1%}-{s['high']:5.1%}]  "
            f"{s['hits']:2d}/{s['n']:<3d}")


def _line(name: str, sp: dict) -> str:
    g = sp["group"]
    vs = sp.get("vs_rest")
    p = f"P(better than rest) {vs['p_better']:4.0%}" if vs else ""
    return f"  {name:42s} {_fmt(g)}  {p}  {sp['verdict']}"


def report(stats: dict | None = None) -> dict:
    stats = stats or analyse()
    o = stats["overall"]
    print("\nFIRST-TOUCH REPLY RATE BY SEND TIME (New York time)")
    print(f"{stats['decided']} decided emails, {stats['replies']} replied, "
          f"{stats['span'][0]} to {stats['span'][1]}; statuses {stats['status']}")
    print(f"overall {_fmt(o)}  (shrunk rate [90% interval] replies/emails)\n")
    for title, key in (("day of week", "weekday"), ("time of day", "window"),
                       ("slices", "slices"), ("holidays", "holiday")):
        print(f"--- {title} ---")
        for name, sp in stats[key].items():
            print(_line(name, sp))
        print()
    rec = recommend(stats=stats)
    print(f"next window: {rec['label']} ({rec['basis']})")
    return stats


def run() -> None:
    report()
