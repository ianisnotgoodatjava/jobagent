"""The parser's first offline test.

Every case below is a confirmation email that was once read wrongly and put a
bad row on the sheet, or was read as nothing and cost an application that had
to be logged by hand. They are written as messages rather than as regex
assertions, because what matters is what the mailbox produces, not which of
the forty patterns happens to catch it.

The real corpus — a frozen pull of every confirmation in the mailbox — lives
in tests/fixtures/confirmations.json and is deliberately not committed: it is
two years of one person's job search, and this repository can be published.
test_corpus_if_present picks it up when it is there and skips when it is not,
so the measured numbers are reproducible on the machine that has it without
the history leaving it.
"""

import json
import os
import unittest

from jobagent.core import confirmation_parser as cp

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
CORPUS = os.path.join(FIXTURES, "confirmations.json")


def msg(subject, sender, body=""):
    return {"subject": subject, "from": sender, "body": body,
            "date": "Wed, 19 Nov 2026 09:00:00 -0500"}


class TestNotApplications(unittest.TestCase):
    """Mail that matched the search and records no application.

    These are the parser working. Counting them as failures is what made the
    old figure — 27% of the mailbox "unparsed" — look like an unfixable mess
    rather than a short list of real bugs.
    """

    def test_job_alert_is_noise(self):
        out = cp.parse(msg("New job openings at Group Norgate Darmoor",
                           "LinkedIn <jobs-noreply@linkedin.com>"))
        self.assertFalse(out)
        self.assertEqual(out.reason, "noise")

    def test_account_signup_is_not_an_application(self):
        # Phillips 66's "Welcome! Thank you for Creating an Account" closes
        # with "thank you for your interest in Phillips 66" and went onto the
        # sheet as an application under the ATS's own sender name, "ATS_P66".
        out = cp.parse(msg("Welcome! Thank you for Creating an Account",
                           "ATS_P66 <noreply@p66.com>"))
        self.assertFalse(out)
        self.assertEqual(out.reason, "not-an-application")

    def test_talent_community_is_not_an_application(self):
        # Caught by the noise gate rather than the signup gate — the two
        # overlap on this wording, and which one fires only changes the
        # label. What must not happen is a row.
        out = cp.parse(msg("Thanks for joining our Talent Community",
                           "Acme Careers <careers@acme.com>"))
        self.assertIn(out.reason, ("noise", "not-an-application"))

    def test_every_reason_is_documented(self):
        """A Skipped whose reason has no entry in REASONS crashes the scan.

        scan() prints REASONS[reason] for each bucket, so a new reason added
        without its explanation is a KeyError in the nightly run.
        """
        import re
        source = open(cp.__file__).read()
        used = set(re.findall(r'Skipped\(\s*"([a-z-]+)"', source))
        self.assertTrue(used)
        self.assertEqual(used - set(cp.REASONS), set())


class TestCompanyFromSubject(unittest.TestCase):
    def test_linkedin_easy_apply(self):
        # LinkedIn's own receipt names the company and never the role.
        out = cp.parse(msg("Jane, your application was sent to Oakley Wenwick",
                           "LinkedIn <jobs-noreply@linkedin.com>"))
        self.assertEqual(out.company, "Oakley Wenwick")

    def test_role_at_company(self):
        out = cp.parse(msg("Your application to Credit Analyst at Lynford",
                           "Lynford <noreply@lynford.com>"))
        self.assertEqual((out.company, out.role), ("Lynford", "Credit Analyst"))

    def test_role_is_never_stored_as_the_company(self):
        # "Analyst, Bond Valuation Services" is a role. A role in the Company
        # column is worse than no row, because you have to find it to fix it.
        # The generic rules therefore refuse "interest in X" outright; only a
        # parser that already knows the employer may read it (see TestWorkday).
        out = cp.parse(msg("Thank you for your interest in Analyst, Bond Valuation Services",
                           "Fixed Income Pricing <careers@fipricing.com>"))
        self.assertNotIn("Analyst", out.company)

    def test_requisition_id_is_not_a_company(self):
        # A recruiter's own gmail tells you nothing, so there is no domain to
        # fall back to and the subject is all there is.
        out = cp.parse(msg("Application for 40217752-WD Credit Analyst",
                           "Jane Doe <jane@gmail.com>"))
        self.assertFalse(out)
        self.assertEqual(out.reason, "no-company")

    def test_workday_requisition_code_comes_off_the_role(self):
        # "40217752-WD Credit Analyst": the digits were stripped and the
        # orphaned ATS code left behind, so two ZDV credit roles sit on the
        # sheet today as "WD Credit Analyst ..." and "WD Credit Portfolio
        # Management Analyst ...". role_extract's own requisition rule looks
        # for the id and the code together, so once the id had gone it could
        # no longer see the code.
        out = cp.parse(msg("Application for 40217752-WD Credit Analyst",
                           "Lynford Careers <careers@lynford.com>"))
        self.assertEqual(out.role, "Credit Analyst")

    def test_trailing_requisition_noise_is_trimmed(self):
        out = cp.parse(msg("Your application to Lorworth - Application Received",
                           "noreply@mailer.example.net"))
        self.assertEqual(out.company, "Lorworth")


