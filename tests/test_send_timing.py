"""Send timing, holiday proximity, reply outcomes and the reply-weighted style.

Names, firms and addresses are invented; nothing here touches Gmail.
"""

import datetime
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from jobagent.core import beta_rates as br, us_holidays as hol
from jobagent.outreach import reply_labels, reply_ledger, send_timing

D = datetime.date
ET = reply_ledger.ET


class Holidays(unittest.TestCase):

    def test_rules_land_on_the_right_days(self):
        self.assertEqual(hol.thanksgiving(2025), D(2025, 11, 27))
        self.assertEqual(hol.thanksgiving(2026), D(2026, 11, 26))
        days = hol.holidays(2026)
        self.assertEqual(days[D(2026, 7, 3)], "Independence Day")      # Sat -> Fri
        self.assertEqual(days[D(2026, 4, 3)], "Good Friday (markets)")
        self.assertEqual(days[D(2026, 5, 25)], "Memorial Day")
        self.assertEqual(days[D(2026, 9, 7)], "Labor Day")

    def test_new_years_on_a_saturday_is_observed_the_year_before(self):
        self.assertIn(D(2021, 12, 31), hol.holidays(2021))

    def test_nearest_is_signed(self):
        self.assertEqual(hol.nearest(D(2026, 11, 24)), ("Thanksgiving", -2))
        self.assertEqual(hol.nearest(D(2026, 11, 27)), ("Thanksgiving", 1))

    def test_season_runs_thanksgiving_to_new_year(self):
        self.assertFalse(hol.in_season(D(2026, 11, 25)))
        self.assertTrue(hol.in_season(D(2026, 11, 26)))
        self.assertTrue(hol.in_season(D(2026, 12, 31)))
        self.assertTrue(hol.in_season(D(2027, 1, 1)))
        self.assertFalse(hol.in_season(D(2027, 1, 2)))

    def test_bridge_days(self):
        self.assertTrue(hol.bridge_day(D(2026, 11, 27)))     # Friday after
        self.assertTrue(hol.bridge_day(D(2026, 12, 24)))
        self.assertTrue(hol.bridge_day(D(2026, 1, 2)))       # Fri after Thu NYD
        self.assertFalse(hol.bridge_day(D(2026, 12, 1)))

    def test_holiday_week(self):
        self.assertTrue(hol.holiday_week(D(2026, 11, 23)))
        self.assertFalse(hol.holiday_week(D(2026, 12, 1)))


class Shrinkage(unittest.TestCase):
    BASE = br.prior(20, 200)            # 10% overall

    def test_small_group_stays_near_the_overall_rate(self):
        small = br.summary(3, 6, self.BASE)            # raw 50%
        self.assertLess(small["rate"], 0.25)
        self.assertGreater(small["rate"], 0.10)
        self.assertLess(small["low"], small["rate"] < small["high"] or 1)

    def test_large_group_moves_toward_its_own_rate(self):
        big = br.summary(150, 300, self.BASE)          # raw 50%
        self.assertGreater(big["rate"], 0.45)

    def test_compare_is_a_probability_and_symmetric(self):
        a = br.compare(10, 40, 2, 40, self.BASE)
        b = br.compare(2, 40, 10, 40, self.BASE)
        self.assertGreater(a["p_better"], 0.95)
        self.assertAlmostEqual(a["p_better"], 1 - b["p_better"], places=2)
        self.assertEqual(br.verdict(a["p_better"]), "higher")
        self.assertEqual(br.verdict(0.6), "unclear")

    def test_within_strata_a_confounded_split_washes_out(self):
        # A looks better overall only because it was sent in the good quarter.
        strata = [(9, 30, 3, 10), (1, 10, 3, 30)]       # same rate inside each
        pooled = br.pooled_compare(strata, self.BASE)
        self.assertEqual(br.verdict(pooled["p_better"]), "unclear")


