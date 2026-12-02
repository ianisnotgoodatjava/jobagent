"""Which inbox mail gets a reply drafted, and reading the model's answer.

Everything here is pure: invented threads in, a decision out. No Gmail and
no model. The people and firms are invented.
"""

import re

import pytest

from jobagent.outreach import inbox_replies as ir

ME = "Sam Self <sam.self@self.test>"


@pytest.fixture(autouse=True)
def _me(monkeypatch):
    monkeypatch.setattr(ir, "ME_RE", re.compile(r"sam\.self@self\.test|Sam\.?Self", re.I))


def msg(i, frm, body, date="Mon, 23 Nov 2026 10:00:00 -0500", subject="Analyst role",
        labels=("INBOX",), to=ME, headers=None):
    return {"id": f"m{i}", "threadId": "t1", "from": frm, "to": to,
            "subject": subject, "date": date, "body": body,
            "labels": list(labels), "headers": headers or {},
            "message_id": f"<m{i}@mail.test>"}


RECRUITER = "Dana Reyes <dana.reyes@northfield.test>"
ASKS = "Hi Sam, thanks for applying. Could you send a few times that work for a call next week?"


class TestWhichMail:
    def test_a_person_asking_something_is_picked(self):
        cand = ir.judge_thread([msg(1, RECRUITER, ASKS)], {})
        assert cand and cand["reason"].startswith("asks")

    def test_mail_he_did_not_start_still_counts(self):
        """open_loops needs a send of his first; a recruiter writing cold
        is exactly the mail this is for."""
        assert ir.judge_thread([msg(1, RECRUITER, ASKS)], {})

    def test_his_own_last_word_means_nothing_is_owed(self):
        thread = [msg(1, RECRUITER, ASKS),
                  msg(2, ME, "Tuesday at 2pm works.",
                      date="Tue, 24 Nov 2026 10:00:00 -0500", labels=("SENT",))]
        assert ir.judge_thread(thread, {}) is None

    def test_a_waiting_draft_means_it_is_handled(self):
        thread = [msg(1, RECRUITER, ASKS),
                  msg(2, ME, "Draft reply", date="Tue, 24 Nov 2026 10:00:00 -0500",
                      labels=("DRAFT",))]
        assert ir.judge_thread(thread, {}) is None

    def test_a_judged_message_is_never_judged_again(self):
        assert ir.judge_thread([msg(1, RECRUITER, ASKS)], {"m1": {}}) is None

    def test_nothing_before_2026(self):
        old = msg(1, RECRUITER, ASKS, date="Mon, 15 Dec 2025 10:00:00 -0500")
        assert ir.judge_thread([old], {}) is None

    def test_archived_mail_is_dealt_with(self):
        assert ir.judge_thread([msg(1, RECRUITER, ASKS, labels=())], {}) is None

    @pytest.mark.parametrize("frm,headers,subject", [
        ("Careers <no-reply@northfield.test>", {}, "Analyst role"),
        (RECRUITER, {"List-Unsubscribe": "<mailto:x@list.test>"}, "Analyst role"),
        (RECRUITER, {"Precedence": "bulk"}, "Analyst role"),
        (RECRUITER, {}, "Automatic reply: Analyst role"),
        (RECRUITER, {}, "Accepted: Call with Sam"),
    ])
    def test_machines_and_lists_are_not_people(self, frm, headers, subject):
        m = msg(1, frm, ASKS, headers=headers, subject=subject)
        assert ir.judge_thread([m], {}) is None

    @pytest.mark.parametrize("frm,subject", [
        # The shapes the first real dry run let through as "marked important".
        ("systemmessage@payroll.test", "Your Application With Northfield"),
        ("HR System <HRsystem@northfield.test>", "Northfield - an update"),
        ('"AutomationManager" <enterprise@brassring.com>', "Northfield Opportunity"),
        ("Northfield Careers <careers@careers.northfield.test>", "Hello Sam"),
        ("northfield@otp.workday.com", "Your candidate account"),
        ("MyGreenhouse <login@us.greenhouse-jobs.com>", "Your code"),
        ("Dana Reyes <dana.reyes@northfield.test>", "Verify your candidate account"),
        ("Dana Reyes <dana.reyes@northfield.test>", "Thank you for applying to Northfield"),
        ("Northfield <info@northfield.test>", "A note"),
    ])
    def test_platforms_and_role_mailboxes_are_not_people(self, frm, subject):
        m = msg(1, frm, ASKS, subject=subject, labels=("INBOX", "IMPORTANT"))
        assert ir.judge_thread([m], {}) is None

    def test_a_newsletter_from_a_personal_gmail_is_not_a_person(self):
        m = msg(1, "Riverside Club <riversideclub@gmail.test>",
                "Join us Sunday? If you no longer want to receive these, reply.",
                labels=("INBOX", "IMPORTANT"))
        assert ir.judge_thread([m], {}) is None

    def test_a_name_containing_a_role_word_is_still_a_person(self):
        """'hr' is a token rule, so Christopher is not an HR mailbox."""
        m = msg(1, "Chris Hart <christopher.hart@northfield.test>", ASKS)
        assert ir.judge_thread([m], {})

    def test_a_polite_close_is_not_a_question(self):
        m = msg(1, RECRUITER, "Thanks Sam, best of luck with the search.")
        assert ir.judge_thread([m], {}) is None

    def test_important_and_addressed_to_him_is_picked(self):
        m = msg(1, RECRUITER, "Sharing the team overview ahead of Thursday.",
                labels=("INBOX", "IMPORTANT"))
        assert ir.judge_thread([m], {})["reason"] == "marked important"

    def test_important_but_not_to_him_is_not(self):
        m = msg(1, RECRUITER, "Sharing the team overview ahead of Thursday.",
                labels=("INBOX", "IMPORTANT"), to="all-staff@northfield.test")
        assert ir.judge_thread([m], {}) is None

    def test_the_last_message_is_the_one_answered(self):
        thread = [msg(2, RECRUITER, ASKS, date="Wed, 25 Nov 2026 09:00:00 -0500"),
                  msg(1, ME, "Hi Dana, following up.", labels=("SENT",))]
        assert ir.judge_thread(thread, {})["last"]["id"] == "m2"


