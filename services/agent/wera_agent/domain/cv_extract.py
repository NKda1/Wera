"""A CV read without a model (CV-03).

Most of a CV is not ambiguous. Section headings are a closed vocabulary, date ranges are a
regex, bullets are marked with a bullet character, and skills are a comma-separated list under
a heading that says "Skills". A model was being asked to transcribe all of that — thousands of
tokens in and nearly as many back out, on the one document every later search is built on.

So this runs first, and the model only sees what this could not read. What makes that safe is
CV-03 itself: the result is a *proposal* the person confirms before anything is saved, so the
bar here is "right often enough to be worth correcting", not "right always". What this must
never do is quietly produce a confident wrong answer — hence `decline`, below.

What this deliberately does not attempt:

  * **A scanned PDF.** There is no text to parse; `cv-upload.ts` already refuses those.
  * **Two-column layouts**, where extraction interleaves the columns before this ever sees
    them. The giveaway is a section that has content but yields no datable entries.
  * **Deciding which half of "Acme Corp | Senior Engineer" is the title** when neither half
    carries a role word or a company suffix. A guess is recorded as a guess and the person
    fixes it in the editor they are required to visit anyway.

When this declines, `store.parse_cv` falls back to the `cv.parse` model call exactly as before.
The fallback is the safety net, not the plan.
"""

import re
from dataclasses import dataclass, field

from ..schemas.llm_outputs import ParsedCv, ParsedEducation, ParsedLanguage, ParsedLink, ParsedRole, ParsedSkill

# A heading is a short line naming a section. Matched against the start of the line so that
# "Professional Experience" and "Work Experience (selected)" both land, but a bullet that
# happens to mention experience does not — bullets are filtered out before this is consulted.
HEADINGS: dict[str, tuple[str, ...]] = {
    "experience": (
        "experience", "employment", "work history", "career history", "professional background",
        "work experience", "professional experience", "employment history", "relevant experience",
    ),
    "education": ("education", "academic", "qualifications", "academic background"),
    "projects": ("projects", "personal projects", "portfolio", "side projects", "selected projects"),
    "skills": (
        "skills", "technical skills", "technologies", "competencies", "core skills", "tools",
        "competences", "core competencies", "key competencies", "it skills", "computer skills",
    ),
    "summary": ("summary", "profile", "objective", "about me", "about", "personal statement"),
    "languages": ("languages", "spoken languages"),
    # (1 Dec) A UK CV's catch-all at the bottom: "Skills: …", "IT: …", "Languages: …", "Interests: …"
    # rows under one heading. Unrecognised, its rows fell into the section above and were lost with
    # it. Only its labelled rows are read (`_read_skills(labelled_only=True)`).
    "additional": (
        "additional information", "other information", "further information", "additional details",
    ),
    "links": ("links", "contact", "details", "personal details"),
    "interests": (
        "interests", "hobbies", "references", "awards", "certifications", "publications",
        "honours", "honors", "achievements", "activities", "extracurricular", "extra curricular",
        "volunteering", "positions responsibility",
    ),
}  # fmt: skip

# Headings that only count as the whole line. "Software" and "IT" name a skills section on plenty of
# CVs, but as a phrase they also open a job title ("Software Engineer", "IT Support Technician"), and
# the start-of-line rules below would turn that title into a heading.
_EXACT_HEADINGS: dict[str, str] = {
    "software": "skills", "it": "skills", "ict": "skills", "it literacy": "skills",
    "computer literacy": "skills",
}  # fmt: skip

# Words that make a heading a skills heading whatever else it names (1 Dec): "Interests & Skills"
# and "Languages and Skills" matched their first word's section, and Interests is thrown away whole.
_SKILL_HEADING_WORDS = frozenset({"skills", "competencies", "competences"})
# ...unless it also names a section that carries entries: "Experience & Skills" is still Experience.
_ENTRY_HEADING_WORDS = frozenset({"experience", "employment", "education", "projects", "qualifications"})

# A line that is page furniture rather than content (1 Dec). "References available upon request
# Page 1 of 2" is a PDF footer, and it starts with "references", so it was read as the References
# heading: everything after it on page 2 — a whole job, on the law CV — fell into Interests and
# was dropped. On the same CV in its 16 Nov reading, the skills went with it.
_NOISE = re.compile(r"(?i)^\s*(?:references?\s+(?:are\s+)?(?:available\s+)?(?:up)?on\s+request\b|page\s+\d+(?:\s+of\s+\d+)?\s*$)")

# Words that join two heading words without changing the heading: "Honours & Awards",
# "Education and Qualifications", "Areas of Interest".
_JOINERS = frozenset({"and", "or", "of", "the"})

# Long enough for "Professional Experience (most recent first)", short enough to exclude prose.
MAX_HEADING_CHARS = 48
# How many words a heading can have, once the joining words are taken out: "Key Skills & Competencies".
MAX_HEADING_WORDS = 4

BULLET = re.compile(r"^\s*[•·▪●■⁃∙*+–—-]\s+")

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
# 6 Dec: a season names a year ("Summer 2025", "Summer of 2025"). Unrecognised, "Intern, Permanent
# Mission of Kenya to the UN, Geneva Summer 2025" was no header, and the whole role was filed as a
# bullet of the job above it. `cv_build.year_month` reads it as the year.
_SEASON = r"(?:spring|summer|autumn|fall|winter)(?:\s+of)?\s+\d{4}"
_POINT = rf"(?:{_SEASON}|{_MONTH}\s+\d{{4}}|\d{{1,2}}[/.]\d{{4}}|\d{{4}}-\d{{1,2}}|\d{{4}})"
_OPEN = r"(?:present|current|now|ongoing|to date|date)"
DATE_RANGE = re.compile(rf"(?i)(?P<start>{_POINT})\s*(?:–|—|-|−|to|until|→)\s*(?P<end>{_OPEN}|{_POINT})")
# A header with one month for its date, not a range: a short placement ("June 2023 (2 Weeks)"). Only a
# month and a year at the end of the line count, so a sentence ending in a bare year does not.
SINGLE_DATE = re.compile(rf"(?i)(?:^|[\s,|–—-])(?P<date>{_SEASON}|{_MONTH}\s+\d{{4}})(?:\s*\([^)]*\))?\s*$")

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Loose on purpose: this is used to *remove* a phone number, and a missed one would travel.
PHONE = re.compile(r"(?:\+\d{1,3}[\s-]?)?(?:\(?\d{2,5}\)?[\s-]?){2,5}\d{2,5}")
URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s,;|]+|\b[\w-]+\.(?:com|dev|io|org|net|uk|me|ai)/[^\s,;|]+")

