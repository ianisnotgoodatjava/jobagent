"""Candidate title extractor -- developed against the real confirmation bodies."""
import re, html

# Words that make a capture plausibly a job title.
TITLEISH = re.compile(
    r"\b(analyst|associate|trader|trading|intern|manager|specialist|assistant|"
    r"engineer|coordinator|consultant|advisor|adviser|banker|underwriter|"
    r"strategist|researcher|research|developer|accountant|auditor|controller|"
    r"director|officer|representative|generalist|partner|clerk|administrator|"
    r"operations|sales|finance|financial|credit|risk|portfolio|investment|"
    r"equity|quantitative|treasury|programme|program|rotation|rotational|"
    r"wholesaler|actuar|modeling|surveillance|solutions|management)\b", re.I)

# A capture that is really boilerplate, a greeting, or a company name.
BAD_START = re.compile(
    r"^(you|your|our|we|us|this|that|it|is|was|has|have|and|with|at|in|for|to|"
    r"of|thank|thanks|dear|hello|hi|please|the following|a career|joining|"
    r"employment|a position|a role|the position|the role|careers?|"
    r"working|opportunities)\b", re.I)

# Requisition ids: leading "R-604213 ", "18402 ", "Req52906 - ", "58214 - ",
# "SEG0000002L" suffixes, trailing "(25010262)", "- 2500123".
REQ_LEAD = re.compile(r"^(?:re\s*:\s*)?(?:req(?:uisition)?\s*(?:id)?\s*[:#]?\s*)?"
                      # A bare year opening the title is part of it, not a
                      # requisition: "2026 Advisory Fall Analyst - NYC" was
                      # being filed as "Advisory Fall Analyst - NYC".
                      r"(?!(?:19|20)\d{2}\s+[A-Za-z])"
                      # The ATS code must be hyphen-glued to the id
                      # ("40217752-WD Credit ..."); a space-separated word is
                      # part of the title ("R-604213 CIB Markets ...").
                      r"[A-Z]{0,4}[-–]?\d{3,}(?:[-–][A-Z]{2,3})?[A-Z]{0,3}\s*[-–:]?\s*", re.I)

# Clause openers that can never occur inside a job title -- everything from
# here on is the sentence continuing, not part of the role.
TAIL_CLAUSE = re.compile(
    r"\s+(?:and\s+(?:thank|we|for|are|is|considering|encourage)|"
    r"has\s+been|have\s+been|"
    r"we\s+(?:are|have|will|would|hope|wanted|appreciate|regret|know|"
    r"received|value|look)|"
    r"and\s+we\b|but\s+|so\s+|because\s+|which\s+|"
    r"in\s+your\s+career|on\s+\w+\s+\d{1,2},\s*\d{4}|"
    r"and\s+for\s+(?:your|applying)|for\s+(?:your|taking)\s+|"
    # Unwrapped bodies run the sign-off straight onto the title: "...Fall
    # Analyst - NYC Thank you for your interest in <Firm>!".
    r"thank(?:s|\s+you)\b)\b.*$", re.I)

LEAD_ARTICLE = re.compile(r"^(?:the|our|a|an|this|your)\s+", re.I)
# A requisition's state, not part of the job title.
STATUS_TRAIL = re.compile(
    r"\s*\((?:open|closed|evergreen|internal|external|remote|hybrid|on-?site)\)\s*$", re.I)
# Where the job sits, also not part of its title: Calmere posts "Product
# Analyst, Digital Assets - Wealth Management & Trading Solutions (Hybrid -
# NYC)", and with the parenthetical still attached the title is 85 characters,
# over the limit _ok enforces, so the whole confirmation parsed as no title at
# all.
PLACE_TRAIL = re.compile(
    r"\s*\([^)]*\b(?:hybrid|remote|on-?site|in-?office|in\s+office)\b[^)]*\)\s*$",
    re.I)