class TestTheReply:
    def test_reply_to_wins_over_from(self):
        m = msg(1, RECRUITER, ASKS, headers={"Reply-To": "talent@northfield.test"})
        assert ir.recipient(m) == "talent@northfield.test"
        assert ir.recipient(msg(1, RECRUITER, ASKS)) == RECRUITER

    def test_subject_gets_one_re(self):
        assert ir.reply_subject("Analyst role") == "Re: Analyst role"
        assert ir.reply_subject("RE: Analyst role") == "RE: Analyst role"

    def test_first_name(self):
        assert ir._first_name(RECRUITER) == "Dana"
        assert ir._first_name('"Reyes, Dana" <d@x.test>') == "Dana"
        assert ir._first_name("d@x.test") == ""


class TestParse:
    def test_reply(self):
        out = ir.parse("DECISION: reply\nWHY: asked for times\n---\n"
                       "Hi Dana,\n\n[[two or three times]] work for me.\n\nBest,\nSam")
        assert out["decision"] == "reply"
        assert out["body"].startswith("Hi Dana")
        assert ir.PLACEHOLDER_RE.findall(out["body"]) == ["[[two or three times]]"]

    def test_skip(self):
        out = ir.parse("DECISION: skip\nWHY: a rejection\n---\n")
        assert out == {"decision": "skip", "why": "a rejection", "body": ""}

    def test_code_fence_is_tolerated(self):
        out = ir.parse("```\nDECISION: reply\nWHY: q\n---\nHi Dana,\n\nYes.\n```")
        assert out["decision"] == "reply" and out["body"] == "Hi Dana,\n\nYes."

    def test_a_reply_with_no_body_is_a_skip(self):
        assert ir.parse("DECISION: reply\nWHY: q\n---\n")["decision"] == "skip"

    def test_garbage_is_a_skip_not_a_draft(self):
        out = ir.parse("Sure! Here is a reply: Hi Dana")
        assert out["decision"] == "skip" and out["why"]