class TestCompanyFromSender(unittest.TestCase):
    """Most confirmations say "Thank you for applying!" and nothing else.

    Throwing the display name away is what left ~350 emails unscanned.
    """

    def test_careers_suffix_is_stripped(self):
        out = cp.parse(msg("Thank you for applying!",
                           "Marmore Asset Management Careers <careers@ramirezco.com>"))
        self.assertEqual(out.company, "Marmore Asset Management")

    def test_hr_system_glued_to_the_name(self):
        # "ZDVUBHR" loses the "HR" and leaves "ZDVUB" — UB is Union Bank,
        # part of the old ZDV Union Bank name, not platform noise.
        out = cp.parse(msg("Thank you for your application",
                           "ZDVUBHR <zdvubhr@myworkday.com>"))
        self.assertEqual(out.company, "ZDV")

    def test_two_suffixes_need_two_passes(self):
        # "Stostead HR SuccessFactors" loses SuccessFactors first; only then is
        # "HR" at the end for the rule to see. One pass left "Stostead HR".
        out = cp.parse(msg("New Application Received",
                           "Stostead HR SuccessFactors <no-reply@successfactors.com>"))
        self.assertEqual(out.company, "Stostead")

    def test_icims_platform_tail(self):
        # iCIMS sends as "Calshaw Capital Management  @ icims". Stripping
        # "icims" alone left a dangling "@", which the final guard rejected,
        # and the whole application was dropped on that one character.
        out = cp.parse(msg("Thank you for your application",
                           "Calshaw Capital Management  @ icims <x@talent.icims.com>"))
        self.assertEqual(out.company, "Calshaw Capital Management")

    def test_recruiter_name_is_not_a_company(self):
        # Writing the recruiter's name into the Company column produced rows
        # called "Jane Roe" and "Doe, John".
        out = cp.parse(msg("Thank you for applying",
                           "Doe, John <jdoe@gmail.com>"))
        self.assertFalse(out)

    def test_initials_domain_corroborates_a_two_word_name(self):
        # "Quenworth Selford" and "Jane Roe" look identical to the person test;
        # the domain settles it.
        out = cp.parse(msg("Thank you for applying",
                           "Quenworth Selford <careers@qs.com>"))
        self.assertEqual(out.company, "Quenworth Selford")

    def test_bracketed_employer(self):
        out = cp.parse(msg("Thank you for applying",
                           "Jane Doe [DARHAVEN CAPITAL MANAGEMENT] <j@darhaven.com>"))
        self.assertIn("DARHAVEN", out.company.upper())

    def test_vendor_display_name_is_not_the_employer(self):
        # saashr.com is the UKG Ready host and reached the sheet as the
        # employer "saashr" for a XBV application.
        out = cp.parse(msg("Thank you for your application",
                           "Workday <noreply@saashr.com>"))
        self.assertFalse(out)

    def test_leftover_word_is_not_a_company(self):
        # A sender called "Calvale Global" left "Global" once the org-token logic
        # ran, and "Global" reached the sheet as a company.
        out = cp.parse(msg("Thank you for applying", "Global <x@mailer.example.net>"))
        self.assertFalse(out)
        self.assertEqual(out.reason, "company-blocklisted")


