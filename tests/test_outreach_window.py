"""The outreach window: drafting and draft cleanup share one rule.

Drafts piled up for applications older than three months. Every drafting
path checked only the status, and the cleanup deleted only for rejections,
so nothing ever removed a draft to a firm that had simply gone quiet.
"""

import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobagent.core import status
from jobagent.outreach import draft_cleanup

TODAY = datetime.date(2026, 11, 30)


def row(company, applied, state="Applied"):
    return {"Company": company, "Applied Draes": applied, "Status": state}


class TestWorthOutreach:
    def test_recent_open_application(self):
        assert status.worth_outreach(row("Acme", "11/20/2026"), TODAY)

    def test_open_but_older_than_three_months(self):
        assert not status.worth_outreach(row("Acme", "8/12/2026"), TODAY)

    def test_edge_of_the_window_is_inside(self):
        edge = TODAY - datetime.timedelta(days=92)
        assert status.worth_outreach(row("Acme", f"{edge:%m/%d/%Y}"), TODAY)

    def test_rejected_is_never_worth_it(self):
        assert not status.worth_outreach(
            row("Acme", "11/29/2026", "Rejected"), TODAY)

    def test_unknown_date_falls_back_to_status(self):
        assert status.worth_outreach(row("Acme", ""), TODAY)

    def test_window_comes_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("OUTREACH_MAX_AGE_DAYS", "10")
        assert not status.worth_outreach(row("Acme", "11/15/2026"), TODAY)


class TestDeadCompanies:
    @pytest.fixture
    def dead(self):
        rows = [
            row("Rejecto Partners", "11/16/2026", "Rejected"),
            row("Stale Capital", "8/12/2026"),
            row("Mixed Bank", "6/10/2026"),
            row("Mixed Bank", "11/25/2026"),
            row("Offer Holdings", "7/01/2026", "Offer"),
            row("Noted Group", "7/01/2026", "call back in Jan"),
            row("Quiet Advisors", "9/01/2026", "No response"),
        ]
        return set(draft_cleanup.dead_companies(rows, TODAY))

    def test_rejections_still_count(self, dead):
        assert "Rejecto Partners" in dead

    def test_open_but_stale_counts_now(self, dead):
        assert "Stale Capital" in dead

    def test_one_recent_application_keeps_the_firm(self, dead):
        assert "Mixed Bank" not in dead

    def test_no_response_counts(self, dead):
        assert "Quiet Advisors" in dead

    def test_an_offer_or_a_note_is_left_alone(self, dead):
        assert "Offer Holdings" not in dead
        assert "Noted Group" not in dead


class TestOldDraftsAreOutOfReach:
    CUTOFF = datetime.date(2026, 1, 1)

    def test_2025_draft_is_skipped(self):
        assert draft_cleanup._written_before(
            "Tue, 9 Dec 2025 10:00:00 -0500", self.CUTOFF)

    def test_2026_draft_is_considered(self):
        assert not draft_cleanup._written_before(
            "Mon, 30 Nov 2026 18:02:00 -0500", self.CUTOFF)

    def test_unreadable_date_is_treated_as_old(self):
        assert draft_cleanup._written_before("", self.CUTOFF)


class TestMatching:
    def draft(self, addr, subject="Recent Graduate Interested in the Analyst Role"):
        return {"addr": addr, "domain": addr.split("@")[1].split(".")[0],
                "subject": subject}

    def test_domain_prefix_still_matches(self):
        assert draft_cleanup.matches(
            "Brindlewood Clean Energy", self.draft("a.b@brindlewood.com"))

    def test_a_short_closed_name_also_matches_the_longer_firm(self):
        # Which is why run() keeps a draft any live company also matches.
        d = self.draft("r.m@harwellinternational.com")
        assert draft_cleanup.matches("Harwell", d)
        assert draft_cleanup.matches("Harwell International", d)
