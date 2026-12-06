"""The cover letter adapted from the person's own (6 Dec).

Letters written from the CV alone were honest and read like nobody: every rule in the letter
prompts is about what a letter may not say, and none of them can give it a voice. A person who
saves a master cover letter (`services.master_letter`) gets every pack's letter adapted from it
instead — their voice, rhythm, structure and story kept, the old company and role taken out, this
job's words and the one or two CV lines that best answer it brought in — in ONE `letter.adapt`
call, so it reads as one letter rather than four paragraphs in four voices.

"Voice + reusable story": what their own letter says about them counts as backed, like a CV line.
The guard reads the letter against a CV with their paragraphs added as lines `ml-01`… (`guard_cv`),
so a paragraph citing `ml-02` is held to what `ml-02` says, numbers included. Beyond the guards
every letter gets, one more: a name from their letter that this job, its company and their CV
never mention is the company it was written for, left over (`leftover_names`).

A letter that fails the checks is written once more, told why. One that fails twice returns None,
and `nodes.tailor.write_letter` writes the letter the ordinary way — never a worse letter in their
name, and never no letter.
"""

import re
from dataclasses import dataclass

import logfire
from sqlalchemy.orm import Session

from ..config import wera
from ..domain.guard import check_cited
from ..domain.vocab import cv_line_index, master_cv_text, normalise_text
from ..errors import ApiError
from ..llm.demo import PackInput, words
from ..llm.gateway import structured
from ..llm.prompts import cv_text, untrusted
from ..schemas.cv import MasterCV, Role
from ..schemas.letter import MasterLetter
from ..schemas.llm_outputs import LetterAdaptOutput
from ..schemas.pack import Cited, CoverLetter, LetterSection, Paragraph, TailoredCV, Violation
from .guard import claim_violations
from .letter_plan import Quote, SectionPlan, keywords_text, plan, section_plans
from .tailor import (
    TARGET_MAX_WORDS,
    TARGET_MIN_WORDS,
    LetterStats,
    _assemble,
    _employer_words,
    _letter_note,
    _what_they_want,
    invented_quotes,
    job_block,
    mask,
    stated_preference,
    unmask,
)

# Two calls at most, as for any letter (`tailor.MAX_LETTER_ATTEMPTS`): the first, and one told why
# it failed. After that the ordinary letter is cheaper than a third try at this one.
MAX_ATTEMPTS = 2
# The id of the "role" their letter's paragraphs sit under in `guard_cv`. Never saved anywhere.
LETTER_ROLE_ID = "master-letter"


def guard_cv(cv: MasterCV, master: MasterLetter) -> MasterCV:
    """The CV the guard reads an adapted letter against: theirs, with their letter's paragraphs as
    one more set of lines, `ml-*`. Only for letters, and only in memory: `cv_line_index` then
    resolves an `ml-*` citation, `Cites` keeps one, and `invented_quotes` and the institution check
    accept what their own letter says. The CV itself is never changed."""
    letter = Role(
        id=LETTER_ROLE_ID, title="Cover letter", org="your own letter", start="", end="", bullets=list(master.paragraphs)
    )
    return cv.model_copy(update={"projects": [*cv.projects, letter]})


def master_text(master: MasterLetter) -> str:
    return "\n\n".join(p.text for p in master.paragraphs)


def letter_text(master: MasterLetter) -> str:
    """Their letter as the prompt reads it: each paragraph under its id, to cite."""
    return "\n\n".join(f"[{p.id}] {p.text}" for p in master.paragraphs)


# ---------------------------------------------------------------------------
# Names left over from the letter it was written for.

# Capitalised words that are never a company's: the first person, honorifics, the calendar, and
# what any letter calls the documents and places it mentions in passing.
_NOT_NAMES = frozenset(
    {
        "i", "i'm", "i've", "i'd", "i'll", "i’m", "i’ve", "i’d", "i’ll",
        "mr", "mrs", "ms", "miss", "dr", "prof", "sir", "madam",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
        "november", "december",
        "cv", "cvs", "resume", "résumé", "covid", "covid-19", "internet", "uk", "us", "usa", "eu", "ok",
    }
)  # fmt: skip
_JOINERS = frozenset({"of", "and", "&", "for", "the", "de", "du", "la", "le", "der", "des", "von", "van"})
# Where a capital letter is the sentence's rather than a name's: after a full stop, a colon or a
# dash, at a line break, and inside an opening quotation mark.
_SENTENCE = re.compile(r"(?<=[.!?…:;])[\"”’)]*\s+|\s+[—–-]\s+|\n+|[\"“]")
_TOKEN = re.compile(r"[\w][\w'’&.-]*[\w]|[\w]")