class TestWorkday(unittest.TestCase):
    """Workday was the worst source in the mailbox — 158 of the 247 unreadable
    confirmations came from it alone — because it leaves the subject to each
    employer and writes the role in the body."""

    def test_workday_at_company_display_name(self):
        # The generic rules refuse "interest in X" — X is a role as often as a
        # company. Here the display name already names the employer, so X can
        # only be the role.
        out = cp.parse(msg(
            "Thank you for your interest in Rating Analyst – Structured Finance, Colorado",
            '"Workday at Q&R Global" <qrgi@myworkday.com>'))
        self.assertEqual(out.company, "Q&R Global")
        self.assertIn("Rating Analyst", out.role)
        # Reached through the tenant table rather than the display name,
        # because the sheet's own spelling of a company beats every other
        # source. Either route is correct; what matters is that a sender-aware
        # rule handled it at all.
        self.assertTrue(out.parser.startswith("ats:"), out.parser)

    def test_status_change_subject(self):
        out = cp.parse(msg(
            "Status change for your Loan Portfolio Analyst - ONSITE Dayton, OH "
            "application at JFT Financial Group",
            "No_Replies_CNO_Workday_Notification CNOinc <cnoinc@myworkday.com>"))
        self.assertEqual(out.company, "JFT Financial Group")
        self.assertIn("Loan Portfolio Analyst", out.role)

    def test_company_repeated_in_subject_is_not_a_role(self):
        # "interest in ZDV Bank, Ltd." names the employer again. Reading it
        # as the role put "ZDV Bank Ltd" in the Position column.
        out = cp.parse(msg(
            "Thank you for your interest in ZDV Bank, Ltd. : "
            "10000001-WD Corporate Banking Analyst – Financial Institutions Group",
            "ZDVUBHR <zdvubhr@myworkday.com>"))
        self.assertEqual(out.company, "ZDV")
        self.assertNotIn("ZDV", out.role)
        self.assertIn("Corporate Banking Analyst", out.role)

    def test_falls_through_when_the_sender_names_nothing(self):
        # A Workday sender with no readable employer must still reach the
        # generic rules rather than being refused outright.
        out = cp.parse(msg("Your application to Trading Analyst at Jane Street",
                           "Workday <noreply@myworkday.com>"))
        self.assertEqual(out.company, "Jane Street")


