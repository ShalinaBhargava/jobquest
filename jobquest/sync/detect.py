"""Deciding what a calendar event or email actually is.

Rules first, model second. The keyword pass below is what runs every sync: it is instant,
free and predictable. Claude is used only to pull the company and role out of the messages
that already matched - one batched call per sync, never one per message - and everything
still works with the CLI absent, just with domain-derived company names.
"""
from __future__ import annotations

import logging
import re
from datetime import date

log = logging.getLogger("jobquest.sync.detect")

# --------------------------------------------------------------------------------------
# Keyword rules
# --------------------------------------------------------------------------------------

INTERVIEW_PATTERNS = [
    (r"\bonsite\b|\bon-site\b|\bin[- ]person (interview|discussion|round|meeting)\b", "onsite"),
    (r"\bphone screen\b|\bscreening call\b|\brecruiter (call|screen)\b|\bintro call\b", "screen"),
    (r"\btechnical (round|interview|discussion)\b|\bcoding (round|interview)\b|\bsystem design\b", "technical"),
    (r"\bhr round\b|\bhr (discussion|interview)\b|\bculture fit\b|\bmanagerial (round|discussion)\b", "hr"),
    (r"\bonline assessment\b|\bcoding challenge\b|\btake[- ]home\b|\bhackerrank\b|\bcodesignal\b|\bassessment\b", "assessment"),
    # Hackathons and coding contests are scheduled, time-boxed events worth preparing for,
    # so they belong on the board next to interviews.
    (r"\bhackathon\b|\bcode ?fest\b|\bcoding (contest|competition)\b|\bcode challenge\b", "assessment"),
    # "Final level discussion", "R2 discussion": a named round, without the word interview.
    (r"\b(final|first|second|third|last|next)[ -](level|round)\b|\b(discussion|interview) round\b|\br\d[ _-]?(technical|hr|managerial)?\s*(round|discussion)\b", "interview"),
    (r"\binterview\b", "interview"),
]

#: Marks of a job advertisement or board digest rather than a real conversation.
#: Every one of these was observed on a real false positive.
JOB_AD_PATTERNS = [
    r"^\s*(?:\W*\s*)?job\s*\|",              # Naukri: "✉️ Job | Senior Python Developer in ..."
    r"walk[- ]?in interview\s*\|",
    r"\bwalk[- ]?in\b",
    r"expressed interest in your",
    r"\b(\d+\s+)?recruiters?\s+(viewed|expressed|shortlisted)",
    r"\burgent requirement\b",
    r"\bvirtual drive\b|\bmega drive\b|\bhiring drive\b",
    r"\bjob alert\b|\bjobs for you\b|\brecommended jobs\b|\bmatching jobs\b",
    r"\bapply now\b|\bapply here\b",
    r"\bwe are hiring\b|\bhiring for\b|\bopenings?\b",
    r"\bimmediate joiners?\b",
    r"share your updated (resume|cv|profile)",
    r"\bnew jobs? (for|matching)\b",
]

#: A real invitation says *when*. These are the phrases that carry a commitment.
CONFIRMED_INTERVIEW_PATTERNS = [
    r"invitation (for|to)\b.{0,60}\b(discussion|round|interview|meeting)\b",
    r"\bconfirm (your |the )?availability\b",
    # "...on 18th Sep-2026": naming a date is a commitment, however the mail is worded.
    r"\bon \d{1,2}(st|nd|rd|th)?[ -](jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)",
    r"interview (is |has been |was )?(scheduled|confirmed|booked|arranged)",
    r"(scheduled|confirmed) (your |the |an )?interview",
    r"invitation to interview",
    r"interview (invitation|confirmation)",
    r"your interview (is|will be) on",
    r"\breschedul\w*\b",
    r"\bthis (calendar )?invit\w*\b",
    r"looking forward to (speaking|meeting|talking) with you on",
]

