"""The model check that stands between a phrase match and a sheet write.

No model is called here: each test hands the reader a fake `respond` that
returns what a model might, and checks what is done with it. The cases are
the failures the reader exists for, with invented firms.
"""

import json
import re

import pytest

from jobagent.core import config
from jobagent.core import status as status_mod
from jobagent.sources import rejection_scanner as rs
from jobagent.sources import status_reader as sr


ROW = {"row_number": 7, "Company": "Northwind", "Position": "Credit Analyst",
       "Applied Date": "9/2/2026", "Status": "Applied"}
SIBLING = {"row_number": 8, "Company": "Northwind", "Position": "Portfolio Analyst",
           "Applied Date": "9/2/2026", "Status": "Applied"}

REJECTION = {
    "id": "r1", "threadId": "", "from": "Northwind Careers <jobs@northwind.com>",
    "date": "Thu, 29 Oct 2026 15:16:00 -0400",
    "subject": "Employment Update - Northwind",
    "body": "Dear Pat, thank you for applying for the Credit Analyst position. "
            "Please note, we have decided to move forward in a different "
            "direction. We wish you the best.",
}
REJECTION["snippet"] = REJECTION["body"][:200]


def answer(**fields):
    def respond(system, prompt, **kw):
        respond.prompts.append(prompt)
        return "Here you go:\n" + json.dumps(fields)
    respond.prompts = []
    return respond


class TestParse:
    def test_quote_must_be_in_the_email(self):
        raw = json.dumps({"kind": "rejected", "row": 7,
                          "quote": "We regret that the role was filled.",
                          "reason": "declined"})
        v = sr.parse(raw, REJECTION, [ROW])
        assert v.kind == sr.UNCLEAR and "quote" in v.reason

    def test_quote_matches_despite_punctuation_and_case(self):
        raw = json.dumps({"kind": "rejected", "row": 7,
                          "quote": "We have decided to move forward in a "
                                   "different direction",
                          "reason": "declined"})
        assert sr.parse(raw, REJECTION, [ROW]).kind == sr.REJECTED

    def test_row_that_was_not_offered(self):
        raw = json.dumps({"kind": "rejected", "row": 99,
                          "quote": "different direction", "reason": ""})
        assert sr.parse(raw, REJECTION, [ROW]).kind == sr.UNCLEAR

    def test_lone_row_is_implied(self):
        raw = json.dumps({"kind": "rejected", "row": None,
                          "quote": "different direction", "reason": ""})
        assert sr.parse(raw, REJECTION, [ROW]).row == 7

    def test_several_rows_need_a_choice(self):
        raw = json.dumps({"kind": "rejected", "row": None,
                          "quote": "different direction", "reason": ""})
        assert sr.parse(raw, REJECTION, [ROW, SIBLING]).kind == sr.UNCLEAR

    def test_garbage(self):
        assert sr.parse("I think it is a rejection", REJECTION, [ROW]).kind == sr.UNCLEAR
        assert sr.parse('{"kind": "maybe"}', REJECTION, [ROW]).kind == sr.UNCLEAR

    def test_non_change_kinds_need_no_quote(self):
        raw = json.dumps({"kind": "confirmation", "row": None, "quote": "",
                          "reason": "hypothetical wording"})
        assert sr.parse(raw, REJECTION, [ROW]).kind == sr.CONFIRMATION