class TestVendorSenders(unittest.TestCase):
    """What the frozen corpus taught, pinned.

    Each of these was a real confirmation that named its employer plainly
    somewhere in the message and still produced no row, or produced a wrong
    one. Together they were 226 of the 1437 emails in the mailbox.
    """

    def test_workday_tenant_is_the_employer(self):
        # The local part of a myworkday.com address is the employer's Workday
        # tenant. It was the only thing identifying 158 unread confirmations,
        # and the old rules threw it away twice over: the display name was
        # rejected for containing "@", and the domain for being a vendor's.
        out = cp.parse(msg("Thank You for Your Application!",
                           "penmeremerbrook@myworkday.com <penmeremerbrook@myworkday.com>",
                           "Thank you for applying to Penmere Merbrook."))
        self.assertEqual(out.company, "Penmere Merbrook")

    def test_display_name_that_is_only_the_address_says_nothing(self):
        # Taking "ashwick@myworkday.com" apart for words gave the company
        # "Ashwick Com", and "no-reply@us.greenhouse-mail.io" gave "Us - Io"
        # on 28 emails.
        out = cp.parse(msg("Thank you for your application",
                           "ashwick@myworkday.com <ashwick@myworkday.com>",
                           "Thank you for applying to Ashwick."))
        self.assertEqual(out.company, "Ashwick")

    def test_hr_suffix_comes_off_the_display_name(self):
        # The pattern read `hris?`, which matches "hri" and "hris" but never
        # "HR". Ten WMV confirmations were logged under the company "WMV HR".
        out = cp.parse(msg("Thank You for Your Application!",
                           "WMV HR <wmv@myworkday.com>"))
        self.assertEqual(out.company, "WMV")

    def test_underscores_and_glued_words(self):
        # "Radford_Bank_Workday-do-not-reply" named Radford Bank in its
        # display name through nine unread confirmations.
        out = cp.parse(msg("Thank You for Your Application!",
                           "Radford_Bank_Workday-do-not-reply <rb@myworkday.com>"))
        self.assertEqual(out.company, "Radford Bank")

    def test_run_together_name_is_split_but_a_spaced_one_is_not(self):
        # "TarnValleyHR" has to be split to be read; "Quenridge Recruiting" must
        # not be, and splitting it produced the company "Co Bank".
        self.assertEqual(cp._split_camel("TarnValleyHR"), "Tarn Valley HR")
        self.assertEqual(cp._split_camel("Quenridge Recruiting"), "Quenridge Recruiting")
        self.assertEqual(cp._split_camel("ZDVUBHR"), "ZDVUBHR")

    def test_explicit_subject_beats_a_noisy_display_name(self):
        # "No_Replies_JFT_Workday_Notification CNOinc" survives every guard
        # and becomes a 34-character company. The same message ends
        # "...application at JFT Financial Group".
        out = cp.parse(msg(
            "Status change for your Loan Portfolio Analyst application "
            "at JFT Financial Group",
            "No_Replies_CNO_Workday_Notification CNOinc <cnoinc@myworkday.com>"))
        self.assertEqual(out.company, "JFT Financial Group")

    def test_vendor_account_number_is_not_a_company(self):
        # "u1821112.wl.sendgrid.net" reached the sheet as the company
        # "U1821112".
        self.assertEqual(
            cp._employer_from_subdomain(
                cp._sender("X <noreply@u1821112.wl.sendgrid.net>")), "")

    def test_opaque_vendor_plumbing_yields_no_employer(self):
        # Oracle Recruiting gives each pod a four-letter code and sends as
        # "exvv.fa.sender"; Paylocity appends a random token to "recruiting".
        # Both became companies: "Exvvfasender", "Recruiting27Koy7Oan1L". A
        # miss is better than a row nobody can act on.
        for local in ("exvv.fa.sender", "recruiting+27koy7oan1l"):
            self.assertEqual(
                cp._employer_slug(cp._sender(f"X <{local}@mail.paylocity.com>")),
                "", local)

    def test_oracle_recruiting_names_nobody(self):
        # End to end: the display name is the address, the local part is a
        # pod code, the domain is Oracle's. Six confirmations, no employer
        # anywhere in the headers.
        out = cp.parse(msg(
            "Job Application Update",
            "exvv.fa.sender@workflow.mail.us2.cloud.oracle.com "
            "<exvv.fa.sender@workflow.mail.us2.cloud.oracle.com>"))
        self.assertFalse(out)
        self.assertEqual(out.reason, "no-company")

    def test_a_leading_digit_can_be_part_of_a_name(self):
        # "Corstead" and "1978 Partners" are firms. Refusing anything starting
        # with a digit meant both applications were logged by hand.
        out = cp.parse(msg("Confirmation of your application to 3arc",
                           "3arc <careers@3arc.com>"))
        self.assertEqual(out.company, "3arc")

    def test_a_rejected_subject_company_falls_back_to_the_sender(self):
        # "Thank you for applying to the 2026 Global Credit Markets Analyst
        # Program" captures a requisition-shaped company, and the parse ended
        # there — even though the sender was brinhavencareers.com all along.
        out = cp.parse(msg(
            "Thank you for applying to the 2026 Global Credit Markets Analyst Program",
            "Brinhaven Careers <noreply@brinhavencareers.com>"))
        self.assertTrue(out, out)
        self.assertIn("brinhaven", out.company.lower())

    def test_the_role_is_never_the_employer(self):
        # Once the employer is known, "your interest in X" is read as the
        # role. On four messages X was the employer written out in full, and
        # it overwrote a correct job title: "Analyst, Index Linked Notes"
        # became "Fenshaw Wealth Advisors".
        out = cp.parse(msg(
            "Thank you for your interest in Fenshaw Wealth Advisors",
            "Fenshaw Hiring Team <no-reply@ashbyhq.com>",
            "Thank you for applying for the Analyst, Index Linked Notes role."))
        self.assertIn("Analyst", out.role)
        self.assertNotIn("Fenshaw", out.role)

    def test_job_alert_feed_named_only_in_the_display_name(self):
        # "Group Norgate Darmoor - Jobs Alerts". The subject of a digest is
        # whatever that week's marketing line was, so the subject rules
        # cannot see it.
        out = cp.parse(msg(
            "Ever felt like there's a secret handshake to landing jobs",
            "Group Norgate Darmoor - Jobs Alerts <x@u1821112.wl.sendgrid.net>"))
        self.assertFalse(out)
        self.assertEqual(out.reason, "not-an-application")

    def test_a_stripped_platform_word_can_leave_a_generic_noun(self):
        # "Recruiting Department" became the company "Department", and
        # "System Generated" became "Generated", once the platform word in
        # front of each came off.
        for display in ("Recruiting Department", "System Generated",
                        "HR Division", "Talent Office"):
            out = cp.parse(msg("Thank you for your application",
                               f"{display} <notifications@app.brightmove.com>"))
            self.assertFalse(out, display)

    def test_invisible_characters_are_stripped(self):
        # One Harholm Re subject carried seven zero-width spaces in front of
        # the company name. Nothing shows them, and the key company_id builds
        # from such a name matches no row on the sheet.
        out = cp.parse(msg(
            "Your application to \u200b\u200b\u200bHarholm Re Group",
            "Recruiting <noreply@harholmre.com>"))
        self.assertEqual(out.company, "Harholm Re Group")

    def test_a_role_hanging_off_a_subject_company_is_cut(self):
        out = cp.parse(msg(
            "Your application to Harholm Re Group - Credit Research Analyst",
            "Recruiting <noreply@mail.paylocity.com>"))
        self.assertEqual(out.company, "Harholm Re Group")

    def test_tenant_table_entries_are_reachable(self):
        """A table entry keyed on something _employer_slug never produces is
        dead weight that reads as coverage."""
        for slug in cp.TENANTS:
            self.assertEqual(
                slug, cp._employer_slug(cp._sender(f"X <{slug}@myworkday.com>")),
                f"TENANTS key {slug!r} cannot be produced by _employer_slug")


