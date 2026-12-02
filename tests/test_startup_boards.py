"""The startup search: which startups, where each posts, and what could fit.

The firms, slugs and postings are invented. The shapes are the real ones:
Greenhouse's jobs list with HTML content escaped twice, Ashby's job board
with plain descriptions and an address, Lever's list of postings with
epoch-millisecond dates, and yc-oss's hiring list.
"""

import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobagent.core import storage
from jobagent.flows import job_feed
from jobagent.sources import startup_boards as sb

TODAY = datetime.date(2026, 12, 1)


@pytest.fixture(autouse=True)
def _places(monkeypatch):
    # Where the search is for is a setting (JOB_PLACES in .env). The invented
    # firms below are in New York, so that is the place these tests set.
    monkeypatch.setenv("JOB_PLACES", "New York, Remote")


def _gh(company, *jobs):
    return {"jobs": [{
        "title": t, "location": {"name": loc}, "company_name": company,
        "absolute_url": f"https://job-boards.greenhouse.io/x/jobs/{i}",
        "first_published": "2026-11-20T10:00:00-05:00",
        "content": "&lt;p&gt;" + body + "&lt;/p&gt;"}
        for i, (t, loc, body) in enumerate(jobs)]}


class TestWhere:
    @pytest.mark.parametrize("place,country,ok", [
        ("New York, NY", "", True),
        ("New York or London", "", True),
        ("Remote", "", True),
        ("Remote - UK", "", False),
        ("London", "", False),
        ("Bengaluru, India", "", False),
        ("", "", True),
        ("Anywhere", "United States", True),
        ("Anywhere", "Canada", False),
    ])
    def test_in_us(self, place, country, ok):
        assert sb.in_us(place, country) is ok


class TestYears:
    @pytest.mark.parametrize("text,years", [
        ("You have 2+ years of experience in credit.", 2),
        ("3-5 years of work experience; 7 years preferred experience", 3),
        ("At least three years of relevant experience.", 3),
        ("We were founded 8 years ago. Join us.", None),
        ("No experience needed.", None),
    ])
    def test_years_asked(self, text, years):
        assert sb.years_asked(text) == years


class TestBoost:
    def test_early_and_relevant_titles_rise(self):
        assert sb.boost("Business Operations Associate") == 2.0
        assert sb.boost("Strategy & Operations") == 1.0
        assert sb.boost("Office Assistant") == 0.0

    def test_engineering_and_sales_sink(self):
        assert sb.boost("Software Engineer, New Grad") < 0
        assert sb.boost("Sales Development Representative") < 0
        assert sb.boost("People Operations Generalist (HR)") < 0

    def test_feed_score_counts_the_boost(self):
        plain = job_feed.score({"title": "Operations Associate"})
        boosted = job_feed.score({"title": "Operations Associate",
                                  "boost": 2.0})
        assert boosted == plain + 2.0


class TestReading:
    def test_greenhouse(self):
        jobs = sb.from_greenhouse("Northwind", _gh(
            "Northwind", ("Credit Analyst", "New York",
                          "&lt;b&gt;4+ years&lt;/b&gt; of experience")))
        assert jobs[0]["title"] == "Credit Analyst"
        assert jobs[0]["posted"] == "2026-11-20"
        assert jobs[0]["years"] == 4

    def test_ashby_unlisted_skipped_and_remote_named(self):
        data = {"jobs": [
            {"title": "Pricing Analyst", "location": "New York",
             "isRemote": True, "isListed": True, "employmentType": "FullTime",
             "jobUrl": "https://jobs.ashbyhq.com/bluefin/1",
             "publishedAt": "2026-11-28T15:00:00.000+00:00",
             "address": {"postalAddress": {"addressCountry": "United States"}},
             "compensation": {"compensationTierSummary":
                              "$90K – $110K • Offers Equity • Depends on"},
             "descriptionPlain": "1+ years of experience"},
            {"title": "Hidden", "isListed": False, "jobUrl": "x"}]}
        jobs = sb.from_ashby("Bluefin", data)
        assert len(jobs) == 1
        assert "Remote" in jobs[0]["location"]
        assert jobs[0]["pay"] == "$90K – $110K"
        assert jobs[0]["years"] == 1

    def test_lever(self):
        data = [{"text": "Risk Analyst", "hostedUrl": "https://jobs.lever.co/c/1",
                 "createdAt": 1764000000000, "country": "US",
                 "workplaceType": "onsite",
                 "categories": {"commitment": "Full-time",
                                "allLocations": ["New York, NY"]},
                 "salaryRange": {"min": 80000, "max": 100000,
                                 "currency": "USD"},
                 "descriptionPlain": "", "lists": [
                     {"text": "You", "content": "<li>2 years of experience</li>"}]}]
        job = sb.from_lever("Copper Ridge", data)[0]
        assert job["country"] == "US"
        assert job["pay"] == "$80K – $100K"
        assert job["years"] == 2


class TestCouldFit:
    BASE = {"title": "Analyst", "url": "u", "location": "New York",
            "type": "FullTime", "posted": "2026-11-25", "years": 1}

    def test_a_fitting_posting(self):
        assert sb.could_fit(self.BASE, today=TODAY)

    @pytest.mark.parametrize("change", [
        {"type": "Intern"}, {"type": "Part-time"}, {"location": "London"},
        {"years": 4}, {"posted": "2026-09-01"}, {"url": ""},
    ])
    def test_hard_cuts(self, change):
        assert not sb.could_fit(dict(self.BASE, **change), today=TODAY)