#: An assessment only counts when it is plainly a *technical* one for a job.
ASSESSMENT_CONTEXT = re.compile(
    r"\b(coding|technical|programming|aptitude|online assessment|take[- ]home|"
    r"hackerrank|codesignal|codility|hackerearth|karat|mettl|dsa)\b", re.I
)

APPLICATION_PATTERNS = [
    r"thank you for applying",
    r"thanks for applying",
    r"we (have )?received your application",
    r"your application (has been received|to|for|was received)",
    r"application (received|submitted|confirmation)",
    r"we'?ve got your application",
]

#: Explicit confirmations that *you* applied, usually naming the position and the company.
#: These outrank the job-advert heuristics: LinkedIn, Naukri and the ATSes send them from
#: the very addresses their adverts come from, so requiring a non-board sender would throw
#: away exactly the mail that records an application. An advert never says "you applied".
APPLIED_CONFIRMATION_PATTERNS = [
    r"your application (was|has been) (sent|submitted|forwarded|received)",
    r"you (have |'ve )?(successfully )?applied (to|for)\b",
    r"application (was |has been )?successfully (sent|submitted|received)",
    r"your application for the (position|role|job) of",
    r"thank you for applying (to|for)\b",
    r"applied (to|for) the (position|role|job)",
    r"we (have )?received your application (to|for)",
]

#: Mail that says "you applied" about several applications at once, or about one only to
#: sell something. Naukri mails a nightly "You applied for 27 jobs on 07 Sep"; AmbitionBox
#: mails "You applied to CloudXtreme - see what employees have to say". Neither records a
#: new application, and the first names no employer at all, so both veto the check above.
APPLIED_DIGEST_PATTERNS = [
    r"you (have |'ve )?applied (to|for) \d+",
    r"\b\d+\s+jobs?\b",
    r"companies you applied",
    r"see what (employees|people) have to say",
    r"\breviews? of\b",
    r"\brate (your|the) (company|employer|interview)\b",
]

REJECTION_PATTERNS = [
    r"not (be )?moving forward",
    r"decided (to move forward|to proceed) with other",
    r"no longer (be )?under consideration",
    r"we (have )?decided not to",
    r"unfortunately[, ].{0,60}(not|other candidates)",
    r"regret to inform",
    r"were not selected",
    r"unsuccessful (on this occasion|at this time)",
]

#: Mail from these is never a job signal, however it reads.
IGNORE_SENDERS = re.compile(
    r"(noreply@|no-reply@)?(github|gitlab|stackoverflow|medium|substack|netflix|"
    r"spotify|amazon|flipkart|swiggy|zomato|uber|paytm|phonepe|"
    r"facebookmail|twitter|x\.com|instagram|pinterest|quora)\.",
    re.I,
)

#: Free mail hosts: the sender domain tells you nothing about which company it is.
GENERIC_DOMAINS = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com",
    "yahoo.in", "icloud.com", "protonmail.com", "live.com", "rediffmail.com",
}

#: Applicant-tracking systems send on behalf of a company; their domain is not the company.
ATS_DOMAINS = {
    "greenhouse.io", "lever.co", "myworkday.com", "myworkdayjobs.com", "ashbyhq.com",
    "smartrecruiters.com", "workable.com", "breezy.hr", "jazzhr.com", "icims.com",
    "taleo.net", "successfactors.com", "hire.lever.co", "eu.greenhouse.io",
    "linkedin.com", "naukri.com", "indeed.com", "instahyre.com", "hirist.tech",
    "talentrecruit.com", "oraclecloud.com", "zohorecruit.com", "keka.com",
}

#: Video-call and scheduling platforms host the conversation; they are never the employer.
MEETING_DOMAINS = {
    "meet.google.com", "zoom.us", "teams.microsoft.com", "teams.live.com",
    "whereby.com", "meet.jit.si", "calendly.com", "webex.com", "gotomeeting.com",
    "bluejeans.com", "chime.aws", "skype.com", "google.com", "goo.gl",
}

_MEETING_LINK = re.compile(
    r"https?://(?:[\w.-]*\.)?(meet\.google\.com|zoom\.us|teams\.microsoft\.com|"
    r"teams\.live\.com|whereby\.com|meet\.jit\.si)/\S+", re.I
)