# Lead-ins a subject-line capture drags along: "Application Received - Associate,
# Investor Research", "the position of Analyst-Risk Management".
LEAD_PHRASE = re.compile(
    # \b after re/fwd/update: without it, this matched the first two letters
    # of "Research Analyst..." as the "Re:" reply prefix and stripped them,
    # silently turning "Research Analyst" into "search Analyst" and creating
    # a duplicate JNC Research row that couldn't be recognized as the same
    # application already on the sheet.
    r"^(?:application\s+(?:received|confirmation|for)|thank you for applying(?:\s+to)?|"
    r"re\b|fwd\b|update(?:\s+on)?\b)\s*[-–:]?\s*|"
    r"^(?:the\s+)?(?:position|role|opening|opportunity|vacancy)\s+(?:of|for)\s+", re.I)
# A trailing requisition id. Three branches rather than one optional
# keyword, so that a bare four-digit year survives: LinkedIn's "Investment
# Banking Analyst 2026" and XFG's "2026 Advisory Fall Analyst" name a class
# year, which is part of the title and the only thing telling two years of the
# same programme apart. A number introduced by "Job ID#" is still stripped
# whatever it looks like, since that is what the keyword means.
REQ_TRAIL = re.compile(
    r"\s*[-–(,:]?\s*\(?\s*(?:"
    r"req(?:uisition)?\s*(?:id)?\s*[:#]?\s*[A-Z]{0,4}[-–]?\d{3,}[A-Z]{0,3}"
    r"|[A-Z]{1,4}[-–]?\d{4,}[A-Z]{0,3}"
    r"|(?!(?:19|20)\d{2}\s*\)?\s*$)\d{4,}[A-Z]{0,3}"
    r")\s*\)?\s*$", re.I)
REQ_INFIX = re.compile(r"[-–]?\s*\b[A-Z]{2,4}\d{6,}[A-Z]?\b\s*", re.I)

_STOP = (r"position|role|opportunit(?:y|ies)|opening|req(?:uisition)?|job|"
         r"vacancy|posting")


def clean_html(text: str) -> str:
    # Plain-text ATS mail is CRLF-wrapped. Left in place, a stray \r sits
    # *inside* a capture (the patterns only stop at \n), which is how
    # "Trader I - Agency Securities Trading, 117302BR We" happened.
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>|</li>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\xa0‌​]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    # A newline between "(" and ")" is a wrapped parenthetical, never a
    # paragraph break: Calmere mails "the Financial Analyst (Hybrid\n -
    # NYC, Newark, NJ, Edgewood, NY) position at Calmere", and since the
    # title patterns stop at \n the whole title was unreachable. The unwrap
    # rule below cannot help -- the continuation starts with a dash, not a
    # letter.
    text = re.sub(r"\(([^()]*)\)",
                  lambda m: "(" + re.sub(r"\s*\n\s*", " ", m.group(1)) + ")",
                  text)
    # ATS mail is hard-wrapped mid-sentence ("...the position of Business\n
    # Analyst."). Rejoin a line to the next unless it ended a sentence, so a
    # title is never split across the newline the patterns stop at.
    return re.sub(r"(?<![.!?:;])\n[ \t]*(?=[A-Za-z(])", " ", text)


# Ordered most-specific first. Group 1 is always the title.
# Bodies are newline-joined, so `[^\n]` bounds a capture to one line.
_T = r"[^.,;:!?\n|]"        # title chars, stops at sentence punctuation
_TC = r"[^.;:!?\n|]"        # ... but commas allowed ("Analyst, Institutional")
# Commas *and* periods allowed, for a capture whose end is pinned by
# something unambiguous like a requisition id. "Analyst, Global Markets,
# U.S. Institutional Rates and Currency Sales" cannot be read without it.
_TD = r"[^;:!?\n|]"

