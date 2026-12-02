"""The job-alert feed: reading alert mail into postings, and what gets pushed.

The firms and links are invented. The layouts are the real ones: LinkedIn's
title / firm / place / alumni / View job blocks, with links rewritten by a
mail provider's link scanner and carrying a one-time sign-in token, and
Handshake's firm / title / pay line.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobagent.flows import job_feed
from jobagent.sources import job_alerts
from jobagent.store import push

_WRAPPED = ("https://urldefense.proofpoint.com/v2/url?u=https-3A__www.linkedin"
            ".com_comm_jobs_view_{id}-3FtrackingId-3D-26otpToken-3DSECRET"
            "&d=DwIFaQ&e= ")

LINKEDIN = f"""Expand your search
Recommendations based on your activity.
Remote jobs
{_WRAPPED.format(id='4400000001')}
Rates Trading Analyst
Northwind Capital
New York

12 school alumni
View job: {_WRAPPED.format(id='4400000002')}
---------------------------------------------------------
Senior Credit Analyst
Harbor Point Bank
Chicago
View job: {_WRAPPED.format(id='4400000003')}
---------------------------------------------------------
View all jobs: {_WRAPPED.format(id='4400000004')}
Structured Finance Analyst
New
Bluefin Partners
Remote
View job: https://www.linkedin.com/comm/jobs/view/4400000005/?trk=x
---------------------------------------------------------
"""

HANDSHAKE = """Your weekly jobs round-up
New jobs just for you, sent every week.
Lakeside Advisors
Entry Level Analyst
$95K/yr • Full-Time • New York, NY (Onsite)
Copper Ridge
Summer Intern 2027
$30/hr • Internship • Denver, CO (Onsite)
View more jobs
"""


class TestLinkedIn:
    def test_reads_each_block_as_one_posting(self):
        jobs = job_alerts.parse_linkedin(LINKEDIN)
        assert [(j["title"], j["company"], j["location"]) for j in jobs] == [
            ("Rates Trading Analyst", "Northwind Capital", "New York"),
            ("Senior Credit Analyst", "Harbor Point Bank", "Chicago"),
            ("Structured Finance Analyst", "Bluefin Partners", "Remote"),
        ]

    def test_links_are_rebuilt_without_any_token(self):
        for job in job_alerts.parse_linkedin(LINKEDIN):
            assert job["url"].startswith("https://www.linkedin.com/jobs/view/")
            assert "otp" not in job["url"].lower()
            assert "urldefense" not in job["url"]
        assert job_alerts.parse_linkedin(LINKEDIN)[0]["job_id"] == "4400000002"

    def test_new_york_is_a_place_not_a_new_badge(self):
        body = ("Analyst\nAcme Rates\nNew York\n"
                "View job: https://www.linkedin.com/jobs/view/4400000009\n")
        assert job_alerts.parse_linkedin(body)[0]["location"] == "New York"


class TestHandshake:
    def test_reads_firm_title_and_place(self):
        jobs = job_alerts.parse_handshake(HANDSHAKE)
        assert jobs[0]["company"] == "Lakeside Advisors"
        assert jobs[0]["title"] == "Entry Level Analyst"
        assert jobs[0]["location"] == "New York, NY (Onsite)"
        assert jobs[0]["pay"] == "$95K/yr"
        assert len(jobs) == 2

    def test_link_falls_back_to_the_email(self):
        message = {"id": "abc123", "from": "Handshake <x@g.joinhandshake.com>",
                   "body": HANDSHAKE}
        job = job_alerts.parse(message)[0]
        assert job["url"].endswith("#all/abc123")


class TestPushPayload:
    def test_refuses_a_link_that_carries_a_token(self, monkeypatch):
        monkeypatch.setenv("NTFY_TOPIC", "jobs-test")
        with pytest.raises(ValueError):
            push.payload("t", "m", click="https://x.test/?otpToken=abc")

    def test_canonical_link_becomes_the_tap_target(self, monkeypatch):
        monkeypatch.setenv("NTFY_TOPIC", "jobs-test")
        body = push.payload("t", "m",
                            click="https://www.linkedin.com/jobs/view/1234567")
        assert body["topic"] == "jobs-test"
        assert body["click"] == body["actions"][0]["url"]

    def test_unset_topic_sends_nothing(self, monkeypatch):
        monkeypatch.delenv("NTFY_TOPIC", raising=False)
        assert push.send("t", "m") is False

    def test_generated_topics_are_long_and_distinct(self):
        a, b = push.new_topic(), push.new_topic()
        assert a != b and len(a) >= 20


class TestSelect:
    def _jobs(self):
        return job_alerts.parse_linkedin(LINKEDIN) + [
            {"title": "Rates Trading Analyst", "company": "Northwind Capital",
             "location": "New York", "url": "https://www.linkedin.com/jobs/view/1"},
            {"title": "Marketing Coordinator", "company": "Elm Street Media",
             "location": "Remote", "url": "https://www.linkedin.com/jobs/view/2"},
        ]

    def test_senior_and_duplicate_and_weak_fits_are_not_pushed(self):
        keep, judged = job_feed.select(self._jobs(), set(), set(), min_fit=2.0)
        titles = [j["title"] for j in keep]
        assert "Senior Credit Analyst" not in titles
        assert "Marketing Coordinator" not in titles
        assert titles.count("Rates Trading Analyst") == 1
        # Weighed once, pushed or not, so tomorrow's alert does not re-push.
        assert len(judged) == 4

    def test_best_fit_first(self):
        keep, _ = job_feed.select(self._jobs(), set(), set(), min_fit=2.0)
        assert keep[0]["title"] == "Rates Trading Analyst"

    def test_already_on_the_sheet_or_pushed_is_skipped(self):
        jobs = self._jobs()
        tracked = {job_feed._key(jobs[0])}
        pushed = {job_feed._key(jobs[2])}
        keep, judged = job_feed.select(jobs, tracked, pushed, min_fit=0)
        names = {j["company"] for j in judged}
        assert "Northwind Capital" not in names
        assert "Bluefin Partners" not in names

    @pytest.mark.parametrize("title", ["Summer Analyst Intern",
                                       "Vice President, Rates",
                                       "Director of Credit Research"])
    def test_not_for_this_search(self, title):
        assert not job_feed.wanted(title)
