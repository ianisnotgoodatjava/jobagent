"""What the rejection and reply scanners may and may not read as an outcome.

Every case here is a shape that really moved a row the wrong way, reworded
with invented firms and people. Two failures, in opposite directions: real
rejections worded in ways the rules did not know stayed 'applied', and
networking coffee chats, marketing mail and the tracker's own notifications
made rows 'interviewing' that never had an interview.
"""

import datetime
import re

import pytest

from jobagent.core import config
from jobagent.core import status as status_mod
from jobagent.sources import interview_signals as isg
from jobagent.sources import rejection_scanner as rs
from jobagent.sources import reply_scanner as rpl


ME = "Pat Doe <me@example.com>"


@pytest.fixture(autouse=True)
def _me(monkeypatch):
    monkeypatch.setattr(config, "ME_RE", re.compile(r"me@example\.com", re.I))
    monkeypatch.setattr(rs, "ME_RE", re.compile(r"me@example\.com", re.I))
    # The learned model is a fallback for unknown wording; these tests are
    # about the rules, and must not depend on a trained file being present.
    monkeypatch.setattr(rs, "_model", lambda: None)


def msg(body, subject="Update", sender="Ana Reyes <ana.reyes@northwind.com>",
        date="Tue, 1 Sep 2026 10:00:00 -0400"):
    return {"id": "m1", "subject": subject, "from": sender, "body": body,
            "snippet": body[:200], "date": date}


class TestInviteEvidence:
    def test_past_the_interview_phase_is_a_no(self):
        m = msg("I would be happy to speak with you in an informational "
                "context, but we are currently past the initial interview "
                "phase of our hiring process.",
                subject="RE: Recent Graduate Inquiring about IP Valuation")
        assert isg.invite_evidence(m) is None

    def test_bulk_mail_is_never_an_invite(self):
        m = msg("Hey Pat, we'd love to learn more about you. Book your job "
                "preview today! Unsubscribe from these emails.",
                sender="Riley at Acme Staffing <admin@acmestaffing.com>")
        assert isg.invite_evidence(m) is None

    def test_coffee_chat_scheduling_is_not_an_invite(self):
        m = msg("Thanks for reaching out! I'm available this week to chat. "
                "Please let me know your availability for a brief call.",
                subject="Re: Recent Graduate Inquiring about Energy at Northwind")
        assert isg.invite_evidence(m) is None

    def test_explicit_interview_still_counts_in_an_outreach_thread(self):
        m = msg("Our recruiter would like to schedule an interview with you "
                "for the analyst role next week.",
                subject="Re: Recent Graduate Inquiring about Energy at Northwind")
        assert isg.invite_evidence(m)

    def test_screening_condition_after_the_phrase_is_hypothetical(self):
        m = msg("We received your application. We will contact you to "
                "schedule an interview if your background is a match.",
                sender="Northwind Recruiting <careers@recruiting.northwind.com>")
        assert isg.invite_evidence(m) is None

    def test_still_interested_condition_is_a_real_invite(self):
        m = msg("Your first interview went well. I'd like to schedule a call "
                "with the desk head if you're still interested.",
                subject="Next steps - Analyst")
        assert isg.invite_evidence(m)


class TestNetworkingThreads:
    @pytest.mark.parametrize("subject", [
        "Recent Graduate Interested in Energy Markets at Northwind",
        "Pat's Inquiries to Environmental Markets Trading at Northwind",
        "Pat's Inquiry about CMBS at Northwind Ratings",
        "Pat and Ana catch-up",
        "Re: Recent Graduate Inquiring about Treasury at Northwind",
    ])
    def test_outreach_and_chat_subjects(self, subject):
        assert isg.is_networking_thread({"subject": subject})

    @pytest.mark.parametrize("subject", [
        "Northwind Analyst Position",
        "Video Interview - Pat Doe - Underwriting Analyst",
        "Interview with Northwind Ratings",
    ])
    def test_application_subjects(self, subject):
        assert not isg.is_networking_thread({"subject": subject})


class TestTrackerMail:
    def test_notification_is_not_your_thank_you_note(self):
        m = msg("1 new thing worth a reply. * INTERVIEW INVITE — Northwind / "
                "Analyst your note \"thank you for your time earlier\"",
                subject="[job tracker] 1 reach-out(s) waiting — Aug 30",
                sender=ME)
        assert isg.self_interview_evidence(m) is None
        assert isg.self_networking_evidence(m) is None

    def test_a_real_note_still_counts(self):
        m = msg("Dear Ana, thank you for your time earlier today.",
                subject="Thank You - Pat Doe", sender=ME)
        assert isg.self_interview_evidence(m)


class TestRejectionWording:
    @pytest.mark.parametrize("body", [
        "After careful consideration, we will not be progressing your "
        "application further on this occasion.",
        "Unfortunately your application was unsuccessful.",
        "We're writing to inform you that your application was not retained.",
        "Unfortunately, your experience does not meet the minimum "
        "qualifications noted in the job description.",
        "We've decided that we won't be moving forward with you for this role.",
        "We have decided to advance with other candidates at this time.",
        "Unfortunately, we are unable to give you further consideration.",
        "We decided to move forward with candidates who are a closer match.",
        "We have decided to move forward in a different direction.",
        "Unfortunately, we are no longer taking applications.",
        "We have cancelled the position and will no longer be seeking candidates.",
    ])
    def test_real_rejections(self, body):
        assert rs._is_real_rejection(msg(body))

    def test_confirmation_boilerplate_is_not_a_rejection(self):
        body = ("We received your application for Business Analyst. Our team "
                "will be in touch if your qualifications match. If you are not "
                "selected for this position, keep an eye on our jobs page.")
        assert rs._is_real_rejection(msg(body)) is None


class TestRejectionStatus:
    def test_networking_thread_never_makes_interview_rejected(self, monkeypatch):
        def no_fetch(*a, **k):
            raise AssertionError("an outreach thread needs no thread fetch")
        monkeypatch.setattr(rs.gmail_client, "get_thread", no_fetch)
        m = msg("Thank you for taking the time to speak with me. "
                "Unfortunately, the position has been filled.",
                subject="RE: Recent Graduate Inquiring about Valuation at Northwind")
        m["threadId"] = "t1"
        assert rs.rejection_status(m) == (status_mod.REJECTED, "")


class TestDates:
    row = {"Company": "Northwind", "Position": "Analyst",
           "Applied Date": "11/14/2026"}

    def test_rejection_cannot_close_a_later_application(self):
        assert rs._applied_after(self.row, datetime.date(2026, 8, 18))

    def test_row_logged_from_the_email_itself(self):
        assert not rs._applied_after(self.row, datetime.date(2026, 11, 14))
        assert not rs._applied_after(self.row, datetime.date(2026, 11, 13))

    def test_reply_cannot_prove_a_later_application(self):
        rows = [
            {"Company": "Northwind", "Position": "Rates Analyst",
             "Applied Date": "4/7/2026", "row_number": 2},
            {"Company": "Northwind", "Position": "Capital Markets Analyst",
             "Applied Date": "10/27/2026", "row_number": 3},
        ]
        note = msg("Thank you for your time yesterday.",
                   subject="Re: Northwind Rates Analyst Position",
                   date="Thu, 21 May 2026 09:00:00 -0400")
        assert rpl._match_row(rows, note)["row_number"] == 2