PATTERNS = [
    # Workday audit line: "Job Application: <name> - R-10354883 Analyst Program I on 03/11/2025"
    re.compile(rf"Job Application:\s*[^\n\-–]*[-–]\s*({_TC}{{4,100}}?)\s+on\s+\d{{1,2}}/\d{{1,2}}/\d{{2,4}}", re.I),
    # Rippling labels the role instead of writing a sentence about it:
    # "*Position:* Trade Analyst - Margin". No other pattern here matches a
    # bare label, so Valford Financial Group's confirmation parsed no title and
    # the row took the company name as its Position.
    re.compile(rf"\*{{0,2}}Position\*{{0,2}}\s*:\s*\*{{0,2}}\s*({_TC}{{4,100}}?)\s*(?:\n|$|Thank(?:s|\s+you)\b)", re.I),
    # "your application for the following position: Sales and Trading Assistant - Municipal Notes."
    # Any of the words a company can call a vacancy: XFG writes "for the
    # following opportunity: 2026 Advisory Fall Analyst - NYC", which the
    # position-only spelling missed -- and the generic "application for X"
    # pattern below cannot rescue it, since BAD_START rightly rejects the
    # "the following ..." it captures instead.
    re.compile(rf"following (?:{_STOP})\s*:\s*({_TC}{{4,100}})", re.I),
    # "application for the position of X", "not to take your application any further for the position of X"
    # Runs to end of sentence; TAIL_CLAUSE trims the "and thank you for..." that
    # often follows, which an `\band\b` stop would have cut mid-title
    # ("QRS - Planning and Strategy Analyst").
    re.compile(rf"\bposition of\s+(?:the\s+)?({_TC}{{4,100}}?)\s*(?:\.|\n|$)", re.I),
    # "We have received your application for Analyst, Global Markets, U.S.
    # Institutional Rates and Currency Sales - R260051837 and are currently
    # reviewing..." — ZNC truncates the subject mid-title, so the body is the
    # only full copy, and the generic "application for X," rule stops at the
    # first comma and files the role as "Analyst". The requisition that
    # follows the dash is what bounds the title here.
    re.compile(rf"received your application for\s+({_TD}{{4,100}}?)\s*[-–]\s*[A-Z]{{0,3}}\d{{5,}}\b", re.I),
    # "for applying to the Associate, Client Solutions, 2025 in New York."
    re.compile(rf"\bfor applying to\s+(?:the|our|a)?\s*({_TC}{{4,100}}?)\s*(?:\.|\n|$)", re.I),
    # "applying for the position of R-604213 Markets Rotational Analyst - Rates Clients."
    re.compile(rf"\b(?:{_STOP})\s+of\s+(?:the\s+)?({_TC}{{4,100}}?)\s*(?:\.|\n|$)", re.I),
    # "...application for Execution Desk Analyst, and we are delighted"
    # "...received your application for our Associate Trader (Institutional Execution Services) role."
    re.compile(rf"\bapplication (?:for|to)\s+(?:our|the|your|this)?\s*({_TC}{{4,100}}?)\s+(?:{_STOP})\b", re.I),
    # "...we received your application for Execution Desk Analyst, and we are..."
    # -- no article, so the capture is anchored by the surrounding words instead.
    re.compile(rf"\bapplication (?:for|to)\s+(?:our|the|your|this)?\s*({_T}{{4,100}}?)\s*(?:,|\.|\n|$)", re.I),
    # "Thanks for applying to our Analyst, Yield Management at Torworth on March 11"
    re.compile(rf"\bapply(?:ing)?\s+to\s+our\s+({_TC}{{4,100}}?)\s+at\s+", re.I),
    # Calmere's Workday confirmation: "Thank you for taking the time to
    # apply to the Product Analyst, Digital Assets - Wealth Management &
    # Trading Solutions (Hybrid - NYC) position at Calmere." The "our"
    # spelling above missed it and no other pattern reads a title that ends
    # at the word "position".
    re.compile(rf"\bappl(?:y|ied|ying)\s+to\s+(?:the|this|a)\s+({_TC}{{4,100}}?)\s+position\s+at\b", re.I),
    # "Thanks for applying to Garcroft Capital Management, L.P. for the Portfolio Analyst, Metals Derivatives position"
    re.compile(rf"\bapply(?:ing)?\s+to\s+.{{2,60}}?\s+for\s+(?:the|our|a)\s+({_TC}{{4,100}}?)\s+(?:{_STOP})\b", re.I),
    # "apply for the Capital and Funding Analyst position", "applying to the X position"
    re.compile(rf"\bappl(?:y|ied|ying)\s+(?:for|to)\s+(?:the|our|a|this)?\s*({_TC}{{4,100}}?)\s+(?:{_STOP})\b", re.I),
    # "submitting an application to Req52906 - Junior Planning Analyst and for your interest"
    re.compile(rf"\bapplication to\s+({_TC}{{4,100}}?)\s+and\s+for\s+your\s+interest", re.I),
    # "interest in the Rotational Analyst position", "interest in the X role"
    re.compile(rf"\binterest(?:ed)? in\s+(?:the|our|a|joining)?\s*({_TC}{{4,100}}?)\s+(?:{_STOP})\b", re.I),
    # "Thank you for your interest in Subscription Lending Portfolio Management, Analyst (6315)."
    re.compile(rf"\binterest in\s+({_TC}{{4,100}}?)\s*(?:\(\d[\w-]*\))?\s*(?:\.|\n|$)", re.I),
    # "candidacy for the X", "consider you for X.", "moving forward with ... for the X position"
    re.compile(rf"\bcandidacy for (?:the|our)?\s*({_TC}{{4,100}}?)\s*(?:\.|\n|$|\bat\b)", re.I),
    re.compile(rf"\bconsider you for\s+(?:the|our|a)?\s*({_TC}{{4,100}}?)\s*(?:\.|\n|$)", re.I),
    re.compile(rf"\bcandidates for (?:the|our)\s+({_TC}{{4,100}}?)\s+(?:{_STOP})\b", re.I),
    # "high interest in the Benchmark Research Analyst (Stewardship) ,"
    re.compile(rf"\bin the\s+({_TC}{{4,100}}?)\s*,\s*however", re.I),
    # "with relation to Balanced Mandates Portfolio - Analyst We have received"
    re.compile(rf"\bin relation to\s+({_T}{{4,100}}?)\s+We\b"),
    re.compile(rf"\bwith relation to\s+({_T}{{4,100}}?)\s+We\b"),
    # "time spent applying to the X position - 25010262"
    re.compile(rf"\bspent applying to (?:the|our)?\s*({_TC}{{4,100}}?)\s+(?:{_STOP})\b", re.I),
]