#: Calendar titles and subject lines glue words together with underscores and pipes
#: ("Contoso_R1 Technical discussion_Sam"). Those are separators to a reader, but they
#: are word characters to \b, which silently defeated every pattern that ends in one.
_GLUE = re.compile(r"[_|/\\]+")


def normalise(text: str) -> str:
    return _GLUE.sub(" ", (text or "").lower())


def interview_kind(text: str) -> str | None:
    """Return the interview kind if this text describes one, else None."""
    if not text:
        return None
    low = normalise(text)
    for pattern, kind in INTERVIEW_PATTERNS:
        if re.search(pattern, low):
            return kind
    return None


JOB_BOARD_SENDERS = re.compile(
    r"@(?:[\w.-]*\.)?(naukri|linkedin|indeed|monster|shine|foundit|timesjobs|"
    r"instahyre|hirist|cutshort|glassdoor|internshala)\.", re.I
)

#: What a real calendar invitation to a hiring conversation is titled when it avoids the word
#: "interview": "Discussion with Globex Software", "AI Agents Discussion- Hooli".
INVITE_TOPICS = re.compile(r"\b(discussion|conversation|screening|intro(duction|ductory)? call)\b")

CANCELLED = re.compile(r"^\s*(cancell?ed|declined|withdrawn)\s*:", re.I)


def classify_email(
    subject: str,
    body: str,
    sender: str,
    *,
    bulk: bool = False,
    has_calendar_attachment: bool = False,
) -> str | None:
    """One of: interview | application | rejection | assessment | cancelled. None = ignore.

    `bulk` should be True when the message carried List-Unsubscribe / Precedence: bulk.
    That single header is the most reliable separator there is between a mass-mailed job
    advertisement and a person actually writing to you, and it is what stops a board's
    "Walk-in interview | ..." digest from being filed as a real interview.
    """
    if sender and IGNORE_SENDERS.search(sender):
        return None

    subject = subject or ""
    body = body or ""
    blob = normalise(f"{subject}\n{body}")

    # Rejection wins over everything: a rejection often quotes the role and the word
    # "interview", and calling it an interview would corrupt the funnel.
    for pattern in REJECTION_PATTERNS:
        if re.search(pattern, blob):
            return "rejection"

    if CANCELLED.match(subject) and interview_kind(subject):
        return "cancelled"

    # A digest ("you applied for 27 jobs on 07 Sep") or review-bait ("you applied to X -
    # see what employees say") wears the same words as a confirmation while recording no
    # new application, so it is thrown out before either application check runs.
    if any(re.search(p, blob) for p in APPLIED_DIGEST_PATTERNS):
        return None

    # An explicit "you applied to X at Y" is a record of your own action, so it is settled
    # here - before the advert heuristics, which would otherwise discard every application
    # confirmation LinkedIn and Naukri send.
    for pattern in APPLIED_CONFIRMATION_PATTERNS:
        if re.search(pattern, blob):
            return "application"

    is_advert = (
        any(re.search(p, blob) for p in JOB_AD_PATTERNS)
        or bool(sender and JOB_BOARD_SENDERS.search(sender))
    )

    kind = interview_kind(blob)

    # A calendar invitation already commits to a time, so a person-sent one titled as a
    # discussion is an interview even without the word. The model pass still judges it.
    if (not kind and has_calendar_attachment and not bulk and not is_advert
            and INVITE_TOPICS.search(normalise(subject))):
        return "interview"

    if kind == "assessment":
        # "assessment" alone matches credit-card and insurance mail. Demand a technical
        # context, and never accept it from a bulk sender.
        if ASSESSMENT_CONTEXT.search(blob) and not bulk and not is_advert:
            return "assessment"
        return None

    if kind:
        if is_advert:
            return None  # a job ad that merely contains the word "interview"
        # A real invitation commits to a time: an .ics attachment, a meeting link, or
        # explicit confirmation wording. Anything vaguer is outreach, not an interview.
        confirmed = (
            has_calendar_attachment
            or bool(_MEETING_LINK.search(body))
            or any(re.search(p, blob) for p in CONFIRMED_INTERVIEW_PATTERNS)
        )
        if confirmed and not bulk:
            return "interview"
        return None

    for pattern in APPLICATION_PATTERNS:
        if re.search(pattern, blob):
            # Application confirmations are frequently sent by bulk ATS mailers, so bulk
            # is tolerated here - but a job advert is still not an application.
            return None if is_advert else "application"

    return None