class TestCorpus(unittest.TestCase):
    """Runs the frozen mailbox pull, when this machine has it."""

    def test_corpus_if_present(self):
        if not os.path.exists(CORPUS):
            self.skipTest(f"no corpus at {CORPUS}")
        messages = json.load(open(CORPUS))
        report = cp.measure(messages)
        # Not an accuracy assertion — the corpus grows and companies change
        # their ATS. This pins the shape of the result so measure() cannot
        # quietly stop counting, which is how a regression hides.
        self.assertEqual(report["read"] + report["missed"] + report["excluded"],
                         report["total"])
        self.assertTrue(report["read"] > 0)
        self.assertEqual(set(report["by_reason"]) - set(cp.REASONS), set())


if __name__ == "__main__":
    unittest.main()


class TestLinkedInNotices(unittest.TestCase):
    """LinkedIn puts the role in the body, between two mentions of the company.

    Every one of these reached the sheet as the placeholder "Analyst" before
    the linkedin parser existed, and an Easy Apply often leaves no employer
    confirmation at all, so this notice is the only record of the application.
    """

    def test_role_is_read_from_the_body(self):
        out = cp.parse(msg(
            "Jane, your application was sent to Lorcroft Wencroft",
            "LinkedIn <jobs-noreply@linkedin.com>",
            "Your application was sent to Lorcroft Wencroft Research Associate "
            "Lorcroft Wencroft New York City Metropolitan Area View job: "
            "https://www.linkedin.com/comm/jobs/view/4401937562"))
        self.assertEqual(out.company, "Lorcroft Wencroft")
        self.assertEqual(out.role, "Research Associate")

    def test_role_keeps_a_trailing_year(self):
        out = cp.parse(msg(
            "Jane, your application was sent to The KBK Group",
            "LinkedIn <jobs-noreply@linkedin.com>",
            "Your application was sent to The KBK Group Investment Banking "
            "Analyst 2026 The KBK Group Ridgewood, NJ View job: "
            "https://www.linkedin.com/comm/jobs/view/4417260384"))
        self.assertEqual(out.company, "The KBK Group")
        self.assertEqual(out.role, "Investment Banking Analyst 2026")

    def test_company_inside_the_role_does_not_truncate_it(self):
        out = cp.parse(msg(
            "Jane, your application was sent to KFC",
            "LinkedIn <jobs-noreply@linkedin.com>",
            "Your application was sent to KFC Sales Trader KFC Texas, United "
            "States View job: https://www.linkedin.com/comm/jobs/view/448"))
        self.assertEqual(out.company, "KFC")
        self.assertEqual(out.role, "Sales Trader")

    def test_saved_job_reminder_is_not_an_application(self):
        out = cp.parse(msg(
            "Jane, apply now to \u2018Trade Analyst - Margin at Valford Financial Group\u2019",
            "LinkedIn <jobs-noreply@linkedin.com>",
            "Your saved job at Valford Financial Group is still available. "
            "Trade Analyst - Margin Valford Financial Group New York"))
        self.assertIsInstance(out, cp.Skipped)


class TestTitleBoundedByRequisition(unittest.TestCase):
    """A title the sender cut short in the subject but wrote out in the body."""

    def test_znc_body_beats_a_truncated_subject(self):
        out = cp.parse(msg(
            "We\u2019ve Received Your Application for Analyst, Global Markets, U",
            "ZNC HR <hr.notifications@znc.com>",
            "Hello Jane , Thank you for your interest in ZNC. We have received "
            "your application for Analyst, Global Markets, U.S. Institutional Rates "
            "and Currency Sales - R260000001 and are currently reviewing "
            "your skills and experience."))
        self.assertEqual(out.company, "ZNC")
        self.assertEqual(
            out.role,
            "Analyst, Global Markets, U.S. Institutional Rates and Currency Sales")