class TestFindingBoards:
    def test_slugs_from_site_then_name(self):
        assert sb.slugs("Northwind Capital", "https://www.northwind.io") == [
            "northwind", "northwindcapital", "northwind-capital"]

    def test_a_directory_page_is_not_their_site(self):
        assert sb.slugs("Lakeside", "https://angel.co/lakeside") == ["lakeside"]

    def test_tries_each_system_and_skips_someone_elses_board(self):
        asked = []

        def fetch(url):
            asked.append(url)
            if "greenhouse" in url and "/lakeside/" in url:
                return _gh("Lakeside Dental Group", ("Hygienist", "Ohio", ""))
            if "ashbyhq" in url and url.split("/")[-1].startswith("lakeside?"):
                return {"jobs": []}
            return None

        system, slug, _ = sb.find_board("Lakeside", "lakeside.com", fetch=fetch)
        assert (system, slug) == ("ashby", "lakeside")
        assert any("greenhouse" in u for u in asked)

    @pytest.mark.parametrize("a,b,same", [
        ("Northwind", "Northwind", True),
        ("Northwind AI", "Northwind", True),
        ("Northwind", "Northwind Labs", True),
        ("Lakeside", "Lakeside Dental Group", False),
        ("Bluefin", "Bluefin Partners Capital", False),
    ])
    def test_same_firm(self, a, b, same):
        assert sb.same_firm(a, b) is same

    def test_no_board_anywhere(self):
        assert sb.find_board("Nowhere Co", "", fetch=lambda url: None) is None


YC = [
    {"name": "Northwind", "website": "https://northwind.io", "status": "Active",
     "all_locations": "New York, NY, USA", "regions": [],
     "industry": "Fintech", "industries": ["Fintech"], "tags": [],
     "batch": "W25", "one_liner": "Credit for small firms", "team_size": 20},
    {"name": "Harbor Point", "website": "https://harborpoint.ai",
     "status": "Active", "all_locations": "San Francisco, CA, USA",
     "regions": [], "industry": "Fintech", "industries": [], "tags": []},
    {"name": "Copper Ridge", "website": "https://copperridge.com",
     "status": "Active", "all_locations": "New York, NY, USA", "regions": [],
     "industry": "Consumer", "industries": ["Consumer"], "tags": ["Food"]},
]


class TestFirms:
    def test_place_and_industry(self):
        assert [f["company"] for f in sb.yc_firms(YC)] == ["Northwind"]

    def test_any_industry(self):
        names = [f["company"] for f in sb.yc_firms(YC, industries=None)]
        assert names == ["Northwind", "Copper Ridge"]


class TestPlaces:
    def test_unset_means_remote_work_only(self, monkeypatch):
        monkeypatch.delenv("JOB_PLACES")
        assert sb.yc_firms(YC) == []
        assert sb.place_pattern().search("Remote - US")
        assert not sb.place_pattern().search("New York, NY")

    def test_a_listed_place_ranks_a_posting_up(self):
        here = job_feed.score({"title": "Operations Associate",
                               "location": "New York, NY"})
        there = job_feed.score({"title": "Operations Associate",
                                "location": "Denver, CO"})
        assert here == there + 0.5

    def test_a_place_is_matched_as_whole_words(self):
        assert not sb.place_pattern("York").search("Yorktown, VA")


class TestOnePass:
    def test_refresh_reads_boards_and_caches(self):
        calls = []

        def fetch(url):
            calls.append(url)
            if url == sb.YC_HIRING:
                return YC
            if "greenhouse" in url and "/northwind/" in url:
                return _gh("Northwind",
                           ("Credit Operations Associate", "New York", ""),
                           ("Senior Engineer", "New York", ""))
            return None

        now = datetime.datetime(2026, 12, 1, 9, 0)
        jobs = sb.refresh(fetch=fetch, now=now, force=True)
        assert {j["title"] for j in jobs} == {"Credit Operations Associate",
                                             "Senior Engineer"}
        assert all(j["firm_open"] == 2 for j in jobs)
        index = storage.read(sb.INDEX)
        assert index["northwind"]["system"] == "greenhouse"

        # Within the hour: served from the cache, nothing asked.
        before = len(calls)
        again = sb.refresh(fetch=fetch,
                           now=now + datetime.timedelta(hours=1))
        assert len(again) == 2 and len(calls) == before

        # Past the cache, the index answers where the board is: one read
        # for the YC list and one for the board, no guessing.
        before = len(calls)
        sb.refresh(fetch=fetch, now=now + datetime.timedelta(hours=7))
        assert len(calls) - before == 2

    def test_an_unreachable_board_is_not_recorded_as_none(self):
        def fetch(url):
            if url == sb.YC_HIRING:
                return YC
            raise sb.Unreachable("down")

        storage.write(sb.INDEX, {})
        sb.refresh(fetch=fetch, force=True)
        assert "northwind" not in storage.read(sb.INDEX)

    def test_add_firm_with_a_named_board(self):
        entry = sb.add_firm("Bluefin Partners", board="ashby:bluefin")
        assert entry["board"] == "ashby:bluefin"
        assert sb.added_firms()[-1]["company"] == "Bluefin Partners"
        with pytest.raises(ValueError):
            sb.add_firm("Bad", board="workday:bad")