def meeting_link(text: str) -> str:
    m = _MEETING_LINK.search(text or "")
    return m.group(0) if m else ""


# --------------------------------------------------------------------------------------
# When is it?
# --------------------------------------------------------------------------------------

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

#: "18th Sep-2026", "18 September 2026", "Sep 18, 2026", "18/09/2026", "2026-09-18".
_DATE_PATTERNS = [
    re.compile(r"\b(?P<d>\d{1,2})(?:st|nd|rd|th)?[ \-/](?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[ \-/,]+(?P<y>\d{4})\b", re.I),
    re.compile(r"\b(?P<mon>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[ \-/](?P<d>\d{1,2})(?:st|nd|rd|th)?[ \-/,]+(?P<y>\d{4})\b", re.I),
    re.compile(r"\b(?P<d>\d{1,2})[/-](?P<m>\d{1,2})[/-](?P<y>\d{4})\b"),
    re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b"),
]


def interview_date(text: str, *, today: date | None = None, window_days: int = 120) -> date | None:
    """The date an invitation names, if it names one.

    Only the date: the hour is rarely in the subject and guessing it wrongly is worse than
    leaving it for the calendar feed - or for you - to fill in. A date far from today is
    ignored, because those are almost always a deadline, a signature block or an ID.
    """
    if not text:
        return None
    today = today or date.today()
    # Both spellings: normalise() turns "/" into a space, which rescues "Discussion_18 Sep"
    # but would hide "18/09/2026", so the raw text is searched as well.
    haystacks = dict.fromkeys([text.lower(), normalise(text)])
    for pattern in _DATE_PATTERNS:
        for m in (m for h in haystacks for m in pattern.finditer(h)):
            parts = m.groupdict()
            month = _MONTHS[parts["mon"][:3].lower()] if parts.get("mon") else int(parts["m"])
            try:
                found = date(int(parts["y"]), month, int(parts["d"]))
            except ValueError:
                continue
            if -7 <= (found - today).days <= window_days:
                return found
    return None


# --------------------------------------------------------------------------------------
# Company naming
# --------------------------------------------------------------------------------------

def _domain_of(addr: str) -> str:
    m = re.search(r"@([\w.-]+)", addr or "")
    return m.group(1).lower().strip(".") if m else ""


def company_from_address(addr: str) -> str:
    """Best-effort company name from an email address. '' when the domain says nothing."""
    return _company_from_domain(_domain_of(addr))


#: Platforms that put their own name in the From display name. "Contoso
#: <notification@smartrecruiters.com>" is the employer; "LinkedIn <jobs-noreply@...>" is not.
_PLATFORM_NAMES = re.compile(
    r"^(linkedin|naukri|indeed|monster|shine|foundit|timesjobs|glassdoor|ambitionbox|"
    r"instahyre|hirist|cutshort|internshala|smartrecruiters|greenhouse|lever|workday|"
    r"ashby|workable|icims|taleo|successfactors|zoho ?recruit|keka|jobs?|careers?|"
    r"recruit(ing|ment)?|talent( acquisition)?|hr|no[- ]?reply|notifications?|team|"
    r"support|mailer|alerts?)\b",
    re.I,
)