SUBJECT_PATTERNS = [
    # "Thank You for Applying to Financial Analyst - Payer Contracts at Elmview Health"
    re.compile(rf"\bapplying to\s+({_TC}{{4,100}}?)\s+at\s+\S", re.I),
    # "Update on your Associate Analyst, Ratings application at Lorbrook"
    re.compile(rf"\bon your\s+({_TC}{{4,100}}?)\s+application\b", re.I),
    # "Your application to Analyst at Calfield Risk Solutions, LLC"
    re.compile(rf"\bapplication to\s+({_TC}{{4,100}}?)\s+at\s+\S", re.I),
    # "Application Received for QRTSC- Liquidity Operations Analyst/Trader (00063518)"
    re.compile(rf"\b(?:application|résumé|resume|cv)\s*(?:/\w+)?\s*(?:received|submission)\s+for\s+({_TC}{{4,100}})", re.I),
    # "Update: Job Application - Fixed Income Trading Assistant/... (25010262)"
    re.compile(rf"\bjob application\s*(?:update)?\s*[-–:]\s*({_TC}{{4,100}})", re.I),
    # "Thank You for Applying to KNV - 58214 - Associate Trader (Institutional Execution Services)"
    re.compile(rf"\bapplying to\s+.{{2,40}}?\s+[-–]\s+({_TC}{{4,100}})", re.I),
    # "Associate Liquidity Analyst at Solimark", "Analyst, Fund Due Diligence-SEG... at Merholm Group Inc"
    re.compile(rf"^({_TC}{{4,100}}?)\s+at\s+\S", re.I),
    # "Thank you for your interest in ZDV Bank, Ltd. : 40217752-WD Credit Portfolio Management Analyst - Trade Finance"
    re.compile(rf":\s*({_TC}{{6,100}})\s*$", re.I),
    # "Garhaven -5172-Trading Assistant has been cancelled"
    re.compile(rf"[-–]\s*({_TC}{{4,100}}?)\s+has been\b", re.I),
]