# Words that mark a fragment as a job title rather than an employer, and the reverse. Neither
# list needs to be complete: a fragment matching neither is what `ambiguous` records.
ROLE_WORDS = frozenset({
    "engineer", "developer", "programmer", "analyst", "scientist", "manager", "director",
    "intern", "internship", "consultant", "designer", "architect", "administrator",
    "specialist", "lead", "head", "officer", "assistant", "associate", "researcher",
    "technician", "apprentice", "apprenticeship", "trainee", "graduate", "founder",
    "freelance", "teacher", "tutor", "ambassador", "volunteer", "president", "treasurer",
    "secretary", "coordinator", "supervisor", "executive", "placement", "contractor",
    "steward", "mentor", "advisor",
})  # fmt: skip
ORG_WORDS = frozenset({
    "ltd", "limited", "inc", "llc", "llp", "plc", "gmbh", "corp", "corporation", "co",
    "company", "technologies", "tech", "labs", "laboratories", "group", "solutions",
    "systems", "university", "college", "school", "institute", "academy", "bank",
    "consulting", "partners", "foundation", "trust", "society", "club", "council", "nhs",
    "bbc", "services", "media", "studio", "agency", "ventures", "capital", "holdings",
    "industries",
})  # fmt: skip

# A short label and a colon ("Relevant Modules:", "Thesis:") introduces a note about the
# entry above, never a new entry.
LABELLED = re.compile(r"^[A-Za-z][\w\s&/-]{0,24}:")

# "Senior Engineer, Acme Corp | London" — any of these split a header into its parts.
SEPARATOR = re.compile(r"\s*(?:[|•·]|—|–|\s+-\s+|\sat\s|,)\s*", re.I)


@dataclass
class Extraction:
    """What was read, or why it wasn't.

    `cv` and `decline` are exclusive: a declined extraction has no CV, and the caller runs the
    model. `ambiguous` is not a decline — it names the headers where the title/employer split
    was a guess, so the reason a person is correcting something is recoverable from the logs.
    """

    cv: ParsedCv | None = None
    decline: str | None = None
    ambiguous: list[str] = field(default_factory=list)


def _heading(line: str) -> str | None:
    """The section a line names, if it names one."""
    text = line.strip().rstrip(":").strip()
    if not text or len(text) > MAX_HEADING_CHARS or BULLET.match(line):
        return None
    # "Languages: Python, Java, Go" is a skills line, not the Languages heading. A heading may
    # end in a colon but never carries content after one — without this, a CV that labels its
    # skill rows loses the whole Skills section to whichever label came first.
    if LABELLED.match(line.strip()) and line.strip()[line.index(":") + 1 :].strip():
        return None
    # A heading with a date on it is an entry, not a heading ("Education 2021-2024").
    if DATE_RANGE.search(text):
        return None
    lowered = re.sub(r"[^a-z\s]", " ", text.lower()).strip()
    lowered = re.sub(r"\s+", " ", lowered)
    if lowered in _EXACT_HEADINGS:
        return _EXACT_HEADINGS[lowered]
    named = {w for w in lowered.split() if w not in _JOINERS}
    if named & _SKILL_HEADING_WORDS and not named & _ENTRY_HEADING_WORDS and len(named) <= MAX_HEADING_WORDS:
        return "skills"
    for section, names in HEADINGS.items():
        if any(lowered == name or lowered.startswith(name + " ") for name in names):
            return section
    # "Honours & Awards" names a section without matching any phrase above: it is two heading
    # words joined. A heading built only out of its own section's vocabulary is still that
    # heading, and missing one is expensive — everything under it lands in the section before,
    # which is how an awards list became three projects.
    words = [w for w in lowered.split() if w not in _JOINERS]
    if words:
        for section, names in HEADINGS.items():
            vocabulary = {word for name in names for word in name.split()}
            if all(word in vocabulary for word in words):
                return section
    # A short line that starts or ends with a section's own words is that heading, with a word of its
    # own in front: "Legal Experience", "Key Skills & Competencies". Missed, the section's roles fell
    # into whatever section came before (a law CV's jobs read as degrees). A longer line is prose or
    # an entry, and is left alone.
    if words and len(words) <= MAX_HEADING_WORDS:
        for section, names in HEADINGS.items():
            for name in names:
                phrase = name.split()
                if words[: len(phrase)] == phrase or words[-len(phrase) :] == phrase:
                    return section
    return None