class Outcomes(unittest.TestCase):
    OWN = {"me@example.edu"}
    TO = {"jo.park@acme.com"}

    def thread(self, *later):
        return [{"id": "s", "internalDate": "100", "from": "me@example.edu",
                 "subject": "Recent Graduate Inquiring about ABS at Acme"}, *later]

    def test_exchange_out_of_office_with_a_re_subject_is_not_a_reply(self):
        out = reply_labels.read_thread(self.thread(
            {"id": "o", "internalDate": "200", "from": "Jo Park <jo.park@acme.com>",
             "subject": "Re: Recent Graduate Inquiring about ABS at Acme",
             "snippet": "I am currently out of the office with limited access "
                        "to email and will return on Monday."}), "s", self.OWN, self.TO)
        self.assertFalse(out["replied"])
        self.assertTrue(out["auto_replied"])

    def test_auto_submitted_header_marks_a_machine(self):
        out = reply_labels.read_thread(self.thread(
            {"id": "o", "internalDate": "200", "from": "jo.park@acme.com",
             "subject": "Re: hi", "snippet": "Thanks for your note",
             "headers": {"auto-submitted": "auto-replied"}}), "s", self.OWN, self.TO)
        self.assertFalse(out["replied"])

    def test_no_longer_with_the_firm_is_gone(self):
        out = reply_labels.read_thread(self.thread(
            {"id": "o", "internalDate": "200", "from": "jo.park@acme.com",
             "subject": "Automatic reply: hello",
             "snippet": "Jo Park is no longer with Acme. Please contact desk@acme.com"}),
            "s", self.OWN, self.TO)
        self.assertTrue(out["gone"])
        self.assertFalse(out["replied"])

    def test_a_person_mentioning_their_travel_still_replied(self):
        out = reply_labels.read_thread(self.thread(
            {"id": "r", "internalDate": "200", "from": "jo.park@acme.com",
             "subject": "Re: hello",
             "snippet": "Hi, thanks for reaching out. I'm out of office this "
                        "week but happy to talk after."}), "s", self.OWN, self.TO)
        self.assertTrue(out["replied"])
        self.assertTrue(out["from_recipient"])

    def test_a_colleague_answering_counts_as_the_firm(self):
        out = reply_labels.read_thread(self.thread(
            {"id": "r", "internalDate": "200", "from": "sam.lee@acme.com",
             "subject": "Re: hello", "snippet": "Jo passed this to me"}),
            "s", self.OWN, self.TO)
        self.assertTrue(out["from_recipient"])

    def test_a_delay_warning_is_not_a_bounce(self):
        out = reply_labels.read_thread(self.thread(
            {"id": "w", "internalDate": "150",
             "from": "Mail Delivery Subsystem <mailer-daemon@googlemail.com>",
             "subject": "Warning: could not send message for past 4 hours"}),
            "s", self.OWN, self.TO)
        self.assertFalse(out["bounced"])

    def test_a_reply_after_his_nudge_is_marked(self):
        out = reply_labels.read_thread(self.thread(
            {"id": "n", "internalDate": "150", "from": "me@example.edu",
             "subject": "Re: hello"},
            {"id": "r", "internalDate": "200", "from": "jo.park@acme.com",
             "subject": "Re: hello", "snippet": "Sorry I missed your first note"}),
            "s", self.OWN, self.TO)
        self.assertTrue(out["replied"])
        self.assertTrue(out["after_nudge"])


def _rec(mid, when, **kw):
    sent = when.astimezone(ET)
    base = {"id": mid, "thread": "t" + mid, "ms": int(when.timestamp() * 1000),
            "to": ["jo.park@acme.com"], "subject": "Recent Graduate Inquiring about ABS at Acme",
            "body": f"Dear Jo, body {mid}", "read_ms": int(when.timestamp() * 1000)
            + 40 * 86400000, "replied": False, "bounced": False, "gone": False,
            "replied_ms": 0, "days_to_reply": None}
    base.update(reply_ledger.timing(sent))
    base.update(kw)
    return base