#: Wrappers around a real name: "Careers at Acme", "Acme Recruiting", "Acme via LinkedIn".
_NAME_WRAPPERS = [
    (re.compile(r"\s+via\s+\w+\s*$", re.I), ""),
    (re.compile(r"^(careers?|jobs?|recruiting|recruitment|talent|hiring|hr)\s+(at|@)\s+", re.I), ""),
    (re.compile(r"\s+(careers?|jobs?|recruiting|recruitment|talent acquisition|hiring team|"
                r"hr team|team|notifications?|no[- ]?reply)\s*$", re.I), ""),
    # "GE HealthCare Workday" - the ATS appends itself to the company it sends for.
    (re.compile(r"\s+(workday|smartrecruiters|greenhouse|lever|ashby|icims|taleo|"
                r"successfactors|workable)\s*$", re.I), ""),
]


def company_from_sender_name(sender: str) -> str:
    """The employer out of a From display name.

    An ATS sends as the company it works for - "Contoso <notification@smartrecruiters.com>" -
    so the display name is the only place the employer appears, the domain being the
    vendor's. Returns '' when the name is the platform's own or says nothing.
    """
    if not sender:
        return ""
    name = sender.split("<")[0].strip().strip('"').strip()
    if not name or "@" in name:
        return ""
    for pattern, repl in _NAME_WRAPPERS:
        name = pattern.sub(repl, name).strip()
    if not name or _PLATFORM_NAMES.match(name) or len(name) > 60:
        return ""
    # A person's mail ("Chaitanya") is not a company; require something company-shaped.
    if not re.search(r"[A-Z0-9]", name) or len(name) < 2:
        return ""
    return name


def company_from_url(url: str) -> str:
    """Best-effort company name from a link - a meeting URL, or the event page a calendar
    invite points at. '' when the host is a meeting tool and so says nothing about who is
    on the other side."""
    m = re.match(r"\s*<?https?://([\w.-]+)", url or "", re.I)
    if not m:
        return ""
    host = m.group(1).lower().strip(".")
    if any(host == d or host.endswith("." + d) for d in MEETING_DOMAINS):
        return ""
    return _company_from_domain(host)


def _company_from_domain(domain: str) -> str:
    if not domain or domain in GENERIC_DOMAINS:
        return ""

    # Strip mail subdomains: careers.mail.stripe.com -> stripe.com
    parts = [p for p in domain.split(".") if p not in ("mail", "email", "mg", "smtp", "e", "em")]
    domain = ".".join(parts)

    for ats in ATS_DOMAINS:
        if domain == ats or domain.endswith("." + ats):
            # e.g. acme.greenhouse.io -> acme ; bare greenhouse.io -> nothing useful
            head = domain[: -(len(ats) + 1)]
            first = head.split(".")[0] if head else ""
            return _prettify(first) if first and first not in ("mail", "www") else ""

    base = _base_label(domain)
    # Transactional senders bolt "mail" onto the brand: hackerrankmail.com -> HackerRank.
    # Only as a suffix, and only when a real name is left behind (mailchimp keeps its own).
    if len(base) > 6 and base.endswith("mail"):
        base = base[: -len("mail")]
    return _prettify(base)


#: Second-level labels that are part of a public suffix, not a name: co.uk, com.au, co.in.
_PUBLIC_SECOND_LEVEL = {"co", "com", "net", "org", "ac", "gov", "edu"}


def _base_label(domain: str) -> str:
    """The name-carrying label of a host, whatever it is prefixed with. Email domains stop
    at one subdomain, but links wear any number of them: uni.monjin.com -> monjin."""
    parts = [p for p in domain.split(".") if p]
    if len(parts) < 2:
        return parts[0] if parts else ""
    if len(parts) >= 3 and parts[-2] in _PUBLIC_SECOND_LEVEL:
        return parts[-3]
    return parts[-2]


def _prettify(token: str) -> str:
    token = re.sub(r"[-_]+", " ", token or "").strip()
    if not token:
        return ""
    return " ".join(w.capitalize() if w.islower() else w for w in token.split())