def _sections(lines: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """The lines before the first heading, and the lines under each heading.

    A section seen twice is appended to rather than replaced: "Experience" and "Further
    Experience" are one list as far as everything downstream is concerned.
    """
    preamble: list[str] = []
    found: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        if _NOISE.match(line):
            continue
        section = _heading(line)
        if section:
            current = section
            found.setdefault(section, [])
            continue
        (found[current] if current else preamble).append(line)
    return preamble, found


def _strip_contacts(text: str) -> str:
    """CV-06/PRIV-01: an email, phone or street number never becomes part of a name or a city.

    This is the same instrument as `pii.scrub_contacts` and for the same reason, applied here
    because these fragments are read *into* stored fields rather than sent anywhere.
    """
    text = EMAIL.sub(" ", text)
    text = URL.sub(" ", text)
    text = PHONE.sub(" ", text)
    return re.sub(r"\s{2,}", " ", text).strip(" ,;|•·-")


# "Location: Birmingham, UK" up to the next field ("| Phone: …") or the end of the line.
LOCATION_LABEL = re.compile(r"\b(?:location|address|based in|city)\s*:\s*([^|•·;]+?)\s*(?:[|•·;]|$)", re.I)
# A field whose value `_strip_contacts` took away: "Email:", "Phone:", left with nothing after.
_EMPTY_LABEL = re.compile(r"\b[A-Za-z][A-Za-z ]{0,15}:\s*(?=[|•·;,]|$)")


# 6 Dec: a phone number to *keep*, so stricter than `PHONE`: an international number ("+44 7754
# 612636", "+44 (0) 7700 900412", "+1 (415) 555-0100") or a UK one starting 0 ("07700 900321",
# "(020) 7946 0958"), 9 to 15 digits in all. A date range or a figure never starts with + or 0.
_PHONE_KEPT = re.compile(
    r"(?<![\w+])(?:\+\d{1,3}[\s.-]?(?:\(0\)[\s.-]?)?\(?\d{1,5}\)?|\(?0\d{1,4}\)?)(?:[\s.-]?\d{2,5}){1,4}(?!\w)"
)
_SEGMENT = re.compile(r"\s+[·•|]\s+|\s*[|•·]\s*")


def contacts(text: str) -> tuple[str | None, str | None, str | None]:
    """`(email, phone, location)` as the CV's header gives them, read from the raw text (6 Dec).

    For the contact proposal beside an uploaded CV (`schemas.cv.ContactProposal`): read here, in
    code, before the text is scrubbed for a model, and never sent to one (CV-06). Only the block
    above the first heading is searched, where a CV puts them. The location is the contact line's
    own place: a "Location:" field, or its first segment that is not a contact detail or a link
    ("London, UK (now Geneva) · name@example.com · +44 …" gives "London, UK (now Geneva)").
    """
    preamble, _ = _sections(text.splitlines())
    head = preamble[:12] if preamble else text.splitlines()[:12]
    email = next((m.group(0).rstrip(".") for line in head for m in [EMAIL.search(line)] if m), None)
    phone = None
    for line in head:
        for m in _PHONE_KEPT.finditer(line):
            if 9 <= sum(ch.isdigit() for ch in m.group(0)) <= 15:
                phone = m.group(0).strip()
                break
        if phone:
            break
    location = None
    for line in head:
        if not (EMAIL.search(line) or _PHONE_KEPT.search(line)):
            continue
        if labelled := LOCATION_LABEL.search(line):
            location = _strip_contacts(labelled.group(1)) or None
            break
        # Only the first segment: a later one is a link label or a headline, not a place.
        piece = _SEGMENT.split(line)[0].strip(" ,;")
        contact = EMAIL.search(piece) or URL.search(piece) or _PHONE_KEPT.search(piece) or ":" in piece
        if piece and not contact and not any(ch.isdigit() for ch in piece) and len(piece) <= 60:
            location = piece
            break
    return email, phone, location


def _without_empty_labels(text: str) -> str:
    return re.sub(r"\s{2,}", " ", _EMPTY_LABEL.sub(" ", text)).strip(" ,;|•·-")


def _looks_like_name(line: str) -> bool:
    """Two to four capitalised words, no digits, no comma.

    The comma is what keeps "London, United Kingdom" from being read as a person — it passes
    every other test here, and it sits exactly where a name sits.
    """
    text = _strip_contacts(line)
    if not text or "," in text or any(ch.isdigit() for ch in text):
        return False
    words = text.split()
    return 2 <= len(words) <= 4 and all(w[:1].isupper() for w in words if w[:1].isalpha())


def _header_like(text: str) -> bool:
    """Whether a line could be an entry's header rather than a bullet someone left unmarked.

    A header is short and is not a sentence. This is the only thing standing between "Added
    integration tests to the payments pipeline." and being read as the title of the next job,
    because the lookahead alone cannot tell them apart: both sit two lines above a date.
    """
    stripped = text.rstrip()
    # The length is a backstop against a paragraph, not the real test — project titles run
    # long ("High-Availability Distributed Key-Value Store – Python, Raft Consensus"). The
    # punctuation is what does the work: a bullet is a sentence and a header is not.
    return len(stripped) <= 120 and not stripped.endswith((".", ";", "!", "?"))


# Words a sentence cannot stop on: a bullet ending in one was cut by the page edge, not finished.
_DANGLING = frozenset({
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "by", "for", "with", "from",
    "into", "onto", "as", "its", "their", "his", "her", "our", "my", "via", "than", "that", "which",
    "who", "while", "across", "using", "through", "over", "under", "between", "within", "per",
})  # fmt: skip


def _wraps(bullet: str, text: str) -> bool:
    """Whether `text` is the PDF-wrapped tail of `bullet` rather than a line of its own (6 Dec).

    The bullet must be unfinished — no closing . ! ? or ) — and the line must read as the rest of
    a sentence: it starts in lower case ("across Europe, live in production…"), or the bullet
    stopped on a word or a comma no sentence ends on ("…by combining FFmpeg and" / "Whisper in
    Python…"). Without this a wrapped line that happened to be short and unpunctuated read as a
    header: under Projects it became a project of its own, and under Experience it became the
    first line of the next job's title.
    """
    end = bullet.rstrip()
    if not end or end.endswith((".", "!", "?", ")", ":", ";")):
        return False
    start = text.lstrip()
    # Lower case, but not a name written that way: "iOS Developer, Apple" heads the next job.
    if start[:1].islower() and not start[1:2].isupper():
        return True
    last = re.findall(r"[\w']+|[,&/–—-]$", end.lower())
    return bool(last) and (last[-1] in _DANGLING or last[-1] in {",", "&", "/", "–", "—", "-"})


def _person(preamble: list[str]) -> tuple[str, str, str | None, list[ParsedLink]]:
    """Name, location, headline and links, from the block above the first heading."""
    name = next((_strip_contacts(line) for line in preamble if _looks_like_name(line)), "")

    links: list[ParsedLink] = []
    for line in preamble:
        for url in URL.findall(line):
            clean = url.rstrip(".,;)")
            label = "LinkedIn" if "linkedin" in clean.lower() else "GitHub" if "github" in clean.lower() else "Website"
            if not any(x.url == clean for x in links):
                links.append(ParsedLink(label=label, url=clean))

    # A location is a line with a comma and no digits that isn't the name — "London, United
    # Kingdom". Left empty rather than guessed when nothing fits; the person fills it in, and
    # §5.7 treats an empty location as "no location filter" rather than as a wrong one.
    #
    # A labelled contact line says so itself: "Email: … | Phone: … | Location: Birmingham, UK"
    # is Birmingham. Read whole, it was stored as "Email: | Phone: | Location: Birmingham, UK"
    # (16 Nov) — the contacts went, their labels stayed — and every prompt was told so.
    location = ""
    for line in preamble:
        labelled = LOCATION_LABEL.search(line)
        if labelled:
            location = _strip_contacts(labelled.group(1))
            break
        text = _without_empty_labels(_strip_contacts(line))
        if text and text != name and "," in text and not any(ch.isdigit() for ch in text) and len(text) <= 60:
            location = text
            break

    # Whatever is left in the preamble once the name, the location and the contact details are
    # accounted for is the one-line pitch under the name. A CV that doesn't have one leaves
    # nothing behind here, which is why this is a leftover rather than a search.
    headline = None
    for line in preamble:
        text = _strip_contacts(line)
        if text and text not in (name, location) and len(text.split()) >= 3 and not _looks_like_name(line):
            headline = text
            break
    return name, location, headline, links


def _separators(header: str) -> list[re.Match[str]]:
    """Where `SEPARATOR` splits a header, never inside a bracket (6 Dec): "EuroScout Pro, full-stack
    scouting platform (live, private repo)" split at the comma in its bracket as well."""
    return [m for m in SEPARATOR.finditer(header) if not _depth(header[: m.start()])]


def _parts(header: str) -> list[str]:
    cuts = [0, *(x for m in _separators(header) for x in (m.start(), m.end())), len(header)]
    pieces = (header[cuts[i] : cuts[i + 1]] for i in range(0, len(cuts), 2))
    return [p.strip(" .") for p in pieces if p.strip(" .")]


def _split_header(header: str) -> tuple[str, str, str | None, bool]:
    """`(title, org, location, guessed)` from "Senior Engineer, Acme Corp | London"."""
    parts = _parts(header)
    if not parts:
        return "", "", None, False
    if len(parts) == 1:
        # Nothing to split on: "Monzo Bank" above a date range is either the employer or the
        # job title and the line does not say which. Both fields are required by the contract,
        # so both get the text and the header is flagged — the person clears one of them in the
        # editor. Dropping the entry instead would lose a whole job silently, which is worse.
        return parts[0], parts[0], None, True

    def role_score(part: str) -> int:
        return sum(word in ROLE_WORDS for word in re.findall(r"[a-z]+", part.lower()))

    def org_score(part: str) -> int:
        return sum(word in ORG_WORDS for word in re.findall(r"[a-z]+", part.lower()))

    location = None
    if len(parts) >= 3:
        tail = parts[-1]
        if len(tail) <= 30 and len(tail.split()) <= 3 and not role_score(tail) and not org_score(tail):
            location, parts = tail, parts[:-1]

    head, rest = parts[0], " ".join(parts[1:])
    # The usual order is "Title, Employer". It is only overturned on evidence: a role word on
    # the second fragment and none on the first, or a company suffix on the first.
    flip = (role_score(rest) > role_score(head)) or (org_score(head) > org_score(rest))
    title, org = (rest, head) if flip else (head, rest)
    guessed = not role_score(title) and not org_score(org)
    return title, org, location, guessed


def _split_project_header(header: str) -> tuple[str, str, str | None, bool]:
    """`(title, org, location, guessed)` for a project, which reads the other way round.

    A job is written "Title, Employer"; a project is written "Name — what it is". The name is
    the `org` because that is what `cv_build` builds the id from (`prj-ferry`), and a project
    with no description is its own description rather than a blank.

    6 Dec: the description is everything after the name as written. Rebuilt from its pieces, it
    lost its own commas ("full-stack scouting platform (live private repo)").
    """
    cut = next(iter(_separators(header)), None)
    name = (header[: cut.start()] if cut else header).strip(" .")
    rest = header[cut.end() :].strip(" .") if cut else ""
    if not name:
        return (rest, rest, None, False) if rest else ("", "", None, False)
    return (rest or name), name, None, False


def _entries(lines: list[str], ambiguous: list[str], *, project: bool = False, dateless: bool = False) -> list[ParsedRole]:
    """Roles or projects, grouped by the date range that heads each one.

    A date range is what marks a new entry: lines above it are its header, bullets below it are
    its bullets. The one genuinely undecidable line is an unmarked one in the middle — plenty of
    CVs write bullets as plain text, and the next entry's title is also plain text. It is read
    as a *header* when a date range follows it closely with no bullet in between, and as a
    bullet otherwise, which is the order a CV actually puts them in.
    """
    entries: list[ParsedRole] = []
    pending: list[str] = []
    body = [(line, line.strip()) for line in lines]
    kept = [i for i, (_, text) in enumerate(body) if text]

    def heads_an_entry(at: int) -> bool:
        """Whether the next line or two turn this into an entry header rather than a bullet."""
        for index in kept[kept.index(at) + 1 :][:2]:
            line, text = body[index]
            if BULLET.match(line):
                return False
            if DATE_RANGE.search(text) or SINGLE_DATE.search(text):
                return True
        return False

    split = _split_project_header if project else _split_header

    def add_entry(header: str, start: str, end: str, *, require_split: bool = False) -> bool:
        title, org, location, guessed = split(header)
        if require_split and (guessed or LABELLED.match(header)):
            # A line under a heading is not automatically an entry. "First Class Honours
            # expected" and "Relevant Modules: Advanced Algorithms, …" sit under Education and
            # are notes on the degree above; without this they become degrees of their own —
            # and the second one splits on its commas convincingly enough to look like one.
            return False
        if guessed and header:
            ambiguous.append(header)
        entries.append(ParsedRole(title=title, org=org, location=location, start=start, end=end, bullets=[]))
        return True

    def absorb(text: str) -> bool:
        """Fold a second header line into the entry above it, if that entry wants one.

        The layout: the employer or institution on one line with the dates right-aligned onto
        it, and the job title or degree underneath. The first line splits into nothing — one
        fragment doing duty as both title and org — which is exactly the state this repairs.
        """
        last = entries[-1]
        if last.bullets or last.title != last.org:
            return False
        merged = f"{last.org}, {text}"
        title, org, location, guessed = split(merged)
        if guessed:
            return False
        if ambiguous and ambiguous[-1] == last.org:
            ambiguous.pop()
        last.title, last.org, last.location = title, org, location or last.location
        return True

    def add_text(text: str) -> None:
        """An unmarked line: a bullet, or the tail of the one above it.

        A PDF wraps a long bullet onto a second line, and that line arrives here looking like a
        bullet of its own ("**22%**.", "system."). A bullet left mid-sentence is the giveaway —
        if the one above does not end in sentence punctuation, this finishes it.
        """
        last = entries[-1].bullets[-1] if entries[-1].bullets else ""
        if last and not last.rstrip().endswith((".", "!", "?", ":", ";")):
            entries[-1].bullets[-1] = f"{last.rstrip()} {text.lstrip()}"
        else:
            entries[-1].bullets.append(text)

    for index in kept:
        line, text = body[index]

        if BULLET.match(line):
            if entries:
                # A header buffer that never found a date was never a header.
                entries[-1].bullets.extend(pending)
                entries[-1].bullets.append(BULLET.sub("", line).strip())
            pending = []
            continue

        if found := DATE_RANGE.search(text):
            add_entry(
                " ".join([*pending, DATE_RANGE.sub("", text).strip(" ,;|–—-")]).strip(),
                found.group("start"),
                found.group("end"),
            )
            pending = []
            continue
        if single := SINGLE_DATE.search(text):
            add_entry(
                " ".join([*pending, text[: single.start()].strip(" ,;|–—-")]).strip(),
                single.group("date"),
                single.group("date"),
            )
            pending = []
            continue

        if entries and entries[-1].bullets and not pending and _wraps(entries[-1].bullets[-1], text):
            entries[-1].bullets[-1] = f"{entries[-1].bullets[-1].rstrip()} {text.lstrip()}"
            continue
        if entries and _header_like(text) and not heads_an_entry(index) and absorb(text):
            continue
        if entries and not _header_like(text):
            add_text(text)  # a sentence: a bullet whose marker didn't survive, or its tail
        elif heads_an_entry(index) or (not entries and not dateless):
            pending.append(text)
            del pending[:-3]  # a header is a line or two; more means the buffer is drifting
        elif dateless:
            # No date is coming, and this section allows entries without one — a degree and a
            # side project are both routinely written with no years at all, and sending a whole
            # CV to a model over one undated line would be the tail wagging the dog. The blanks
            # are visible in the editor, which is where a missing date gets filled in anyway.
            header = " ".join([*pending, text]).strip()
            pending = []
            if not add_entry(header, "", "", require_split=not project) and entries:
                add_text(text)
        else:
            add_text(text)

    if dateless and pending:
        add_entry(" ".join(pending).strip(), "", "", require_split=not project)

    return entries


def _education(lines: list[str], ambiguous: list[str]) -> list[ParsedEducation]:
    """Education entries. Same shape as a role, with degree and institution in place of title
    and employer — and the same "usually in this order" rule, since a CV writes the degree
    first about as reliably as it writes the job title first."""
    out: list[ParsedEducation] = []
    for role in _entries(lines, ambiguous, dateless=True):
        degree = role.title or role.org
        institution = role.org if role.title else ""
        # "BSc Computer Science, University of Leeds" splits the usual way round, but a line
        # naming a university on the left is the one case worth correcting here.
        if institution and any(word in ORG_WORDS for word in re.findall(r"[a-z]+", degree.lower())):
            degree, institution = institution, degree
        out.append(ParsedEducation(degree=degree, institution=institution, start=role.start, end=role.end))
    return out


# ---- skills and spoken languages -------------------------------------------------------------

# A skill is short; anything longer is a sentence about the person. Measured without a bracketed
# qualifier (1 Dec): "Legal Research (Lexis+, Westlaw UK, Practical Law)" is a short skill with a
# detail, not a 49-character sentence. 40, not 30 (1 Dec): "Document Drafting & Proofreading" (32)
# is a skill a law CV lists, and was being dropped.
MAX_SKILL_CHARS = 40
MAX_SKILL_WORDS = 4
# The whole term, qualifier included, still has a ceiling: a bracket holding a paragraph is prose.
MAX_TERM_CHARS = 80
MAX_SKILLS = 40  # ParsedCv caps at 40

_OPEN_BRACKETS, _CLOSE_BRACKETS = "([{", ")]}"
_ITEM_SEPARATORS = ",;|•·"
_BRACKETED = re.compile(r"\s*[(\[{][^)\]}]*[)\]}]")

# Spoken languages, as a closed list (1 Dec). "Languages: Python, Go" is a row of programming
# languages and stays in skills; "English (Native)" is not a skill at all. Only a name on this list,
# or one carrying a level like "(Native)", is moved to `languages`.
NATURAL_LANGUAGES = frozenset({
    "afrikaans", "akan", "albanian", "amharic", "arabic", "armenian", "azerbaijani", "basque",
    "belarusian", "bengali", "bosnian", "british sign language", "bsl", "bulgarian", "burmese",
    "cantonese", "catalan", "chinese", "croatian", "czech", "danish", "dutch", "english",
    "estonian", "farsi", "filipino", "finnish", "flemish", "french", "gaelic", "galician",
    "georgian", "german", "greek", "gujarati", "hausa", "hebrew", "hindi", "hungarian",
    "icelandic", "igbo", "indonesian", "irish", "italian", "japanese", "kannada", "kazakh",
    "khmer", "kinyarwanda", "korean", "kurdish", "lao", "latin", "latvian", "lingala",
    "lithuanian", "luganda", "luxembourgish", "macedonian", "malay", "malayalam", "maltese",
    "mandarin", "mandarin chinese", "marathi", "mongolian", "nepali", "norwegian", "pashto",
    "persian", "polish", "portuguese", "punjabi", "romanian", "russian", "scottish gaelic",
    "serbian", "shona", "sign language", "sinhala", "slovak", "slovenian", "somali", "spanish",
    "swahili", "swedish", "tagalog", "tamil", "telugu", "thai", "tigrinya", "turkish", "twi",
    "ukrainian", "urdu", "uzbek", "vietnamese", "welsh", "wolof", "xhosa", "yoruba", "zulu",
})  # fmt: skip
_LANGUAGE_NAME = "|".join(sorted((re.escape(x) for x in NATURAL_LANGUAGES), key=len, reverse=True))
# How CVs state a spoken language's level. A bracket holding one of these after any name is a
# spoken language even when the name is not on the list above ("Luganda (Native)").
SPOKEN_LEVEL = re.compile(
    r"(?i)^(?:native|native speaker|mother tongue|first language|bilingual|fluent|fluency|"
    r"proficient|professional|professional working(?: proficiency)?|full professional(?: proficiency)?|"
    r"working(?: proficiency| knowledge)?|limited working(?: proficiency)?|business(?: level)?|"
    r"conversational|intermediate|upper[- ]intermediate|lower[- ]intermediate|advanced|basic|"
    r"beginner|elementary|good|[abc][12](?:\s*level)?|gcse|a[- ]level)$"
)
# The levels that only ever describe a spoken language. "Excel (Advanced)" and "Python (Proficient)"
# are skills with a level; "Luganda (Native)" can only be a language, list or no list.
SPOKEN_ONLY_LEVEL = re.compile(
    r"(?i)^(?:native|native speaker|mother tongue|first language|bilingual|fluent|conversational|"
    r"[abc][12](?:\s*level)?)$"
)
_LANGUAGE_FIRST = re.compile(
    rf"(?i)^(?P<name>{_LANGUAGE_NAME})\b\s*(?:[(\[]\s*(?P<a>[^)\]]+?)\s*[)\]]|[-–—:]\s*(?P<b>.+)|\s+(?P<c>.+))?$"
)
_LEVEL_FIRST = re.compile(rf"(?i)^(?P<level>.+?)\s+(?:in\s+)?(?P<name>{_LANGUAGE_NAME})$")
_ANY_WITH_LEVEL = re.compile(r"^(?P<name>[A-Za-z][A-Za-z ]{1,24}?)\s*[(\[]\s*(?P<level>[^)\]]+?)\s*[)\]]$")

# What a row's label says the row is. A label naming spoken languages routes each item by the list
# above; one naming interests or a licence is not skills at all, however it is punctuated — under
# "Skills, Activities & Interests", "Interests: running, chess" was two skills.
_LANGUAGE_LABEL = frozenset({"language", "languages", "spoken"})
_OTHER_LABEL = frozenset({
    "interests", "interest", "hobbies", "hobby", "activities", "achievements", "awards",
    "volunteering", "volunteer", "references", "referees", "publications", "sports", "sport",
    "memberships", "membership", "driving", "licence", "license", "nationality", "visa",
    "availability", "notice", "birth", "dob", "extracurricular",
})  # fmt: skip
_SKILL_LABEL = frozenset({
    "skill", "skills", "it", "ict", "software", "technical", "technology", "technologies", "tech",
    "tools", "tooling", "computer", "computing", "programming", "digital", "systems",
    "frameworks", "platforms", "applications", "packages", "competencies", "competences",
    "expertise", "proficiencies",
})  # fmt: skip


def _depth(text: str) -> int:
    """How many brackets are still open at the end of the text."""
    depth = 0
    for ch in text:
        if ch in _OPEN_BRACKETS:
            depth += 1
        elif ch in _CLOSE_BRACKETS:
            depth = max(0, depth - 1)
    return depth


def _compound_slash(text: str, at: int) -> bool:
    """Whether the slash at `at` joins one term rather than separating two.

    "C/C++", "CI/CD", "TCP/IP", "A/B testing", "UI/UX", "PL/SQL": a slash between two short tokens
    with no space around it is part of the name. "HTML/CSS" and "Word / Excel" are two skills.
    """
    left = re.search(r"[^\s,;|/()\[\]{}]*$", text[:at]).group(0)
    right = re.match(r"[^\s,;|/()\[\]{}]*", text[at + 1 :]).group(0)
    return 1 <= len(left) <= 3 and 1 <= len(right) <= 3


def _split_items(text: str) -> list[str]:
    """A list row split into its items, never inside a bracket (1 Dec).

    The split used to ignore brackets, so "Legal Research (Lexis+, Westlaw UK, Practical Law)" came
    out as "Legal Research (Lexis+", "Westlaw UK" and "Practical Law)" — three broken skills on the
    law CV's v13. Separators only count at bracket depth 0.
    """
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    for at, ch in enumerate(text):
        if ch in _OPEN_BRACKETS:
            depth += 1
        elif ch in _CLOSE_BRACKETS:
            depth = max(0, depth - 1)
        elif depth == 0 and (
            ch in _ITEM_SEPARATORS
            or (ch == "/" and not _compound_slash(text, at))
            or (ch == " " and text[at + 1 : at + 2] == " ")  # a run of spaces: a column gap
        ):
            items.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    items.append("".join(buf))
    return [item.strip() for item in items if item.strip()]


def _label(text: str) -> tuple[str | None, str]:
    """`("Software & Languages", "Microsoft Office …")` from a labelled row; `(None, text)` otherwise.

    The colon has to be outside any bracket and near the start: "Excel (pivot tables: advanced)"
    has no label.
    """
    depth = 0
    for at, ch in enumerate(text[:41]):
        if ch in _OPEN_BRACKETS:
            depth += 1
        elif ch in _CLOSE_BRACKETS:
            depth = max(0, depth - 1)
        elif ch == ":" and depth == 0:
            label = text[:at].strip()
            if label and len(label.split()) <= 5:
                return label, text[at + 1 :].strip()
            break
    return None, text


def _label_kind(label: str | None) -> str | None:
    """What a row's label says the row is: languages, other, skills, or None (a skill, or unknown)."""
    if not label:
        return None
    words = set(re.findall(r"[a-z]+", label.lower()))
    if words & _LANGUAGE_LABEL:
        return "languages"
    if words & _OTHER_LABEL:
        return "other"
    if words & _SKILL_LABEL:
        return "skills"
    return None


def _has_separator(text: str) -> bool:
    return len(_split_items(text)) > 1


def _logical_lines(lines: list[str]) -> list[str]:
    """Rows, with the PDF's line wrapping undone (1 Dec).

    A PDF wraps a long skills row onto the next line, and the break lands anywhere: "Companies House
    / Filings" became two skills, and "Legal Research (Lexis+, Westlaw UK, / Practical Law)" split a
    bracket across lines. A line continues the row above when a bracket is still open, when the row
    ended on a separator, or when the row is labelled and this line is not (a CV that labels its
    rows labels all of them). A bullet or a blank line always starts a new row, and a one-per-line
    list — no separators — is never joined.
    """
    rows: list[str] = []
    above = ""  # the physical line above, empty after a blank line
    for line in lines:
        if not line.strip() or _NOISE.match(line):
            above = ""
            continue
        bulleted = bool(BULLET.match(line))
        text = BULLET.sub("", line).strip()
        if rows and above and not bulleted and _continues(rows[-1], above, text):
            rows[-1] = f"{rows[-1]} {text}"
        else:
            rows.append(text)
        above = line.strip()
    return rows


def _continues(row: str, physical_above: str, text: str) -> bool:
    """Whether `text` is the wrapped tail of `row` (see `_logical_lines`)."""
    if _depth(row):
        return True
    label, _ = _label(text)
    if label:
        return False
    if row.rstrip().endswith((",", ";", "&", "/", " and", " or")):
        return True
    if row.rstrip().endswith("."):
        return False
    row_label, body = _label(row)
    if row_label and (not body or _has_separator(body)) and (_has_separator(text) or len(text.split()) <= 3):
        return True
    # An unlabelled row wraps too, but "Python, Go / Docker, Kubernetes" is just as often two rows.
    # Only a line long enough to have hit the page edge is read as wrapped.
    return len(physical_above) >= 75 and _has_separator(row)


def _trim(text: str, chars: str) -> str:
    """`text.strip(chars)`, except a leading dot that starts a name (6 Dec: ".NET" came out "NET")."""
    lead = text.lstrip(chars.replace(".", ""))
    keep = lead[:1] == "." and lead[1:2].isalpha()
    return ("." + lead[1:].strip(chars)) if keep else text.strip(chars)


def _tidy(item: str) -> str:
    """An item without its trailing full stop, a leading "and", or a bracket its pair was cut from."""
    clean = _trim(item, " .:;*")
    clean = re.sub(r"(?i)^(?:and|&)\s+", "", clean)
    opens = sum(clean.count(ch) for ch in _OPEN_BRACKETS)
    closes = sum(clean.count(ch) for ch in _CLOSE_BRACKETS)
    if opens > closes:
        # "Virtual Data Rooms (HighQ" with its closing half lost: keep the skill, drop the stub.
        clean = re.split(r"\s*[(\[{]", clean, maxsplit=1)[0]
    elif closes > opens:
        clean = clean.strip(_CLOSE_BRACKETS)  # "Practical Law)", the other half of the same cut
    return _trim(clean, " .:;")


def _short(term: str) -> bool:
    """A skill, not a sentence: short once its bracketed qualifier is set aside."""
    base = _BRACKETED.sub("", term).strip()
    return bool(base) and len(base) <= MAX_SKILL_CHARS and len(base.split()) <= MAX_SKILL_WORDS and len(term) <= MAX_TERM_CHARS


def _spoken(item: str, *, labelled: bool) -> ParsedLanguage | None:
    """The spoken language an item names, if it names one.

    `labelled` is a row whose label says languages: there a bare "French" is a language. Anywhere
    else it takes a stated level ("English (Native)", "Fluent in Spanish") to move an item out of
    skills — a skills row that happens to say "Latin" is left alone.
    """
    if found := _LANGUAGE_FIRST.match(item):
        level = (found.group("a") or found.group("b") or found.group("c") or "").strip()
        if (level and SPOKEN_LEVEL.match(level)) or (labelled and len(level.split()) <= 3):
            return ParsedLanguage(name=found.group("name"), level=level)
        return None
    if (found := _LEVEL_FIRST.match(item)) and SPOKEN_LEVEL.match(found.group("level").strip()):
        return ParsedLanguage(name=found.group("name"), level=found.group("level").strip())
    if (found := _ANY_WITH_LEVEL.match(item)) and SPOKEN_ONLY_LEVEL.match(found.group("level")):
        return ParsedLanguage(name=found.group("name").strip(), level=found.group("level"))
    return None


def rejoin_items(names: list[str]) -> list[list[int]]:
    """Skill names that were split inside a bracket, put back together (3 Dec): groups of indexes
    into `names`, in order, each group one skill.

    For a list read before `_split_items` kept brackets whole — the law CV's v13 holds "Legal
    Research (Lexis+", "Westlaw UK", "Practical Law)". A name whose bracket is still open takes
    the names after it until the bracket closes. A list that never closes it keeps each name on
    its own: there is nothing to say where the skill ended.
    """
    groups: list[list[int]] = []
    open_group: list[int] | None = None
    joined = ""
    for i, name in enumerate(names):
        if open_group is not None:
            open_group.append(i)
            joined = f"{joined}, {name.strip()}"
            if not _depth(joined):
                groups.append(open_group)
                open_group = None
            continue
        if _depth(name):
            open_group, joined = [i], name.strip()
        else:
            groups.append([i])
    if open_group is not None:
        groups.extend([i] for i in open_group)
    return groups


def tidy_skill(name: str) -> str:
    """A skill name with a bracket its pair was cut from taken off (`_tidy`); a whole one as it is."""
    opens = sum(name.count(ch) for ch in _OPEN_BRACKETS)
    closes = sum(name.count(ch) for ch in _CLOSE_BRACKETS)
    return _tidy(name) if opens != closes else name.strip()


def spoken_language(item: str) -> ParsedLanguage | None:
    """The spoken language a skills-list item names with its level ("English (Native)"), if any."""
    return _spoken(item, labelled=False)


# Labels that say only "these are skills", which every skill on the CV already is: not a group.
_PLAIN_SKILL_LABELS = frozenset({"skills", "skill", "key skills", "core skills", "other skills", "other"})


def _group(label: str | None, kind: str | None) -> str | None:
    """The CV's own category for a labelled row's skills ("AI & agents"), or None (6 Dec)."""
    if not label or kind == "other":
        return None
    clean = label.strip().rstrip(":").strip()
    return clean[:40] if clean and clean.casefold() not in _PLAIN_SKILL_LABELS else None


def _read_skills(lines: list[str], *, labelled_only: bool = False) -> tuple[list[ParsedSkill], list[ParsedLanguage]]:
    """Skills and spoken languages, from however a section lists them.

    One per line, comma-separated, labelled rows, or a mix. A row's label is the CV's own category
    ("Legal & Technical:") and not a skill — except when what follows it is a sentence, where the
    label is the only skill on the row: "Communication: Confident explaining options to customers"
    is the skill Communication (1 Dec — a CV written that way came back with no skills at all).

    `labelled_only` is for a catch-all section ("Additional Information"), where an unlabelled line
    is a sentence about the person and only a "Skills:" / "IT:" / "Languages:" row is a list.

    6 Dec: the label is kept as each skill's `group` (it was thrown away), so the editor and the
    export can lay the skills out under the person's own headings.
    """
    skills: list[ParsedSkill] = []
    spoken: list[ParsedLanguage] = []
    for row in _logical_lines(lines):
        label, body = _label(row)
        kind = _label_kind(label)
        if kind == "other" or (labelled_only and kind not in ("skills", "languages")):
            continue
        kept: list[str] = []
        prose = False
        for item in _split_items(body):
            clean = _tidy(item)
            if not clean:
                continue
            if language := _spoken(clean, labelled=kind == "languages"):
                spoken.append(language)
            elif _short(clean):
                kept.append(clean)
            else:
                prose = True
        if not kept and prose and label and kind is None and _short(label):
            skills.append(ParsedSkill(name=label))  # the label is the skill here, not its group
            continue
        group = _group(label, kind)
        skills.extend(ParsedSkill(name=name, group=group) for name in kept)
    return skills, spoken


def _unique(skills: list[ParsedSkill]) -> list[ParsedSkill]:
    seen: set[str] = set()
    out: list[ParsedSkill] = []
    for skill in skills:
        if skill.name.casefold() not in seen:
            seen.add(skill.name.casefold())
            out.append(skill)
    return out


def _languages(lines: list[str]) -> list[ParsedLanguage]:
    """Spoken languages. "German (fluent)", "German — fluent" and "English (Native), French (B2)"
    all arrive here."""
    out: list[ParsedLanguage] = []
    for row in _logical_lines(lines):
        _, body = _label(row)
        for item in _split_items(body):
            text = _tidy(item)
            if not text:
                continue
            if language := _spoken(text, labelled=True):
                out.append(language)
                continue
            # A language this module has no list entry for is still a language under this heading.
            found = re.match(r"(?i)^([a-z\s]+?)\s*[(—–:-]\s*([a-z\s\d()]+?)\)?\s*$", text)
            if found:
                out.append(ParsedLanguage(name=found.group(1).strip(), level=found.group(2).strip()))
            elif len(text.split()) == 1:
                out.append(ParsedLanguage(name=text, level=""))
    return out


def _languages_section(lines: list[str]) -> tuple[list[ParsedSkill], list[ParsedLanguage]]:
    """A "Languages" section, which a CS CV uses for programming languages (1 Dec).

    A row naming no spoken language and no level ("Python, Java, Go") is skills; anything else is
    read as spoken languages, so an unlisted language ("Luganda") under this heading is still kept.
    """
    skills: list[ParsedSkill] = []
    spoken: list[ParsedLanguage] = []
    for row in _logical_lines(lines):
        label, body = _label(row)
        items = [_tidy(item) for item in _split_items(body)]
        items = [item for item in items if item]
        spoken_like = any(_LANGUAGE_FIRST.match(item) or _spoken(item, labelled=False) for item in items)
        if len(items) > 1 and not spoken_like:
            # Under a "Languages" heading these are programming languages: that is their group.
            group = _group(label, None) or "Languages"
            skills.extend(ParsedSkill(name=item, group=group) for item in items if _short(item))
            continue
        spoken.extend(_languages([row]))
    return skills, spoken


def _unique_languages(languages: list[ParsedLanguage]) -> list[ParsedLanguage]:
    seen: set[str] = set()
    out: list[ParsedLanguage] = []
    for language in languages:
        if language.name.casefold() not in seen:
            seen.add(language.name.casefold())
            out.append(language)
    return out


def _mentions_skills(lines: list[str]) -> bool:
    """Whether the CV has a skills heading or a "Skills:" row anywhere — i.e. lists skills."""
    for line in lines:
        if BULLET.match(line) is None and _heading(line) == "skills":
            return True
        label, body = _label(BULLET.sub("", line).strip())
        if label and body and _label_kind(label) == "skills":
            return True
    return False


def extract(text: str) -> Extraction:
    """Read a CV, or decline and say why.

    Declining is the important half. Every condition below is a case where carrying on would
    produce a confident, wrong CV — which is worse than the model call it costs to avoid, both
    for the person reviewing it and for every search built on it afterwards.
    """
    lines = text.splitlines()
    preamble, sections = _sections(lines)

    has_content = {k: any(line.strip() for line in v) for k, v in sections.items()}
    if not any(has_content.get(k) for k in ("experience", "projects", "education")):
        return Extraction(decline="no experience, projects or education heading")

    ambiguous: list[str] = []
    experience = _entries(sections.get("experience", []), ambiguous)
    projects = _entries(sections.get("projects", []), ambiguous, project=True, dateless=True)
    education = _education(sections.get("education", []), ambiguous)

    # A section with content that yielded nothing datable is the signature of a layout this
    # cannot read — most often two columns interleaved by the PDF extractor. Handing over a CV
    # with its Experience section silently missing is exactly the confident-and-wrong case.
    for name, parsed in (("experience", experience), ("projects", projects), ("education", education)):
        if has_content.get(name) and not parsed:
            return Extraction(decline=f"{name} section had content but no datable entries")

    if not (experience or projects or education):
        return Extraction(decline="no entries found")

    # A degree and the institution that awarded it are the two facts education exists to carry,
    # and a header that didn't split leaves both holding the same text. Unlike an ambiguous job
    # title — one line a person can fix — this is the whole entry being wrong, and it is the
    # signature of a layout that writes the institution and the degree on separate lines with
    # the dates right-aligned onto the first. That one goes to the model.
    if any(entry.degree == entry.institution for entry in education):
        return Extraction(decline="an education entry's degree and institution could not be told apart")

    name, location, headline, links = _person(preamble)
    if not name:
        return Extraction(decline="no name found above the first heading")

    skills, languages = _skills_and_languages(lines, preamble, sections)
    # (1 Dec) A CV that lists skills and came back with none is the confident-and-wrong case: the
    # local account's v10–v12 imported with zero skills, nothing flagged it, and the onboarding
    # profile step failed on it for days. Skills under a heading this didn't recognise, or written
    # as sentences it can't cut into terms, go to the model rather than silently to nothing.
    if not skills and _mentions_skills(lines):
        return Extraction(decline="the CV lists skills but none could be read")

    summary = " ".join(line.strip() for line in sections.get("summary", []) if line.strip())
    return Extraction(
        cv=ParsedCv(
            name=name,
            headline=headline,
            location=location,
            links=links,
            summary=summary or None,
            experience=experience,
            projects=projects,
            education=education,
            skills=skills,
            languages=languages,
        ),
        ambiguous=ambiguous,
    )


def _skills_and_languages(
    lines: list[str], preamble: list[str], sections: dict[str, list[str]]
) -> tuple[list[ParsedSkill], list[ParsedLanguage]]:
    """Every skill and spoken language the CV lists, wherever it lists them (1 Dec).

    The Skills section first; then labelled rows in the catch-all sections ("Additional
    Information", "Interests") — "IT: Word, Excel" sits there on many UK CVs; and only when all of
    that found nothing, a "Skills:" row anywhere at all, since a skills heading this module missed
    leaves its rows in whichever section came before it.
    """
    skills, spoken = _read_skills(sections.get("skills", []))
    listed_skills, listed_spoken = _languages_section(sections.get("languages", []))
    skills += listed_skills
    for name in ("additional", "interests"):
        found, found_spoken = _read_skills(sections.get(name, []), labelled_only=True)
        skills += found
        spoken += found_spoken
    if not skills:
        everywhere = [preamble, *(body for name, body in sections.items() if name not in ("additional", "interests"))]
        for body in everywhere:
            rows = [row for row in _logical_lines(body) if _label_kind(_label(row)[0]) == "skills"]
            skills += _read_skills(rows, labelled_only=True)[0]
    return _unique(skills)[:MAX_SKILLS], _unique_languages([*listed_spoken, *spoken])