def _tidy(role: str, company: str = "") -> str:
    role = re.sub(r"\s+", " ", role or "").strip()
    role = role.strip(" -–—,:;!.\"'*|")
    role = TAIL_CLAUSE.sub("", role)
    role = REQ_LEAD.sub("", role)
    role = REQ_TRAIL.sub("", role)
    role = REQ_INFIX.sub(" ", role)
    # "Associate - Fairness Opinions at Halstead Research Group, LLC" -> drop the company
    if company:
        role = re.sub(rf"\s+(?:at|with|,)\s+{re.escape(company)}\b.*$", "", role, flags=re.I)
    # "Risk Analyst role at Dunford" -> "Risk Analyst"
    role = re.sub(r"\s+(?:position|role|opening|opportunity)\s+(?:at|with)\s+.*$",
                  "", role, flags=re.I)
    role = re.sub(r"\s+(?:position|role|opening|opportunity)$", "", role, flags=re.I)
    for _ in range(2):
        role = LEAD_PHRASE.sub("", role).strip(" -–—,:")
    role = LEAD_ARTICLE.sub("", role)
    # Again, because stripping a lead phrase can uncover a requisition the
    # first pass never saw the front of: "the position of R318207 Graduate
    # Associate" was filed with the id still on it.
    role = REQ_LEAD.sub("", role)
    # "... - Intellectual Property (Open)" — Workday appends the requisition's
    # state to the title it mails out.
    role = STATUS_TRAIL.sub("", role)
    role = PLACE_TRAIL.sub("", role)
    # "Wolverine's Entry-Level Trader" -> "Entry-Level Trader"
    role = re.sub(r"^[A-Z][\w&.-]*['’]s\s+", "", role)
    role = re.sub(r"\s{2,}", " ", role)
    return role.strip(" -–—,:;!.\"'*|")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _ok(role: str, company: str = "") -> bool:
    if not (4 <= len(role) <= 80):
        return False
    if BAD_START.match(role) or not TITLEISH.search(role):
        return False
    if re.fullmatch(r"[\W\d]+", role):
        return False
    # "Thank you for your interest in <Company>." captures the company, and a
    # name like "Garcroft Capital Management" is full of title-ish words.
    c = _norm(company)
    r = _norm(role)
    if c and (r == c or r.startswith(c) or c.startswith(r)):
        return False
    return True


def _extends(short: str, long: str) -> bool:
    """Is `long` the same title as `short`, written out in full?

    Senders truncate the subject line and leave the whole title in the body:
    ZNC mails "...Application for Analyst, Global Markets, U" and writes
    "Analyst, Global Markets, U.S. Institutional Rates and Currency Sales -
    R260051837" below it. The subject is the better source in general, so the
    body only overrules it when it continues the same string.
    """
    a, b = _norm(short).strip(), _norm(long).strip()
    return bool(a) and b.startswith(a) and len(b) > len(a) + 3


def extract(subject: str, body: str, company: str = "") -> tuple[str, str]:
    """Returns (title, which-pattern-matched) or ('', '')."""
    text = clean_html(body)[:4000]
    from_subject = None
    for i, rx in enumerate(SUBJECT_PATTERNS):
        m = rx.search(subject or "")
        if m:
            role = _tidy(m.group(1), company)
            if _ok(role, company):
                from_subject = (role, f"subj[{i}]")
                break
    for i, rx in enumerate(PATTERNS):
        m = rx.search(text)
        if m:
            role = _tidy(m.group(1), company)
            if _ok(role, company):
                if from_subject and not _extends(from_subject[0], role):
                    return from_subject
                return role, f"body[{i}]"
    return from_subject or ("", "")
