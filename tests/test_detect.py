"""What counts as an interview, an advert, or neither.

Every case here is a real message or calendar event from the user's own mail.
"""
from jobquest.sync import detect


# --- calendar events --------------------------------------------------------------------

def test_underscored_calendar_title_is_a_technical_round():
    # Underscores are separators to a reader but word characters to \b, which used to make
    # "Technical discussion_Sam" invisible to the rules.
    assert detect.interview_kind("Contoso_R1 Technical discussion_Sam Example") == "technical"


def test_hackathon_event_is_picked_up():
    assert detect.interview_kind("G2 AI Engineering Hackathon") == "assessment"
    assert detect.interview_kind("Weekly coding contest") == "assessment"


def test_ordinary_webinar_is_still_ignored():
    assert detect.interview_kind("Weeklies | Cloud Roadmap Series: Infrastructure for the agentic era") is None
    assert detect.interview_kind("Dentist appointment") is None


# --- emails -----------------------------------------------------------------------------

INITECH = ("Invitation for Final level discussion at in-person in INITECH at Bangalore "
         "for the role AIML + Gen AI Role on 18th Sep-2026")


def test_invitation_to_a_final_level_discussion_is_an_interview():
    assert detect.classify_email(INITECH, "", "recruiter@example.com") == "interview"


def test_a_named_round_still_needs_a_commitment():
    # Same round, no date, no invitation wording, no meeting link: outreach, not an interview.
    assert detect.classify_email("Final level discussion for the AIML role", "", "recruiter@example.com") is None
    assert detect.classify_email(
        "Final level discussion", "Please confirm your availability.", "recruiter@example.com"
    ) == "interview"


def test_job_adverts_and_digests_are_still_rejected():
    assert detect.classify_email("Walk-in interview | Python Developer", "", "jobs@naukri.com", bulk=True) is None
    assert detect.classify_email("✉️ Job | Senior Python Developer in Bangalore", "", "info@naukri.com") is None
    assert detect.classify_email(
        "Hiring drive this Saturday - interview on the spot", "", "hr@example.com", bulk=True
    ) is None


def test_rejection_still_wins_over_interview_words():
    assert detect.classify_email(
        "Your interview with Acme", "We regret to inform you that we are not moving forward.", "hr@acme.com"
    ) == "rejection"


def test_interview_date_read_from_the_subject():
    from datetime import date
    today = date(2026, 9, 16)
    assert detect.interview_date(INITECH, today=today) == date(2026, 9, 18)
    for text, expected in [
        ("Interview on 18 September 2026", date(2026, 9, 18)),
        ("Interview on Sep 18, 2026", date(2026, 9, 18)),
        ("Interview on 18/09/2026", date(2026, 9, 18)),
        ("Interview on 2026-09-18", date(2026, 9, 18)),
    ]:
        assert detect.interview_date(text, today=today) == expected, text


def test_dates_far_from_today_are_ignored():
    from datetime import date
    today = date(2026, 9, 16)
    # Copyright lines, offer deadlines and long-past mail must not schedule anything.
    assert detect.interview_date("© 2019-01-01 Acme Corp", today=today) is None
    assert detect.interview_date("Offer valid until 30 Jun 2027", today=today) is None
    assert detect.interview_date("No date here at all", today=today) is None


def test_application_confirmations_unchanged():
    assert detect.classify_email("Thanks for applying to Google", "", "noreply@google.com") == "application"
    assert detect.classify_email("You applied for 27 jobs on 07 Sep", "", "info@naukri.com") is None


# --- calendar invitations sent by mail --------------------------------------------------

def test_invited_discussion_is_an_interview_without_the_word():
    # Google and Outlook invites a recruiter sends: titled as a discussion, carrying an .ics.
    invite = ("Invitation from an unknown sender: Discussion with Globex Software @ "
             "Fri Sep 18, 2026 2pm - 3pm (IST) (me@example.com)")
    assert detect.classify_email(invite, "", "Sam <sam@example.com>", has_calendar_attachment=True) == "interview"
    assert detect.classify_email("AI Agents Discussion- Hooli", "", "sam@example.org",
                                 has_calendar_attachment=True) == "interview"
    assert detect.company_from_text(invite) == "Globex Software"
    assert detect.company_from_text("AI Agents Discussion- Hooli") == "Hooli"


def test_discussion_without_an_invite_or_from_a_list_is_not():
    assert detect.classify_email("Discussion with Globex Software", "", "sam@example.com") is None
    assert detect.classify_email("Panel discussion: AI in hiring", "", "events@x.com",
                                 bulk=True, has_calendar_attachment=True) is None
