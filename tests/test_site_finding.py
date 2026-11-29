"""Finding a firm's own site from what the sheet already says.

Some firms' sites were never read, and others were cached as "no website
found" while the firm's own domain sat in the Contact column or a job link the
whole time. These pin down the three fixes: take those domains as hints, try
every hint before giving up, and read again when a domain turns up that was
never tried.

Invented firms and a fake web throughout; nothing here touches the network.
"""

import datetime

from jobagent.people import people_search as ps
from jobagent.people import site_discovery as sd
from jobagent.people import site_people as sp


def fake_fetch(pages):
    def fetch(url, timeout=15):
        if url not in pages:
            raise OSError(f"no such page: {url}")
        return url, pages[url]
    return fetch


def _row(company, contact="", link="", applied="2026-11-20", status="Applied"):
    return {"Company": company, "Contact": contact, "Job Link": link,
            "Applied Draes": applied, "Status": status, "Position": "Analyst"}


class TestDomainHints:
    def test_contact_domain_first_then_the_firms_own_job_site(self):
        rows = [_row("Normere Capital", link="https://careers.normere-cap.com/j/1"),
                _row("Normere Capital", contact="Jo Marlow <jo.marlow@normere.com>")]
        assert sd.domain_hints("Normere Capital", rows) == [
            "normere.com", "normere-cap.com"]

    def test_hiring_platforms_and_personal_mail_are_not_the_firm(self):
        rows = [_row("Normere Capital", contact="x <someone@gmail.com>",
                     link="https://normere.wd5.myworkdayjobs.com/en-US/x"),
                _row("Normere Capital", link="https://www.linkedin.com/jobs/view/1"),
                _row("Normere Capital", link="https://normere.eightfold.ai/careers")]
        assert sd.domain_hints("Normere Capital", rows) == []

    def test_only_this_firms_rows(self):
        rows = [_row("Wexmoor Securities", contact="a <a@wexmoor.com>")]
        assert sd.domain_hints("Normere Capital", rows) == []

    def test_registrable_domain(self):
        assert sd.registrable("careers.normere.com") == "normere.com"
        assert sd.registrable("www.normere.co.uk") == "normere.co.uk"
        assert sd.registrable("localhost") == ""


HOME = "<html><title>Normere Capital | Home</title><body>hello</body></html>"


class TestEveryHintBeforeGivingUp:
    def test_the_mail_domain_shows_nothing_but_the_website_does(self):
        pages = {"https://normere-mail.com": "<html></html>",
                 "https://normere.com": HOME}
        home, _, why = sp.find_website(
            "Normere Capital", ("normere-mail.com", "normere.com"),
            fetch=fake_fetch(pages))
        assert home == "https://normere.com" and why.startswith("given")

    def test_known_domains_that_cannot_be_read_stop_without_guessing(self):
        asked = []
        pages = {"https://normere-mail.com": "<html></html>",
                 "https://normere.com": "<html>blocked</html>",
                 "https://www.normerecapital.com": HOME}

        def fetch(url, timeout=15):
            asked.append(url)
            return fake_fetch(pages)(url)
        home, _, why = sp.find_website(
            "Normere Capital", ("normere-mail.com", "normere.com"), fetch=fetch)
        assert home == "" and "nothing readable" in why
        assert "https://www.normerecapital.com" not in asked

    def test_hints_that_do_not_answer_fall_through_to_guessing(self):
        pages = {"https://www.normerecapital.com": HOME}
        home, _, why = sp.find_website("Normere Capital", ("gone.example",),
                                       fetch=fake_fetch(pages))
        assert home == "https://www.normerecapital.com"


TODAY = datetime.date(2026, 11, 29)


def _entry(days_ago, website="", tried=()):
    return {"fetched": (TODAY - datetime.timedelta(days=days_ago)).isoformat(),
            "result": {"website": website, "hints_tried": list(tried)}}


class TestWhenToReadAgain:
    def test_never_read(self):
        assert sp.needs_reading(None, today=TODAY)

    def test_fresh_and_found_is_left_alone(self):
        assert not sp.needs_reading(_entry(2, "https://normere.com"),
                                    ("normere.com",), today=TODAY)

    def test_stale_is_read_again(self):
        assert sp.needs_reading(_entry(sp.CACHE_DAYS + 1, "https://normere.com"),
                                today=TODAY)

    def test_a_failure_is_retried_when_a_new_domain_is_known(self):
        assert sp.needs_reading(_entry(2), ("normere.com",), today=TODAY)

    def test_but_not_with_the_domains_it_already_tried(self):
        assert not sp.needs_reading(_entry(2, tried=("normere.com",)),
                                    ("normere.com",), today=TODAY)

    def test_a_failure_with_nothing_new_waits(self):
        assert not sp.needs_reading(_entry(2), (), today=TODAY)


class TestWhichFirmsTheSweepReads:
    def test_open_firms_newest_first_one_each_with_their_hints(self):
        rows = [_row("Normere Capital", applied="2026-11-01"),
                _row("Normere Capital", contact="a <a@normere.com>",
                     applied="2026-11-20"),
                _row("Wexmoor Securities", applied="2026-11-25"),
                _row("Selhaven", status="Rejected"),
                _row("Old Firm", applied="2026-01-01")]
        got = ps.coverage_targets(rows, {}, days_back=90, today=TODAY)
        assert [(r["Company"], d, h) for r, d, h in got] == [
            ("Wexmoor Securities", "", ()),
            ("Normere Capital", "", ("normere.com",))]

    def test_fresh_reads_are_skipped_and_failures_with_new_hints_are_not(self):
        rows = [_row("Normere Capital", contact="a <a@normere.com>"),
                _row("Wexmoor Securities")]
        cache = {sp._cache_key("Normere Capital"): _entry(1),
                 sp._cache_key("Wexmoor Securities"): _entry(1, "https://wexmoor.com")}
        got = ps.coverage_targets(rows, cache, today=TODAY)
        assert [r["Company"] for r, _, _ in got] == ["Normere Capital"]

    def test_the_mail_domain_leads_and_is_not_repeated_as_a_hint(self):
        rows = [_row("Normere Capital", contact="a <a@normere.com>",
                     link="https://jobs.normere-cap.com/1")]
        got = ps.coverage_targets(rows, {}, today=TODAY,
                                  domain_lookup=lambda c: "normere.com")
        assert got[0][1:] == ("normere.com", ("normere-cap.com",))