def company_from_text(text: str) -> str:
    """Pull a company out of phrasing like 'Interview with Acme' or 'Acme | Interview'."""
    if not text:
        return ""
    # The keyword half is case-insensitive; the captured company must still start with a
    # capital, so "interview with the team" does not yield a company called "the".
    patterns = [
        r"(?i:(?:interview|discussion|conversation) (?:with|at|for))\s+([A-Z][\w&.\- ]{1,40}?)(?:\s+(?i:for)\b|\s*[|\-–—(,@]|$)",
        # "AI Agents Discussion- Hooli": the company tacked on after the topic.
        r"(?i:interview|discussion)\s*[|\-–—:]\s*([A-Z][\w&.\- ]{1,40}?)\s*$",
        r"^([A-Z][\w&.\- ]{1,40}?)\s*[|\-–—]\s*.*(?i:interview)",
        r"(?i:your application (?:to|at|for))\s+([A-Z][\w&.\- ]{1,40}?)(?:\s*[|\-–—(,]|$)",
        # "Your application was sent to Acme" - LinkedIn's exact wording.
        r"(?i:application (?:was |has been )?(?:sent|submitted|forwarded) to)\s+([A-Z][\w&.\- ]{1,40}?)(?:\s*[|\-–—(,.]|$)",
        # "You applied to Senior Engineer at Acme", "the position of X at Acme".
        r"(?i:you (?:have |'ve )?applied (?:to|for)).{0,80}?\s(?i:at|with)\s+([A-Z][\w&.\- ]{1,40}?)(?:\s*[|\-–—(,.]|$)",
        r"(?i:(?:position|role|job) of)\s+.{1,60}?\s(?i:at|with)\s+([A-Z][\w&.\- ]{1,40}?)(?:\s*[|\-–—(,.]|$)",
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            name = m.group(1).strip(" .-|")
            if 1 < len(name) <= 40 and name.lower() not in ("the", "us", "our team"):
                return name
    return ""


#: Wrappers that get captured alongside a job title and mean nothing on their own.
_ROLE_NOISE = re.compile(r"^(the|a|an|this|that|your|our|position|role|job|vacancy)$", re.I)


def role_from_text(text: str) -> str:
    """Pull the job title out of an application confirmation.

    Covers the phrasings the boards and ATSes actually send: "You applied to Senior
    Engineer at Acme", "Your application for the position of Data Scientist", "Application
    received for Backend Engineer".
    """
    if not text:
        return ""
    patterns = [
        r"(?i:applied (?:to|for)(?: the)?(?: (?:position|role|job) of)?)\s+([A-Z][\w/&.+\- ]{2,60}?)(?:\s+(?i:at|with|in)\b|\s*[|(,.]|\s+[-–—]\s+|$)",
        r"(?i:application (?:for|to)(?: the)?(?: (?:position|role|job) of)?)\s+([A-Z][\w/&.+\- ]{2,60}?)(?:\s+(?i:at|with|in)\b|\s*[|(,.]|\s+[-–—]\s+|$)",
        r"(?i:(?:position|role|job) of)\s+([A-Z][\w/&.+\- ]{2,60}?)(?:\s+(?i:at|with|in)\b|\s*[|(,.]|\s+[-–—]\s+|$)",
        # "Your application has been received for the Sr Developer- AI position" - how an
        # ATS acknowledges. Only "for": "application sent *to* Acme" names the company.
        r"(?i:application (?:(?:has |have )?been |was |is )?(?:received|submitted|sent|forwarded) for(?: the)?(?: (?:position|role|job) of)?)\s+([A-Z][\w/&.+\- ]{2,60}?)(?:\s+(?i:at|with|in)\b|\s*[|(,.]|\s+[-–—]\s+|$)",
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            role = m.group(1).strip(" .-|")
            # "...for the Sr Developer- AI position" - the noun is the sentence's, not the
            # title's.
            role = re.sub(r"\s+(position|role|job|opening|vacancy|req)$", "", role, flags=re.I)
            role = role.strip(" .-|")
            if 2 < len(role) <= 60 and not _ROLE_NOISE.match(role):
                return role
    return ""


# --------------------------------------------------------------------------------------
# Optional Claude pass: extract company/role from already-matched items
# --------------------------------------------------------------------------------------

_JUDGE_SYSTEM = (
    "You audit a job-seeker's mail for a tracker. You are strict: a job advertisement is "
    "not an interview. You output only the requested lines, with no commentary."
)

_JUDGE_PROMPT = """Each numbered item is an email that a keyword filter flagged as a possible
interview or technical assessment for THIS person. Many will be false positives.

{items}

Answer "yes" only if the item is genuinely about THIS person's own interview or technical
assessment - a scheduled conversation, an invitation to one, or a test they must take.

Answer "no" for anything else, including:
- job adverts, job-board digests, walk-in/drive announcements, "urgent requirement" postings
- recruiter mass-mail about roles they might apply to
- newsletters or practice-problem emails that merely mention interviews
- assessments unrelated to employment (credit cards, loans, insurance, investments)
- notifications that recruiters viewed or saved their profile

Output one line per item, in this exact format, and nothing else:

number=yes
number=no"""


def adjudicate_with_claude(items: list[dict]) -> list[dict]:
    """Drop items the model judges not to be a real interview/assessment.

    The keyword rules are tuned to over-match slightly; this is the pass that decides.
    One batched call. With the CLI unavailable every item is kept, so the rules alone
    still govern - conservative in the sense that nothing is silently discarded.
    """
    from .. import llm

    if not items or not llm.available():
        return items

    lines = [f"{i}. {it.get('text', '')[:280]}" for i, it in enumerate(items[:30], start=1)]
    raw = llm.generate(_JUDGE_PROMPT.format(items="\n".join(lines)),
                       system=_JUDGE_SYSTEM, purpose="fast")
    if not raw:
        return items

    verdicts: dict[int, bool] = {}
    for line in raw.splitlines():
        line = line.strip().strip("`-* ")
        if "=" not in line:
            continue
        left, _, right = line.partition("=")
        try:
            idx = int(left.strip().rstrip("."))
        except ValueError:
            continue
        verdicts[idx] = right.strip().lower().startswith("y")

    kept = []
    for i, item in enumerate(items, start=1):
        if verdicts.get(i, True):       # unjudged items are kept
            kept.append(item)
        else:
            item["rejected_by_model"] = True
            log.info("Model rejected as not-an-interview: %s", item.get("text", "")[:90])
    return kept


_SYSTEM = (
    "You extract structured facts from recruiting emails and calendar invites. "
    "You output only the requested lines in the requested format, with no commentary."
)

_PROMPT = """For each numbered item below, identify the hiring company and the job role.

{items}

Rules:
- The company is the employer hiring, never the applicant-tracking vendor (Greenhouse,
  Lever, Workday, Naukri, LinkedIn) and never the candidate's own name.
- If the role is not stated, write "?" for it.
- If you cannot identify the company, write "?" for it.

Output one line per item, in this exact format, and nothing else:

number|company|role

For example: 1|Stripe|Backend Engineer"""


def enrich_with_claude(items: list[dict]) -> list[dict]:
    """Fill in company/role for matched items. One batched call. Safe if the CLI is down.

    `items` need a 'text' key; 'company' and 'role' are filled in place when found.
    """
    from .. import llm

    if not items or not llm.available():
        return items

    lines = []
    for i, it in enumerate(items[:30], start=1):
        lines.append(f"{i}. {it.get('text', '')[:300]}")

    raw = llm.generate(_PROMPT.format(items="\n".join(lines)), system=_SYSTEM, purpose="fast")
    if not raw:
        return items

    for line in raw.splitlines():
        line = line.strip().strip("`-* ")
        parts = [p.strip() for p in line.split("|")]
        if len(parts) != 3:
            continue
        try:
            idx = int(parts[0].rstrip("."))
        except ValueError:
            continue
        if not (1 <= idx <= len(items)):
            continue
        company, role = parts[1], parts[2]
        target = items[idx - 1]
        if company and company != "?":
            target["company"] = company[:80]
        if role and role != "?":
            target["role"] = role[:80]

    return items