class Ledger(unittest.TestCase):

    def test_send_time_is_new_york_time_across_dst(self):
        summer = reply_ledger.timing(datetime.datetime(2026, 7, 14, 13, 30,
                                                       tzinfo=datetime.timezone.utc))
        winter = reply_ledger.timing(datetime.datetime(2026, 12, 8, 13, 30,
                                                       tzinfo=datetime.timezone.utc))
        self.assertEqual((summer["hour"], summer["window"]), (9, "08:00-11:00"))
        self.assertEqual((winter["hour"], winter["window"]), (8, "08:00-11:00"))
        self.assertEqual(summer["weekday"], "Tue")

    def test_late_night_window_wraps_midnight(self):
        self.assertEqual(reply_ledger.window(23), "21:00-05:00")
        self.assertEqual(reply_ledger.window(2), "21:00-05:00")

    def test_hook_and_specificity(self):
        work = ("I came across your report on CMBS delinquencies and was "
                "interested in how the desk reads them.")
        background = "I came across your background in credit at Acme."
        field = "I have always been interested in structured credit."
        self.assertEqual(reply_ledger.hook(work), "their work")
        self.assertEqual(reply_ledger.specificity(work), 2)
        self.assertEqual(reply_ledger.hook(background), "their background")
        self.assertEqual(reply_ledger.specificity(background), 1)
        self.assertEqual(reply_ledger.specificity(field), 0)

    def test_content_reads_the_ask_and_sign_off(self):
        body = ("Dear Jo,\n\nI hope you're doing well. My name is Pat.\n\n"
                "I came across your work on ABS at Acme.\n\nIf you have 15–20 "
                "minutes in the coming weeks, I would appreciate it. I've "
                "attached my resume for your reference.\n\nBest regards,\nPat Doe")
        c = reply_ledger.content("Recent Graduate Inquiring about ABS at Acme", body)
        self.assertEqual(c["ask"], "If you have 15-20 minutes")
        self.assertTrue(c["names_a_window"])
        self.assertTrue(c["mentions_resume"])
        self.assertEqual(c["sign_off"], "best regards")
        self.assertEqual(c["greeting"], "Dear")
        self.assertEqual(c["paragraphs"], 3)

    def test_copies_to_guessed_addresses_fold_into_one_delivered_email(self):
        t = datetime.datetime(2026, 10, 6, 13, 0, tzinfo=datetime.timezone.utc)
        recs = [_rec("1", t, to=["jpark@acme.com"], bounced=True, body="Dear Jo, same"),
                _rec("2", t + datetime.timedelta(minutes=2), to=["jo.park@acme.com"],
                     body="Dear Jo, same",
                     replied=True, replied_ms=int(t.timestamp() * 1000) + 86400000,
                     days_to_reply=1.0)]
        units = reply_ledger.units(recs, cutoff_days=14)
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0]["status"], "replied")
        self.assertEqual(units[0]["copies"], 2)

    def test_every_copy_bounced_stays_out_of_the_rate(self):
        t = datetime.datetime(2026, 10, 6, 13, 0, tzinfo=datetime.timezone.utc)
        units = reply_ledger.units([_rec("1", t, bounced=True)], cutoff_days=14)
        self.assertEqual(units[0]["status"], "bounced")
        self.assertEqual(reply_ledger.decided(units), [])

    def test_silence_is_pending_until_the_cutoff(self):
        t = datetime.datetime(2026, 10, 6, 13, 0, tzinfo=datetime.timezone.utc)
        young = _rec("1", t, read_ms=int(t.timestamp() * 1000) + 5 * 86400000)
        old = _rec("2", t, body="Dear Jo, other", read_ms=int(t.timestamp() * 1000)
                   + 30 * 86400000)
        status = {u["id"]: u["status"] for u in reply_ledger.units([young, old], 14)}
        self.assertEqual(status, {"1": "pending", "2": "silent"})

    def test_cutoff_has_a_floor_and_a_fallback(self):
        self.assertFalse(reply_ledger.reply_cutoff([])["measured"])
        fast = [{"days_to_reply": 0.5} for _ in range(20)]
        self.assertEqual(reply_ledger.reply_cutoff(fast)["cutoff"],
                         reply_ledger.MIN_CUTOFF_DAYS)


class Recommend(unittest.TestCase):

    def at(self, y, m, d, h=12):
        return datetime.datetime(y, m, d, h, tzinfo=ET)

    def test_thanksgiving_week_rolls_to_the_next_tuesday(self):
        rec = send_timing.recommend(self.at(2026, 11, 25, 9))
        self.assertEqual(rec["start"].date(), D(2026, 12, 1))
        self.assertEqual((rec["start"].hour, rec["end"].hour), (8, 11))
        self.assertEqual(rec["basis"], "conventional")

    def test_inside_a_window_starts_now(self):
        now = self.at(2026, 12, 2, 9)
        rec = send_timing.recommend(now)
        self.assertEqual(rec["start"], now)

    def test_christmas_to_new_year_is_skipped(self):
        rec = send_timing.recommend(self.at(2026, 12, 18))
        self.assertEqual(rec["start"].date(), D(2027, 1, 5))
        self.assertIn("Christmas-New Year", rec["skipped"])

    def test_day_after_labor_day_is_blocked_but_not_after_columbus_day(self):
        self.assertEqual(send_timing.blocked(D(2026, 9, 8)), "next to Labor Day")
        self.assertEqual(send_timing.blocked(D(2026, 10, 13)), "")
        self.assertEqual(send_timing.blocked(D(2026, 10, 12)), "Columbus Day")

    def test_measured_evidence_moves_the_days(self):
        stats = {"weekday": {"Mon": {"verdict": "higher"},
                             "Thu": {"verdict": "lower"}},
                 "window": {}}
        rec = send_timing.recommend(self.at(2026, 12, 3), stats)
        self.assertEqual(rec["days"], ("Mon", "Tue", "Wed"))
        self.assertEqual(rec["basis"], "measured")

    def test_unclear_evidence_leaves_conventional_timing(self):
        stats = {"weekday": {d: {"verdict": "unclear"} for d in reply_ledger.DAYS},
                 "window": {}}
        self.assertEqual(send_timing.recommend(self.at(2026, 12, 3), stats)["days"],
                         send_timing.CONVENTIONAL_DAYS)

    def test_send_line_says_its_basis(self):
        with mock.patch.object(send_timing, "cached_stats", return_value=None):
            line = send_timing.send_line(self.at(2026, 11, 28))
        self.assertIn("Tue Dec 1, 08:00-11:00 ET", line)
        self.assertIn("conventional", line)

    def test_send_line_mentions_a_lean_that_agrees_without_claiming_it(self):
        lean = {"vs_rest": {"p_better": 0.93}, "group": {"rate": 0.2, "n": 60},
                "rest": {"rate": 0.11, "n": 150}}
        stats = {"weekday": {}, "window": {}, "slices": {"Tue-Thu 08:00-11:00": lean}}
        with mock.patch.object(send_timing, "cached_stats", return_value=stats):
            line = send_timing.send_line(self.at(2026, 11, 28))
        self.assertIn("conventional timing; his replies lean the same way", line)
        self.assertIn("20% of 60", line)
        self.assertIn("not proven", line)

    def test_split_needs_enough_on_both_sides(self):
        t = datetime.datetime(2026, 10, 6, 13, 0, tzinfo=datetime.timezone.utc)
        units = [{**_rec(str(i), t), "status": "replied" if i < 3 else "silent"}
                 for i in range(10)]
        out = send_timing.split(units, lambda u: u["id"] in ("0", "1", "2"),
                                br.prior(3, 10))
        self.assertEqual(out["verdict"], "too few")


