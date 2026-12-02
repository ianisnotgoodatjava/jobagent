"""Which ways of writing went with replies, and which only looked like it.

Each pattern is a yes/no question about an email -- does the hook name the
person's own work, is it over 200 words, does it ask "If you have 15-20
minutes" -- and each is tested the same way send_timing tests a weekday: a
shrunk reply rate for the emails that do it against the ones that do not,
with a credible interval, then the same comparison inside each quarter so a
pattern he adopted in the month replies happened to rise is not credited
with the rise.

The honest expectation, written before the data was read: little of this
will clear the bar. Replies follow who he writes to far more than how
(style_check's note on Norworth and JRS), the emails within any one month are
close to identical in shape, and there are a few dozen replies in all. A
pattern is only reported as mattering when it clears beta_rates.CLAIM on
both comparisons with send_timing.MIN_ARM emails on each side. Everything
else is printed as "unclear", which is the finding, not a failure.

What the drafting flow takes from this: prompt_block() and draft_notes(),
both of which say nothing beyond a single line unless a pattern actually
cleared the bar.
"""

from jobagent.core import beta_rates as br
from jobagent.outreach import reply_ledger
from jobagent.outreach.send_timing import MIN_ARM, split

# (name, test). Names read as the thing the email does.
PATTERNS = (
    ("subject is his usual template", lambda u: u["subject_form"] == "usual"),
    ("subject is not his usual template",
     lambda u: u["subject_form"].startswith("other")),
    ("under 150 words", lambda u: u["words"] < 150),
    ("150-200 words", lambda u: 150 <= u["words"] <= 200),
    ("over 200 words", lambda u: u["words"] > 200),
    ("4 or more body paragraphs", lambda u: u["paragraphs"] >= 4),
    ('opens "Dear"', lambda u: u["greeting"] == "Dear"),
    ('"I hope you\'re doing well"', lambda u: u["hope_well"]),
    ("names his current employer", lambda u: u["mentions_employer"]),
    ("hook: their own work", lambda u: u["hook"] == "their work"),
    ("hook: their background", lambda u: u["hook"] == "their background"),
    ("hook: the team or firm", lambda u: u["hook"] == "the team or firm"),
    ("hook: general interest in the field", lambda u: u["hook"] == "general interest"),
    ("hook: a referral or shared background",
     lambda u: u["hook"] in ("referral", "shared background")),
    ("specific to the person (names their work)", lambda u: u["specificity"] == 2),
    ("about the person at all (work or background)", lambda u: u["specificity"] >= 1),
    ("mentions the posting or role", lambda u: u["mentions_posting"]),
    ("tells a personal story", lambda u: u["personal_story"]),
    ("asks about their career path", lambda u: u["asks_career_path"]),
    ('asks "If you have 15-20 minutes"', lambda u: u["ask"] == "If you have 15-20 minutes"),
    ('asks for "a brief 15-20 minute call"', lambda u: u["ask"] == "a brief 15-20 minute call"),
    ("names a time frame (coming weeks, sometime)", lambda u: u["names_a_window"]),
    ("offers to meet in person", lambda u: u["offers_in_person"]),
    ("mentions the attached resume", lambda u: u["mentions_resume"]),
    ('"Thank you for your time"', lambda u: u["thanks_line"]),
    ('"I look forward to..."', lambda u: u["looks_forward"]),
    ('signs off "Best regards"', lambda u: u["sign_off"] == "best regards"),
    ("asks a literal question (?)", lambda u: u["questions"] > 0),
)


def analyse(units: list[dict] | None = None) -> dict:
    if units is None:
        units = reply_ledger.units(reply_ledger.records())
    done = reply_ledger.decided(units)
    hits = sum(u["status"] == "replied" for u in done)
    base = br.prior(hits, len(done))
    return {
        "decided": len(done), "replies": hits,
        "overall": br.summary(hits, len(done), base),
        "patterns": {name: split(done, test, base) for name, test in PATTERNS},
    }


def credible(stats: dict) -> list[tuple[str, dict]]:
    """The patterns that cleared the bar, strongest first."""
    out = [(name, sp) for name, sp in stats["patterns"].items()
           if sp["verdict"] in ("higher", "lower")]
    return sorted(out, key=lambda p: -abs(p[1]["vs_rest"]["diff"]))


_STATS: dict = {}


def cached() -> dict | None:
    if "value" not in _STATS:
        try:
            stats = analyse()
            _STATS["value"] = stats if stats["decided"] else None
        except Exception:
            _STATS["value"] = None
    return _STATS["value"]


def prompt_block(stats: dict | None = None) -> str:
    """For the drafting prompt: what replies say, and how little."""
    stats = stats or cached()
    if not stats:
        return ""
    found = credible(stats)
    head = (f"WHAT GOT REPLIES — {stats['decided']} of his first-touch emails "
            f"that reached someone and are old enough to judge, "
            f"{stats['replies']} answered.")
    if not found:
        return (head + "\nNo way of writing in them is credibly tied to more "
                "replies: replies follow who he\nwrites to more than how. Keep "
                "to his usual form above; an example marked GOT A\nREPLY shows "
                "rhythm, not a formula to copy.")
    lines = [head, "These differences held up after shrinkage and within each "
             "quarter; lean on them:"]
    for name, sp in found:
        g, r = sp["group"], sp["rest"]
        word = "more" if sp["verdict"] == "higher" else "fewer"
        lines.append(f"  - {name}: {word} replies ({g['rate']:.0%} of {g['n']} "
                     f"against {r['rate']:.0%} of {r['n']}).")
    return "\n".join(lines)


def draft_notes(body: str, subject: str = "", stats: dict | None = None) -> list[str]:
    """Where a draft goes against a pattern that credibly mattered."""
    stats = stats or cached()
    if not stats:
        return []
    found = credible(stats)
    if not found:
        return []
    from jobagent.outreach.reply_ledger import content
    unit = content(subject, body)
    tests = dict(PATTERNS)
    notes = []
    for name, sp in found:
        present = bool(tests[name](unit))
        g = sp["group"]
        if sp["verdict"] == "higher" and not present:
            notes.append(f"does not do what went with more replies: {name} "
                         f"({g['rate']:.0%} of {g['n']})")
        elif sp["verdict"] == "lower" and present:
            notes.append(f"does what went with fewer replies: {name} "
                         f"({g['rate']:.0%} of {g['n']})")
    return notes


def report(stats: dict | None = None) -> dict:
    from jobagent.outreach.send_timing import _line, _fmt
    stats = stats or analyse()
    print(f"\nWRITING PATTERNS AND REPLIES — {stats['decided']} decided, "
          f"{stats['replies']} replied; overall {_fmt(stats['overall'])}")
    print(f"(a verdict needs P >= {br.CLAIM:.0%} raw and within quarters, and "
          f"{MIN_ARM}+ emails each side)\n")
    for name, sp in stats["patterns"].items():
        print(_line(name, sp))
    return stats