def _name(tokens: list[str]) -> str:
    """A run of tokens as a name: no joiner or "The" at either end, no possessive."""
    while tokens and (tokens[0].casefold() in _JOINERS):
        tokens = tokens[1:]
    while tokens and tokens[-1].casefold() in _JOINERS:
        tokens = tokens[:-1]
    if not tokens:
        return ""
    tokens = [*tokens[:-1], re.sub(r"['’]s$", "", tokens[-1])]
    return " ".join(tokens).strip(".-")


def names_in(text: str) -> list[str]:
    """The capitalised names in a text: runs of capitalised words (joined by "of", "&"…), and
    acronyms. A sentence's first word is left out, being capitalised for the sentence — unless the
    run goes on past it ("Acme Analytics hired me" still gives "Analytics"; "When I joined Acme"
    gives "Acme")."""
    out: list[str] = []
    sentences = [s for line in text.split("\n") for s in _SENTENCE.split(normalise_text(line))]
    for sentence in sentences:
        tokens = _TOKEN.findall(sentence)
        run: list[str] = []

        def close(run: list[str] = run) -> None:
            if (name := _name(run)) and name.casefold() not in _NOT_NAMES:
                out.append(name)
            run.clear()

        for i, token in enumerate(tokens):
            capital = token[:1].isupper()
            if token.casefold() in _NOT_NAMES and capital:
                close()
            elif capital and i > 0:
                run.append(token)
                if re.search(r"['’]s$", token):
                    close()  # "Acme's team": the possessive ends the name
            elif run and token.casefold() in _JOINERS:
                run.append(token)
            else:
                close()
        close()
    return list(dict.fromkeys(out))


def _says(text: str, name: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I) is not None


def leftover_names(written: str, master: MasterLetter, known: str) -> list[str]:
    """Names from their letter that this letter still says, and that nothing it is now for —
    the job, its company, the company brief, their CV — mentions: the company, product, people or
    role the letter was first written to. A name of several words passes when each of its words is
    known, so "Data Science" is not refused for a CV that says "data science" in a sentence."""
    flat = normalise_text(known)
    out: list[str] = []
    for name in names_in(master_text(master)):
        if not _says(written, name) or _says(flat, name):
            continue
        parts = [w for w in re.split(r"[\s-]+", name) if w and w.casefold() not in _JOINERS]
        if len(parts) > 1 and all(_says(flat, w) for w in parts):
            continue
        out.append(name)
    return out


def known_text(inp: PackInput) -> str:
    """Everything this letter may name: the CV, the job and its post, and the company brief."""
    brief = inp.brief
    parts = [
        master_cv_text(inp.cv),
        inp.job.title,
        inp.job.company,
        inp.job.description_md or "",
        inp.job.location.raw,
        inp.job.location.city or "",
    ]
    if brief:
        parts += [brief.company, *(f"{i.text} {i.quote}" for i in brief.items), brief.site.text if brief.site else ""]
    return "\n".join(p for p in parts if p)


# ---------------------------------------------------------------------------
# The checks.


def violations(
    session: Session, inp: PackInput, master: MasterLetter, gcv: MasterCV, paragraphs: list[Paragraph], quotes: list[str]
) -> list[Violation]:
    """Every letter's guard, with their own letter as backing, plus the leftover check.

    As `tailor._paragraph_violations`: the employer's words are masked first, so a number in a
    quoted sentence never reads as the applicant's; each paragraph is held to exactly the ids it
    cites (`ml-*` among them); one `guard.claims` call over all of them. Filler and a stated
    working preference pass where their own letter says them — it is their voice, not a template's.
    The close (the last paragraph) may cite nothing, as in every letter.
    """
    post = inp.job.description_md or ""
    site = inp.brief.site.text if inp.brief and inp.brief.site else ""
    own = normalise_text(master_text(master)).casefold()
    known = known_text(inp)
    items: list[tuple[str, Cited]] = []
    masks: dict[str, dict[str, str]] = {}
    for i, para in enumerate(paragraphs):
        location = f"p{i}"
        text, masks[location] = mask(para.text, _employer_words(inp, para.text, quotes))
        items.append((location, Cited(text=text, source_ids=para.source_ids)))
    terms = [k.term for k in inp.evidence.keywords]
    found = [
        *check_cited(items, gcv, terms, unsourced_ok={f"p{len(paragraphs) - 1}"}, names=True).violations,
        *claim_violations(session, items, gcv),
    ]
    phrases = [p.strip().lower() for p in wera().letter_banned_phrases if p.strip() and p.strip().lower() not in own]
    for i, para in enumerate(paragraphs):
        location = f"p{i}"
        found += [
            Violation(location=location, rule="filler", detail=f'"{h}" reads like a template')
            for h in phrases
            if h in para.text.lower()
        ]
        found += [
            Violation(location=location, rule="quotes", detail=f'"{q}" is in quotation marks, and the post doesn\'t say it')
            for q in invented_quotes(para.text, post, site, gcv)
        ]
        said = stated_preference(para.text, inp.profile)
        if said is not None and normalise_text(said).casefold() not in own:
            found.append(
                Violation(location=location, rule="claims", detail=f'"{said}" is a preference your profile doesn\'t state')
            )
        found += [
            Violation(location=location, rule="leftover", detail=f'leftover from the letter it was written for: "{name}"')
            for name in leftover_names(para.text, master, known)
        ]
    for v in found:
        v.detail = unmask(v.detail, masks.get(v.location or "", {}))
    return found