class TestJudge:
    def test_asks_once_per_email_and_row_set(self):
        respond = answer(kind="rejected", row=7, quote="different direction",
                         reason="declined")
        first = sr.judge(REJECTION, [ROW], respond=respond)
        again = sr.judge(REJECTION, [ROW], respond=respond)
        assert first.kind == again.kind == sr.REJECTED
        assert len(respond.prompts) == 1

    def test_a_new_row_at_the_firm_asks_again(self):
        respond = answer(kind="rejected", row=7, quote="different direction",
                         reason="declined")
        msg = dict(REJECTION, id="r2")
        sr.judge(msg, [ROW], respond=respond)
        sr.judge(msg, [ROW, SIBLING], respond=respond)
        assert len(respond.prompts) == 2

    def test_failure_is_not_remembered(self):
        def broken(*a, **k):
            raise RuntimeError("quota")
        msg = dict(REJECTION, id="r3")
        assert sr.judge(msg, [ROW], respond=broken) is None
        respond = answer(kind="rejected", row=7, quote="different direction",
                         reason="")
        assert sr.judge(msg, [ROW], respond=respond).kind == sr.REJECTED

    def test_thread_is_fetched_only_on_a_miss(self):
        respond = answer(kind="rejected", row=7, quote="different direction",
                         reason="")
        msg = dict(REJECTION, id="r4")
        calls = []

        def thread():
            calls.append(1)
            return []
        sr.judge(msg, [ROW], thread=thread, respond=respond)
        sr.judge(msg, [ROW], thread=thread, respond=respond)
        assert calls == [1]

    def test_prompt_shows_every_candidate_row(self):
        respond = answer(kind="unclear", row=None, quote="", reason="")
        sr.judge(dict(REJECTION, id="r5"), [ROW, SIBLING], respond=respond)
        assert "row 7: Northwind -- Credit Analyst" in respond.prompts[0]
        assert "row 8: Northwind -- Portfolio Analyst" in respond.prompts[0]

    def test_unsettled_verdicts_become_questions(self):
        respond = answer(kind="unclear", row=None, quote="", reason="two roles")
        sr.judge(dict(REJECTION, id="r6"), [ROW, SIBLING], respond=respond)
        assert any(q["reason"] == "two roles" for q in sr.questions())
        respond = answer(kind="confirmation", row=None, quote="", reason="receipt")
        sr.judge(dict(REJECTION, id="r7"), [ROW], respond=respond)
        assert not any(q["reason"] == "receipt" for q in sr.questions())


class TestRejectionScanGate:
    """The scanner writes only what the reader confirmed, to the row it chose."""

    @pytest.fixture
    def world(self, monkeypatch):
        monkeypatch.setattr(config, "ME_RE", re.compile(r"me@example\.com"))
        monkeypatch.setattr(rs, "ME_RE", re.compile(r"me@example\.com"))
        monkeypatch.setattr(rs, "_model", lambda: None)
        monkeypatch.setattr(rs.gmail_client, "get_thread", lambda *a, **k: [])
        writes = {}
        rows = [dict(ROW), dict(SIBLING)]
        monkeypatch.setattr(rs.sheets, "list_rows", lambda *a, **k: rows)
        monkeypatch.setattr(rs.sheets, "update_row",
                            lambda n, u: writes.setdefault(n, u))
        monkeypatch.setattr(rs, "_load_claims", lambda: {})
        monkeypatch.setattr(rs, "_save_claims", lambda c: None)
        monkeypatch.setattr(rs.corrections, "is_locked", lambda *a: False)
        return writes

    def _scan(self, monkeypatch, msg, verdict_fields):
        monkeypatch.setattr(rs.gmail_client, "search_messages",
                            lambda *a, **k: [msg])
        real = sr.judge
        monkeypatch.setattr(rs.status_reader, "judge",
                            lambda *a, **k: real(*a, respond=answer(**verdict_fields), **k))
        rs.scan(days_back=90)

    def test_reader_picks_the_row_the_rules_could_not(self, world, monkeypatch):
        self._scan(monkeypatch, dict(REJECTION, id="s1"),
                   dict(kind="rejected", row=7, quote="different direction",
                        reason="names Credit Analyst"))
        assert list(world) == [7]
        assert world[7]["Status"] == status_mod.display(status_mod.REJECTED)
        assert "different direction" in world[7]["Result"]

    def test_reader_says_confirmation_nothing_written(self, world, monkeypatch):
        self._scan(monkeypatch, dict(REJECTION, id="s2"),
                   dict(kind="confirmation", row=None, quote="",
                        reason="hypothetical"))
        assert world == {}

    def test_no_model_nothing_written(self, world, monkeypatch):
        monkeypatch.setattr(rs.gmail_client, "search_messages",
                            lambda *a, **k: [dict(REJECTION, id="s3")])
        monkeypatch.setattr(rs.status_reader, "judge", lambda *a, **k: None)
        rs.scan(days_back=90)
        assert world == {}

    def test_switched_off_the_rules_decide_alone(self, world, monkeypatch):
        monkeypatch.setenv("STATUS_READER", "off")
        msg = dict(REJECTION, id="s4", subject="Employment Update - Credit Analyst")
        monkeypatch.setattr(rs.gmail_client, "search_messages", lambda *a, **k: [msg])
        rows = [dict(ROW)]
        monkeypatch.setattr(rs.sheets, "list_rows", lambda *a, **k: rows)
        rs.scan(days_back=90)
        assert list(world) == [7]