class Patterns(unittest.TestCase):

    def test_nothing_credible_says_so_in_one_block(self):
        from jobagent.outreach import reply_patterns
        stats = {"decided": 200, "replies": 25, "overall": {},
                 "patterns": {"over 200 words": {"verdict": "unclear"}}}
        block = reply_patterns.prompt_block(stats)
        self.assertIn("No way of writing", block)
        self.assertEqual(reply_patterns.draft_notes("Dear Jo,", "", stats), [])

    def test_a_credible_pattern_is_named_and_checked(self):
        from jobagent.outreach import reply_patterns
        sp = {"verdict": "higher", "vs_rest": {"diff": 0.08},
              "group": {"rate": 0.2, "n": 80}, "rest": {"rate": 0.1, "n": 120}}
        stats = {"decided": 200, "replies": 28, "overall": {},
                 "patterns": {"specific to the person (names their work)": sp}}
        self.assertIn("more replies", reply_patterns.prompt_block(stats))
        notes = reply_patterns.draft_notes(
            "Dear Jo,\n\nI am interested in credit.\n\nBest regards,\nPat", "", stats)
        self.assertTrue(notes and "names their work" in notes[0])


class StyleWeight(unittest.TestCase):

    def test_weight_grows_with_the_window_not_fixed(self):
        from jobagent.outreach import style_profile as sp
        self.assertEqual(sp.reply_weight(120, 15), 4)
        self.assertEqual(sp.reply_weight(120, 0), 1)
        self.assertEqual(sp.reply_weight(20, 3), 2)

    def test_exemplars_include_an_answered_email_when_close_on_topic(self):
        from jobagent.outreach import style_profile as sp
        body = "Dear Jo,\n\n" + "word " * 120 + "\n\nBest regards,\nPat"
        def rec(i, replied):
            return {"id": str(i), "company": f"Firm{i}", "subject": f"S{i}",
                    "date": "2026-11-01", "body": body, "replied": replied,
                    "kind": "outreach"}
        hits = [(1.0, rec(1, False)), (0.9, rec(2, False)), (0.6, rec(3, True))]
        index = mock.Mock(newest=D(2026, 11, 2))
        index.search.return_value = hits
        with mock.patch("jobagent.outreach.outreach_retrieval.load_index",
                        return_value=index):
            picked = sp.exemplars("Firm", "ABS")
        self.assertEqual([p["subject"] for p in picked], ["S1", "S3"])

    def test_a_distant_answered_email_does_not_displace_the_topic(self):
        from jobagent.outreach import style_profile as sp
        body = "Dear Jo,\n\n" + "word " * 120 + "\n\nBest regards,\nPat"
        hits = [(1.0, {"company": "A", "subject": "S1", "date": "2026-11-01",
                       "body": body, "replied": False}),
                (0.9, {"company": "B", "subject": "S2", "date": "2026-11-01",
                       "body": body, "replied": False}),
                (0.2, {"company": "C", "subject": "S3", "date": "2026-11-01",
                       "body": body, "replied": True})]
        index = mock.Mock(newest=D(2026, 11, 2))
        index.search.return_value = hits
        with mock.patch("jobagent.outreach.outreach_retrieval.load_index",
                        return_value=index):
            picked = sp.exemplars("Firm", "ABS")
        self.assertEqual([p["subject"] for p in picked], ["S1", "S2"])


if __name__ == "__main__":
    unittest.main()