def _number(location: str | None) -> str:
    """`p1` as "2", as the person and the model count paragraphs."""
    found = re.fullmatch(r"p(\d+)", location or "")
    return str(int(found.group(1)) + 1) if found else "?"


def _feedback(paragraphs: list[Paragraph], found: list[Violation], total: int) -> str:
    """What the second call is told: its own letter, what failed in it and where, and its length
    when that was off. In its own words, as `tailor._rewrite_feedback` does for one paragraph."""
    parts: list[str] = []
    if found:
        reasons = "; ".join(dict.fromkeys(f"paragraph {_number(v.location)}: {v.detail}" for v in found))
        parts.append(
            f"WERA's checks failed your last version because: {reasons}. Write it again, still in their "
            "voice. Keep what was right; take out any name left over from the company their letter was "
            "written to; for anything else that failed, say only what their letter or the CV lines you "
            "cite say, or leave it out."
        )
    if not TARGET_MIN_WORDS <= total <= TARGET_MAX_WORDS:
        parts.append(
            f"It came to {total} words; it needs {TARGET_MIN_WORDS}–{TARGET_MAX_WORDS}. "
            + (
                "Tighten it: keep their best sentences and the evidence, drop what repeats."
                if total > TARGET_MAX_WORDS
                else "Keep more of their own letter, or bring in the second CV line — never padding."
            )
        )
    previous = "\n\n".join(p.text for p in paragraphs)
    parts.append(f"Your last version:\n{previous}")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Writing it.


@dataclass(frozen=True)
class _Slot(SectionPlan):
    """A paragraph's place, for `tailor._assemble`, which reads only `location` and `quotes`. An
    adapted letter keeps their paragraphs, 3 to 5 of them, so its places are `p0`…`p4` rather than
    the four sections'."""

    index: int = 0

    @property
    def location(self) -> str:
        return f"p{self.index}"


def _section(i: int, n: int) -> LetterSection:
    """What each of their paragraphs is doing, near enough, for the review screen: the first opens,
    the last closes, the second makes the case and any others say why this company."""
    if i == 0:
        return "opening_hook"
    if i == n - 1:
        return "call_to_action_and_close"
    return "core_value_proposition" if i == 1 else "strategic_alignment_and_culture"


def _unique_quotes(plans: list[SectionPlan]) -> list[Quote]:
    seen: set[str] = set()
    return [q for p in plans for q in p.quotes if not (q.text in seen or seen.add(q.text))]


def adapt_letter(
    session: Session, inp: PackInput, master: MasterLetter, doc: TailoredCV | None = None
) -> tuple[CoverLetter | None, LetterStats]:
    """The adapted letter and what it took, or None and what it took when it failed twice."""
    stats = LetterStats(mode="master")
    cv, job = inp.cv, inp.job
    post = job.description_md or ""
    gcv = guard_cv(cv, master)
    # The plan the paragraph mode writes from, for two of its parts: the employer's words, verified
    # against the post or the company's site already, and the CV lines that best answer the post —
    # the proof's, then the company paragraph's.
    plans = section_plans(
        cv, doc or inp.doc, inp.evidence, post=post, company=job.company, analysis=inp.analysis, brief=inp.brief
    )
    quotes = _unique_quotes(plans)
    lines = cv_line_index(cv)
    shortlist = [i for i in dict.fromkeys([*plans[1].line_ids, *plans[2].line_ids]) if i in lines]
    quoted = "\n".join(f'- {q.label}: "{q.text}"' for q in quotes)
    variables = {
        "master": letter_text(master),
        "cv": cv_text(cv),
        "job": job_block(inp),
        "lines": "\n".join(f"[{i}] {lines[i]['text']}" for i in shortlist) or "(none: use the CV above)",
        "quotes": untrusted("the employer's words", quoted)
        if quoted
        else "(none: say nothing about the company beyond its name)",
        # Planned against their letter too: a keyword it backs is theirs to use, cited to it.
        "keywords": keywords_text(plan(inp.evidence, gcv)),
        "wants": _what_they_want(inp),
    }
    feedback: str | None = None
    clean: list[Paragraph] | None = None  # a first letter that passed and was only off on length

    for attempt in range(MAX_ATTEMPTS):
        stats.calls += 1
        try:
            out = structured(
                session,
                "letter.adapt",
                LetterAdaptOutput,
                {**variables, "note": _letter_note(inp.note, feedback)},
                context={"cv": gcv, "master": master},
                demo_input=inp,
            )
        except ApiError as exc:
            stats.failed_calls += 1
            logfire.warn("Letter for {job_id} from the master letter failed: {code}", job_id=job.id, code=exc.code)
            break
        n = len(out.paragraphs)
        paragraphs = [
            Paragraph(
                text=" ".join(p.text.split()), source_ids=list(dict.fromkeys(p.source_ids)), section=_section(i, n), theme=None
            )
            for i, p in enumerate(out.paragraphs)
        ]
        total = sum(words(p.text) for p in paragraphs)
        if attempt == 0:
            stats.written_words = total
        found = violations(session, inp, master, gcv, paragraphs, [q.text for q in quotes])
        sized = TARGET_MIN_WORDS <= total <= TARGET_MAX_WORDS
        if not found and (sized or attempt == MAX_ATTEMPTS - 1):
            return _assembled(inp, paragraphs, quotes, repaired=attempt > 0), stats
        if not found:
            clean = paragraphs
        for rule in {v.rule for v in found} or {"length"}:
            stats.failed_on[rule] = stats.failed_on.get(rule, 0) + 1
        feedback = _feedback(paragraphs, found, total)
        if attempt < MAX_ATTEMPTS - 1:
            stats.regenerated += 1
        logfire.info(
            "Letter for {job_id} from the master letter: {count} problem(s), {words} words; {next}",
            job_id=job.id,
            count=len(found),
            words=total,
            next="asking again" if attempt < MAX_ATTEMPTS - 1 else "falling back",
        )

    if clean is not None:
        return _assembled(inp, clean, quotes, repaired=True), stats
    return None, stats


def _assembled(inp: PackInput, paragraphs: list[Paragraph], quotes: list[Quote], *, repaired: bool) -> CoverLetter:
    """The letter, with the greeting and sign-off every letter has (`tailor._assemble`, LTR-05)."""
    budget = (0, 0)
    slots = [
        _Slot(_section(i, len(paragraphs)), (), tuple(quotes) if i == 0 else (), (), (), budget, index=i)
        for i in range(len(paragraphs))
    ]
    written: dict[str, Paragraph | None] = {s.location: p for s, p in zip(slots, paragraphs, strict=True)}
    made = _assemble(inp, list(slots), written, {}, repaired=repaired)
    return made.model_copy(update={"from_master": True})


def adapt(session: Session, inp: PackInput, master: MasterLetter) -> CoverLetter | None:
    """The letter adapted from their master letter, or None to write it the ordinary way."""
    return adapt_letter(session, inp, master)[0]


def from_master(session: Session, inp: PackInput, doc: TailoredCV | None = None) -> tuple[CoverLetter, LetterStats] | None:
    """`write_letter`'s first try, when the account has a master letter: the adapted letter and what
    it took, or None (no master letter, or one that failed twice) to go on to the configured mode."""
    from ..services import master_letter

    master = master_letter.load(session)
    if master is None or not master.paragraphs:
        return None
    with logfire.span("letter master", job_id=inp.job.id) as span:
        made, stats = adapt_letter(session, inp, master, doc)
        span.set_attributes({f"letter.{k}": v for k, v in stats.__dict__.items() if isinstance(v, int)})
        span.set_attribute("letter.adapted", made is not None)
        if made is None:
            logfire.info(
                "Letter for {job_id}: the master letter's adaptation failed twice; writing it from the CV", job_id=inp.job.id
            )
            return None
        span.set_attribute("letter.words", made.word_count)
    return made, stats
