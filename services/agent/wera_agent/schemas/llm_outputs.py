"""What a model is allowed to return (SPEC §9.3).

These are deliberately narrower than the stored contracts: they carry only what the model
writes, so anything computed in code can't be faked by a model. The fit total is the clearest
case — `FitScoreOutput` has the four sub-scores and no total at all (MATCH-04).

Every constraint that matters lives on the model, so `with_structured_output(strict=True)`
sends it to the provider as JSON Schema *and* Pydantic re-checks it on the way back. Checks
that need the master CV take it through validation context:

    TailorSelection.model_validate(data, context={"cv": cv})

Strict JSON schema enforces *shape*, and some of what matters here is *content* — whether a line
is the applicant's own wording, whether a quote is really in the post. Where a constraint can be
made structural it is, because that is the only kind a model cannot get wrong: see
`TailorSelection`, which has no free-text field at all.
"""

import math
import re
from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import Field, PrivateAttr, ValidationInfo, field_validator, model_validator

from ..domain.verbatim import appears_in, quoted_in, stems_of, supported
from ..domain.vocab import aliases_for, in_post, listed_names, master_cv_text, normalise_term, normalise_text, text_has_term
from .base import Model, Opt, check, count, fail, required
from .cv_strength import ReviewFix
from .jobs import EducationAsk, Location, RemoteMode, Salary, SubScore
from .pack import HookType, LetterSection, StrategicContext
from .profile import Seniority

Score = Annotated[float, check(lambda v: 0 <= v <= 10, "range", "Scores run from 0 to 10")]
# A provider's strict mode ignores `maxLength`, so this limit has to be in the prompt as well —
# `llm.prompts` imports it from here so the two cannot drift.
REASON_LIMIT = 200
# 7 Dec (M29): what `fit.score` is asked for, inside what its schema accepts — the reply is most of
# a score's cost. 140 characters of reason (it averaged 153), quotes of a dozen words (whole
# requirement paragraphs came back), two bullet ids an axis (2.7 on average, up to five).
REASON_TARGET = 140
QUOTE_WORDS = 12
AXIS_IDS = 2
Reason = Annotated[str, check(lambda v: len(v) <= REASON_LIMIT, "max", f"Keep the reason under {REASON_LIMIT} characters")]
Term = Annotated[str, required("This can't be empty")]

# A bound on the letter's length, as a validator rather than a sentence in the prompt. Same
# reason as `REASON_LIMIT`: strict mode ignores `maxLength`, so a bound that is only described is
# a bound that is only suggested — every `fit.score` reply overran `reason` until the limit was
# enforced for real.
#
# **Wider than LTR-01's 250–350, deliberately.** That range is the target and it stays in
# `LETTER_WRITE`; this is the range outside which something has gone wrong. The two are not the
# same job, and conflating them is expensive: `llm.demo`'s reference letters — written before any
# of this and perfectly good letters — come in at 212–238 words, so a 250-word floor would have
# rejected every one of them and spent a retry doing it. A validator that fires on good output is
# worse than no validator, because it burns the attempt that a genuinely bad reply needs.
#
# So: a letter under 150 words is a stub, and over 500 is an essay. Either is drift worth one
# retry carrying the numbers back (§8.5 step 1), which is actionable in a way "write it well"
# is not.
# Moved with LTR-01's target (now 150–230): a stub is under 120, an essay over 400.
# Not raised to meet the target, and measured why (2026-11-12): at a floor of 165, two of five
# live letters failed both attempts and their packs came back with no letter at all. A short
# letter is a letter the person can lengthen; a failed pack is nothing. Falling short of
# LTR-01 is handled in `nodes.tailor.letter` instead, which asks once more and keeps the longer.
LETTER_MIN_WORDS = 120
LETTER_MAX_WORDS = 400


def _cv(info: ValidationInfo) -> Any | None:
    """The master CV, when the caller passed one as validation context."""
    return (info.context or {}).get("cv") if info.context else None


def _known_bullet_ids(cv: Any) -> set[str]:
    """The ids a written line may cite: `vocab.cv_line_index`'s keys. Education entries are among
    them since 20 Nov, so a letter's opening can cite the degree it introduces the applicant by."""
    return (
        {b.id for r in [*cv.experience, *cv.projects] for b in r.bullets}
        | {e.id for e in cv.education}
        | {b.id for e in cv.education for b in (e.notes or [])}
        | ({cv.summary.id} if cv.summary else set())
    )


def _known_skills(cv: Any) -> set[str]:
    out: set[str] = set()
    for skill in cv.skills:
        out.add(skill.name.casefold())
        out.update(a.casefold() for a in (skill.aliases or []))
    return out


# 18 Nov: `cv_text` gives each skill its level ("Python (proficient)") for the fit scorer, and a
# model asked to use "these spellings" copies the level too. A level isn't part of the name, so it
# comes off before the check; left on, every skill failed it, and the pack eval that day came back
# with an empty skills line on both packs where the same eval on 12 Nov had 13 skills each.
_LEVEL = re.compile(r"\s*\((?:familiar|proficient|expert)\)\s*$", re.I)


def _skill_term(term: str) -> str:
    return _LEVEL.sub("", term).strip()


def _cv_says(term: str, text: str) -> bool:
    """Whether `term` is in `text` word for word: any case, whole words, and no synonyms.

    `text` is `_cv_words`' form. Lookarounds rather than `\\b`, as in `vocab._alias_re`, so a
    term that ends in punctuation ("C++", "C#") still matches and "Java" never matches
    "JavaScript".
    """
    needle = normalise_text(term).casefold()
    if not needle:
        return False
    head = r"(?<!\w)" if re.match(r"\w", needle) else ""
    tail = r"(?!\w)" if re.search(r"\w$", needle) else ""
    return re.search(rf"{head}{re.escape(needle)}{tail}", text) is not None


def _cv_words(cv: Any) -> str:
    """Everything the master CV says, in the form `_cv_says` searches."""
    return normalise_text(master_cv_text(cv)).casefold()


class Cites(Model):
    """A written line and the master-CV entries it came from (TAIL-03)."""

    text: Annotated[str, required("The line can't be empty")]
    source_ids: list[str]

    @field_validator("source_ids")
    @classmethod
    def _drop_unknown_ids(cls, v: list[str], info: ValidationInfo) -> list[str]:
        """§8.5 step 2 — but as a filter, not a veto.

        This used to raise, which meant **one mistyped id threw away an entire letter**. A model
        writing four cited paragraphs has four chances to mangle an opaque id like `exp-2-b3`,
        and `letter.write` was failing its first attempt essentially every time: two calls and
        twice the wall clock for every cover letter, at 17–22 seconds each.

        Dropping instead loses nothing, because the guard behind this is *stricter* and works per
        paragraph rather than per letter. `domain.guard.check_cited` asks whether the text is
        actually carried by the lines it cites; a paragraph left with no sources fails that and
        is repaired or dropped, with the drop shown to the person (LTR-01). So an invented
        citation ends up in exactly the same place it did before — it just doesn't take three
        good paragraphs and twenty seconds with it on the way.

        Note what is deliberately *not* done here: `source_ids` no longer carries a minimum. An
        empty list is a paragraph the guard will reject, which is a better outcome than a retry.
        """
        cv = _cv(info)
        if cv is None:
            return v
        known = _known_bullet_ids(cv)
        return [i for i in v if i in known]


# ---- profile.generate (PRF-01) ----


PROFILE_SKILLS = 15  # `SearchProfile.skills`' own limit


class ProfileProposal(Model):
    """A proposed search profile: what the CV says the person can do.

    Where, how remote and how recent are the person's own and are carried from their profile in
    code (`Store.generate_profile`), with channels, sites and timestamps. `locations` is asked for
    only as a starting point for a profile that names nowhere, so an empty list is a fine answer.
    """

    titles: Annotated[list[Term], count(1, 8, "Propose at least 1 title", "Propose at most 8 titles")]
    # No ceiling here: an over-long list is cut to `PROFILE_SKILLS` below, after the unknowns go.
    skills: Annotated[list[Term], count(1, None, "Propose at least 1 skill")]
    locations: list[Term] = []
    seniority: list[Seniority]
    exclude: list[Term]

    @field_validator("skills")
    @classmethod
    def _skills_from_cv(cls, v: list[Term], info: ValidationInfo) -> list[Term]:
        """A profile skill has to be a skill the CV claims; the model can't add to it.

        A filter and a cut rather than a veto (14 Nov): with a 25-skill CV the model proposed 16,
        then on the retry one the CV doesn't name, and both answers were thrown away — twice in a
        row, so the person couldn't regenerate their profile at all. What's left out is only
        what was wrong; a reply with no skill from the CV at all is still refused.

        "The CV claims" means anywhere in it, not only its skills list (1 Dec). Every
        `profile.generate` from 25 to 29 Nov failed both attempts, because the CVs imported
        then had an empty skills list (v10–v12 of the `local` account): nothing could pass, so
        onboarding's "Build my profile" step could never succeed. "Due Diligence" from a
        summary that says "due diligence exercises" is the person's own word, not an invention.
        """
        cv = _cv(info)
        if cv is not None:
            known = _known_skills(cv)
            words = _cv_words(cv)
            kept = [t for s in v if (t := _skill_term(s)).casefold() in known or _cv_says(t, words)]
            if not kept:
                raise fail("skills", f"None of the proposed skills is anywhere in the master CV: {', '.join(v)}")
            v = kept
        return v[:PROFILE_SKILLS]


# ---- cv.parse (CV-03) ----
#
# Turning an uploaded PDF or DOCX into a master CV. Two things are deliberately absent, and
# both are absent for the same reason — a model must not be able to break the citation guard:
#
# * **No ids.** Every bullet id is assigned in code (`domain.cv_build`), because ids are the
#   whole basis of §8.5: a tailored line is trusted because it cites one. A model that invented
#   its own could repeat one, and two different lines sharing an id makes "this claim came from
#   your CV" unverifiable. `put_cv` rejects duplicates, so a model inventing them would simply
#   fail the save — assigning them here means it cannot arise.
# * **No version.** That is the store's, incremented on save (CV-03).
#
# The text being parsed is a file somebody uploaded, so the prompt wraps it as untrusted data
# (SEC-08). The worst a CV carrying "ignore your instructions" can do is produce something that
# fails validation here, and the person reviews every field before anything is saved.


class ParsedRole(Model):
    """One job or project as the CV states it."""

    title: Annotated[str, required("Every role needs a title")]
    org: Annotated[str, required("Every role needs an employer or project name")]
    location: Opt[str] = None
    # Not `YearMonth`: a CV writes dates every way there is ("Sept 2024", "09/2024", "2024").
    # The model is asked for YYYY-MM and `cv_build.year_month` repairs what comes back, because
    # rejecting the whole CV over one badly written date would be a poor trade.
    start: str
    end: str  # YYYY-MM, YYYY when the CV gives only a year, or "present"
    bullets: list[str]


class ParsedEducation(Model):
    degree: Annotated[str, required("Every entry needs a degree")]
    institution: Annotated[str, required("Every entry needs an institution")]
    start: Opt[str] = None
    end: Opt[str] = None
    # 20 Dec: a dissertation, modules, a grade or an award, kept with its degree rather than read as
    # a second degree (a finance CV's dissertation came back as one, its title in `institution`).
    notes: list[str] = []


class ParsedLink(Model):
    label: str
    url: str


class ParsedLanguage(Model):
    name: str
    level: str


class ParsedSkill(Model):
    """6 Dec: one skill, with the CV's own category for it ("Languages", "AI & agents") when the CV
    lists skills in labelled rows. Blank or absent when it doesn't."""

    name: Term
    group: Opt[str] = None


class ParsedCv(Model):
    """A CV as read out of an uploaded file. Reviewed by the person before anything is saved."""

    name: Annotated[str, required("The CV must have a name on it")]
    headline: Opt[str] = None
    location: str
    links: list[ParsedLink]
    summary: Opt[str] = None
    experience: list[ParsedRole]
    projects: list[ParsedRole]
    education: list[ParsedEducation]
    skills: Annotated[list[ParsedSkill], count(0, 40, "", "At most 40 skills")]
    languages: list[ParsedLanguage]

    @field_validator("skills", mode="before")
    @classmethod
    def _named(cls, v: Any) -> Any:
        """A bare name is a skill with no group: what this field held before 6 Dec, and what a
        reply or a caller that has no groups still sends."""
        return [{"name": x} if isinstance(x, str) else x for x in v] if isinstance(v, list) else v


# ---- fit.score ----


class FitScoreOutput(Model):
    """MATCH-04: four sub-scores with evidence. The total is computed in code (§8.2)."""

    core: SubScore
    adjacent: SubScore
    experience: SubScore
    eligibility: SubScore
    reason: Reason
    job_quote: str
    cv_bullet_ids: list[str]

    @field_validator("core", "adjacent", "experience", "eligibility")
    @classmethod
    def _in_range(cls, v: SubScore) -> SubScore:
        if not 0 <= v.score <= 10:
            raise fail("range", "Sub-scores run from 0 to 10")
        return v


# ---- keywords.extract (ATSC-01) ----


KEYWORD_LIMIT = 25  # checkable keywords — what coverage divides by
CULTURE_LIMIT = 8  # soft skills and culture, display only
# 3 Dec: the most of a post's checkable terms that can be `required`. Every term of the law CV's
# posts came back required, so `required` (double weight in `ats_coverage`) meant nothing.
REQUIRED_SHARE = 0.6


class ExtractedKeyword(Model):
    """One term from the post, sorted into the ATS keyword matrix.

    `soft_skill` exists so the model has somewhere to put "cross-functional collaboration" other
    than the checkable list. Asking it to leave soft skills out entirely meant they leaked in as
    `required` keywords; giving them their own bucket, split off in code, is what keeps them out
    of coverage (`fit.keywords_for`).
    """

    term: Term
    weight: Literal["required", "nice"]
    category: Literal["hard_skill", "methodology", "tool", "qualification", "soft_skill"]
    # 4 Dec (M10): the alternatives a post lists for one ask — "AI platforms such as Anthropic,
    # OpenAI, Google" is one term with these three, not three terms. Each must be in the post
    # (`KeywordList._only_what_the_post_says`); the term may be the model's short label for them.
    # Sent as `any_of`, not the camel-case default: "anyOf" is a JSON Schema keyword, and a
    # property by that name is the kind of thing a provider's strict-mode schema walker trips on.
    any_of: list[str] = Field(default=[], alias="any_of")


# 4 Dec (M10): the share of checkable terms that may be names from one list in the post before
# the list is refused for a grouping. More than half, and at least this many names.
LISTED_NAMES_SHARE = 0.5
LISTED_NAMES_MIN = 3


# 20 Dec (Phase 2): the most keywords the schema sent to the model allows. Without a ceiling
# gemini-2.5-flash-lite listed 41–95 terms and ran out of tokens on 23.8% of calls; the probe found 30
# the largest cap the provider accepts (31–33 refused with a 400 on every ad). `KEYWORD_LIMIT` checkable
# terms and `CULTURE_LIMIT` soft ones fit inside it.
KEYWORDS_SENT = 30


class KeywordList(Model):
    # 14 Nov: no ceiling, because a list over a hard `maxItems` was refused whole and the job went
    # unscored. 20 Dec: the ceiling is back as a schema hint (`json_schema_extra`, which the provider
    # enforces) and a truncation here, never a refusal: a model without schema enforcement that sends
    # more keeps its first `KEYWORDS_SENT`, most important first as the prompt asks.
    keywords: Annotated[list[ExtractedKeyword], Field(json_schema_extra={"maxItems": KEYWORDS_SENT})]
    # The degree the post asks for, out of the keyword list (UPSK-05). Optional so a reply without
    # it still parses: a post that names no degree has nothing to say here.
    education: Opt[EducationAsk] = None

    @field_validator("keywords", mode="before")
    @classmethod
    def _at_most_the_cap(cls, v: Any) -> Any:
        return v[:KEYWORDS_SENT] if isinstance(v, list) else v

    @field_validator("education")
    @classmethod
    def _subjects_from_the_post(cls, v: EducationAsk | None, info: ValidationInfo) -> EducationAsk | None:
        """Subjects the post doesn't name are dropped, as keywords are: "Finance" invented for a
        post that says "a numerate degree" would send the applicant after the wrong programme."""
        post = (info.context or {}).get("post") if info.context else None
        if v is None or post is None:
            return v
        return v.model_copy(update={"subjects": [s for s in v.subjects if text_has_term(post, s)]})

    @field_validator("keywords")
    @classmethod
    def _only_what_the_post_says(cls, v: list[ExtractedKeyword], info: ValidationInfo) -> list[ExtractedKeyword]:
        """A keyword the post doesn't contain is dropped, not argued with.

        A filter for the same reason `Cites` filters ids: one invented term ("Kubernetes", for a
        post that only says Docker) shouldn't cost the call its retry, when the other twenty are
        right and dropping it loses nothing. Without the post in context there is nothing to
        check against, so the list passes through — the read-back side checks it again.

        4 Dec (M10): a grouped term stays when the post names any of its `any_of` members, and
        keeps only those (`vocab.in_post`); with none named and a label the post doesn't use, it
        goes. A separate term that is already a member of a group is dropped as a duplicate: the
        ask is counted once, as the group.
        """
        post = (info.context or {}).get("post") if info.context else None
        if post is None:
            return v
        kept = in_post(v, post)
        grouped = {normalise_term(m) for k in kept for m in k.any_of}
        return [k for k in kept if k.any_of or normalise_term(k.term) not in grouped]

    @field_validator("keywords")
    @classmethod
    def _capabilities_not_a_vendor_list(cls, v: list[ExtractedKeyword], info: ValidationInfo) -> list[ExtractedKeyword]:
        """Refused, with the reason, when most of the checkable terms are names from one list in
        the post (4 Dec, M10).

        "Deploy AI platforms such as Anthropic, OpenAI, Microsoft, Google, Salesforce, SAP and
        Palantir … agentic solutions … RAG … microservices" came back as the seven names and
        nothing else; the review panel read 0% and "need new experience" for all of them, to an
        applicant who builds on Claude. A retry is worth paying for here, unlike an invented term:
        filtering can't recover the capabilities the list displaced, only the model can.
        """
        post = (info.context or {}).get("post") if info.context else None
        checkable = [k for k in v if k.category != "soft_skill"]
        if post is None or not checkable:
            return v
        names = listed_names(post, [k.term for k in checkable if not k.any_of])
        if len(names) >= LISTED_NAMES_MIN and len(names) > len(checkable) * LISTED_NAMES_SHARE:
            raise fail(
                "vendor_list",
                f"{len(names)} of your {len(checkable)} terms are names from one list in the post "
                f"({', '.join(names)}). Those are examples of one thing: return ONE term naming what "
                'they are (e.g. "AI platforms", "cloud providers") with the names in `any_of`, and '
                "add the capabilities the post asks for around them (e.g. agentic AI, RAG, "
                "orchestration, microservices).",
            )
        return v

    @field_validator("keywords")
    @classmethod
    def _required_is_the_essentials(cls, v: list[ExtractedKeyword]) -> list[ExtractedKeyword]:
        """At most `REQUIRED_SHARE` of the checkable terms stay `required` — the first ones, in the
        post's order — and the rest are demoted to `nice` (3 Dec).

        Demoted, not refused: a list marked all required is still the right list, and the retry
        would buy the same list back. Posts put essentials first, so the post's order is the best
        guess at which ones it meant. Soft skills are never counted (`fit.keywords_for`) and don't
        take a share. Runs after `_only_what_the_post_says`, on what is left.
        """
        checkable = [k for k in v if k.category != "soft_skill"]
        allowed = max(1, math.floor(len(checkable) * REQUIRED_SHARE))
        kept = 0
        out: list[ExtractedKeyword] = []
        for k in v:
            if k.weight == "required" and k.category != "soft_skill":
                kept += 1
                if kept > allowed:
                    k = k.model_copy(update={"weight": "nice"})
            out.append(k)
        return out


# ---- upskills.analyse (UPSK-08) ----
#
# Labels and an explanation per Upskills gap term, never a count: what to merge, what kind of
# thing it is, what would close it. Every field is checked again where it is applied
# (`services.upskills_analyst`, `services.upskills.report`), so a bad label is dropped, not argued
# with: a `same_as` naming no term of the report, or a chain, is ignored there.

# Limits a provider's strict mode won't enforce (`maxLength` is ignored), so they are stated in
# the prompt and enforced here by trimming, which costs no retry.
EVIDENCE_LIMIT = 90
FAMILY_NOTE_LIMIT = 60
# 23 Nov (UPSK-08): the report's written summary, two or three sentences; whole sentences are kept.
SUMMARY_LIMIT = 420
type SkillKind = Literal["skill", "qualification", "tool", "trait"]


def trim(text: str | None, limit: int) -> str | None:
    """`text` cut to `limit` characters at a word, or None when nothing is left."""
    text = " ".join((text or "").split())
    if len(text) > limit:
        text = text[: limit + 1].rsplit(" ", 1)[0].rstrip(" ,;:-") or text[:limit]
    return text or None


class TermNote(Model):
    term: Term  # the term as it was sent
    same_as: Opt[str] = None  # another term in the list this is a spelling or near-synonym of
    kind: SkillKind
    evidence: Opt[str] = None  # what would close the gap, in a few words
    family_note: Opt[str] = None  # who mostly asks, when that's worth saying

    @field_validator("evidence")
    @classmethod
    def _short_evidence(cls, v: str | None) -> str | None:
        return trim(v, EVIDENCE_LIMIT)

    @field_validator("family_note")
    @classmethod
    def _short_note(cls, v: str | None) -> str | None:
        return trim(v, FAMILY_NOTE_LIMIT)

    @field_validator("same_as")
    @classmethod
    def _blank_is_none(cls, v: str | None) -> str | None:
        return (v or "").strip() or None


def whole_sentences(text: str | None, limit: int, most: int = 3) -> str | None:
    """`text`'s first sentences, at most `most` of them and `limit` characters, never one cut short."""
    import re

    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join((text or "").split())):
        if not sentence or len(out) == most or len(" ".join([*out, sentence])) > limit:
            break
        out.append(sentence)
    return " ".join(out) or None


class UpskillsNotes(Model):
    notes: list[TermNote]
    # 23 Nov (UPSK-08): two or three sentences on what the jobs ask of this CV and where to start,
    # asked for only with a report overview. Held to the report's terms and numbers in code
    # (`upskills_analyst.held_to_report`) before it is kept.
    summary: Opt[str] = None

    @field_validator("summary")
    @classmethod
    def _short_summary(cls, v: str | None) -> str | None:
        return whole_sentences(v, SUMMARY_LIMIT)

    @field_validator("notes")
    @classmethod
    def _only_terms_sent(cls, v: list[TermNote], info: ValidationInfo) -> list[TermNote]:
        """A note for a term that wasn't sent is dropped, and only the first note a term gets is
        kept: the same filter `KeywordList` applies, so one stray line doesn't cost a retry."""
        sent = (info.context or {}).get("terms") if info.context else None
        if sent is None:
            return v
        allowed = {t.lower() for t in sent}
        seen: set[str] = set()
        out: list[TermNote] = []
        for note in v:
            key = note.term.strip().lower()
            if key in allowed and key not in seen:
                seen.add(key)
                out.append(note)
        return out


# ---- job.analyse ----
#
# The parts of the job-description rubric a model has to read for. Title, company and the
# keyword matrix are not here: WERA already knows the first two, and the matrix is
# `keywords.extract`'s, so `nodes.analyse` assembles the stored `JobAnalysis` from all three.


class RoleProfileOutput(Model):
    department: str | None
    industry_name: str | None
    experience_level: Seniority | None


class QuotedContext(StrategicContext):
    """What the post says about why this hire exists — each one a quote from the post, or null.

    Quotes rather than summaries because the letter is written from these (LTR-06), and the
    company half of a letter is where a model most wants to invent: there is no CV to hold it to
    there, only the post. A summary can't be checked; a quote can.
    """

    @model_validator(mode="after")
    def _quotes_from_the_post(self, info: ValidationInfo) -> "QuotedContext":
        """An excerpt the post doesn't contain becomes null — the honest answer, and the one the
        rubric asks for when a field can't be read off the text."""
        post = (info.context or {}).get("post") if info.context else None
        if post is None:
            return self
        for name in type(self).model_fields:
            if not appears_in(getattr(self, name), post):
                setattr(self, name, None)
        return self


# ---- job.summary (18 Nov) ----

# 3 Dec: the Upskills AI summary (`upskills.summary`). The model writes words only; every number
# on the page is code's (`upskills.ats_uplift`), and a term it wasn't offered is dropped.
WIN_ACTION_LIMIT = 160
WIN_WHERE_LIMIT = 80
OVERVIEW_LIMIT = 300
MIN_WINS, MAX_WINS = 3, 5


class SummaryWin(Model):
    term: Term  # one of the candidates, as it was sent
    action: str  # what to add to the master CV, in a sentence
    where_on_cv: str  # the section or line it belongs in

    @field_validator("action")
    @classmethod
    def _short_action(cls, v: str) -> str:
        return trim(v, WIN_ACTION_LIMIT) or ""

    @field_validator("where_on_cv")
    @classmethod
    def _short_where(cls, v: str) -> str:
        return trim(v, WIN_WHERE_LIMIT) or ""


class UpskillsSummaryReply(Model):
    overview: str
    wins: list[SummaryWin]

    @field_validator("overview")
    @classmethod
    def _two_sentences(cls, v: str) -> str:
        return whole_sentences(v, OVERVIEW_LIMIT, most=2) or ""

    @field_validator("wins")
    @classmethod
    def _only_candidates(cls, v: list[SummaryWin], info: ValidationInfo) -> list[SummaryWin]:
        """Wins for terms that weren't offered are dropped, each term once, at most `MAX_WINS`; then
        at least `MIN_WINS` must be left (or every candidate, when fewer were offered), or the reply
        is asked again. Without a `terms` context nothing is filtered."""
        sent = (info.context or {}).get("terms") if info.context else None
        if sent is None:
            return v[:MAX_WINS]
        allowed = {t.lower() for t in sent}
        seen: set[str] = set()
        out: list[SummaryWin] = []
        for win in v:
            key = win.term.strip().lower()
            if key in allowed and key not in seen and win.action:
                seen.add(key)
                out.append(win)
        need = min(MIN_WINS, len(allowed))
        if len(out) < need:
            raise fail("too_few", f"Pick at least {need} wins, each a term from the candidate list exactly as written.")
        return out[:MAX_WINS]


# 4 Dec (M7): Luna's suggested CV line for a skill the person says they have (`upskills.line`). The
# line goes on the CV, under the person's name, so it is held to the CV in code: the person vouches
# for the skill, and for nothing else the line might add. A reply that breaks a rule is asked again
# with the rule it broke, once (the gateway's retry), and then fails as an unusable reply.
LINE_MAX_WORDS = 30
_FIGURE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)*)(\s?%|\s?percent\b)?", re.I)
_TOKEN = re.compile(r"\w[\w&'’+#./-]*")
_BULLET_MARK = re.compile(r"^[\s\-–—•*·]+")


def _tokens(text: str) -> list[str]:
    """`text`'s words as the name check reads them, trailing punctuation off ("Next.js," → "next.js").
    7 Dec: a possessive too ("Acme's" is Acme), so a name the CV writes plain is known in either form."""
    return [re.sub(r"['’]s$", "", t).rstrip(".'’/-") for t in _TOKEN.findall(normalise_text(text))]


def _without(text: str, term: str) -> str:
    """`text` with every case of `term` taken out, so the term's own digits and capitals ("ISO 27001",
    "Power BI") aren't read as something the line made up."""
    return re.sub(re.escape(normalise_text(term)), " ", normalise_text(text), flags=re.I) if term.strip() else text


def new_figures(line: str, cv_text: str, term: str = "") -> list[str]:
    """The numbers and percentages in `line` the CV doesn't give, as written. A number counts as
    given when it stands alone in the CV ("12" isn't in "2012"); a percentage needs its sign there too."""
    source = normalise_text(cv_text).casefold()
    out: list[str] = []
    for found in _FIGURE.finditer(_without(line, term)):
        number, percent = found.group(1), found.group(2)
        at = rf"(?<![\d.,]){re.escape(number)}(?![\d])"
        ok = re.search(at + (r"\s?(?:%|percent\b)" if percent else ""), source) is not None
        if not ok:
            out.append(found.group(0).strip())
    return out


def new_names(line: str, cv_text: str, term: str = "") -> list[str]:
    """The capitalised words in `line`, past its first, that the CV never writes: an employer, a
    client, a product or a tool the person hasn't claimed. The term itself is allowed (in any of its
    spellings, as `text_has_term` accepts them), and so is
    every word the CV has anywhere (its organisations, titles, skills), in any case."""
    spellings = [term, *aliases_for(term)] if term.strip() else []
    known = {t.casefold() for t in _tokens(cv_text)} | {t.casefold() for s in spellings for t in _tokens(s)} | {"i"}
    words = _tokens(_without(line, term))
    # The line's first word is capitalised as a sentence's, so it says nothing about a name — unless
    # the term opened the line, in which case what is left starts mid-sentence.
    opens_with_term = bool(term.strip()) and normalise_text(line).casefold().startswith(normalise_text(term).casefold())
    out: list[str] = []
    for i, word in enumerate(words):
        if (i == 0 and not opens_with_term) or not word[:1].isupper() or word.casefold() in known:
            continue
        if word not in out:
            out.append(word)
    return out


class UpskillsLineReply(Model):
    """One bullet for one of the CV's roles, describing how the person used the skill, and the id of
    that role. Validation context: `term` (the skill), `cv` (the master CV), `roles` (its experience
    ids, most recent first) and `role_id` (the role the person asked for, if they did).

    The line must be one sentence of at most `LINE_MAX_WORDS` words, name the skill (any spelling
    `vocab.text_has_term` accepts), and add no number, percentage or capitalised name the CV doesn't
    already have (`new_figures`, `new_names`). A role id the CV doesn't have isn't worth a retry: it
    becomes the asked-for role, else the most recent one, and the page lets the person move it."""

    line: Term
    role_id: str

    @field_validator("line")
    @classmethod
    def _one_clean_line(cls, v: str) -> str:
        return _BULLET_MARK.sub("", " ".join(v.split())).strip().strip('"“”')

    @model_validator(mode="after")
    def _held_to_the_cv(self, info: ValidationInfo) -> "UpskillsLineReply":
        ctx = info.context or {}
        term, cv, roles = str(ctx.get("term") or ""), ctx.get("cv"), list(ctx.get("roles") or [])
        if ctx.get("role_id"):
            self.role_id = str(ctx["role_id"])
        elif roles and self.role_id not in roles:
            self.role_id = roles[0]
        problems: list[str] = []
        sentences = [s for s in re.split(r"(?<=[.!?])\s+", self.line) if s.strip()]
        if len(sentences) > 1:
            problems.append("Write one sentence, not several.")
        if (n := len(self.line.split())) > LINE_MAX_WORDS:
            problems.append(f"The line is {n} words; keep it to {LINE_MAX_WORDS} or fewer.")
        if term and not text_has_term(self.line, term):
            problems.append(f"Name the skill in the line, written as {term}.")
        if cv is not None:
            text = master_cv_text(cv)
            if figures := new_figures(self.line, text, term):
                problems.append(f"Take out {', '.join(figures)}: use no number or percentage the CV doesn't give.")
            if names := new_names(self.line, text, term):
                problems.append(f"Take out {', '.join(names)}: name no employer, client, product or tool the CV doesn't name.")
        if problems:
            raise fail("line", " ".join(problems))
        return self


# 7 Dec (M26): Luna's bullets for "Upgrade your CV" (`cv.upgrade`): the person writes a paragraph
# about experience the CV doesn't show, and the reply turns it into CV bullets for one role or
# project, with the skills it shows. The lines go on the CV under the person's name, so they are held
# in code to the CV *and the paragraph*: the person vouches for what they wrote, and for nothing a
# line might add to it. Every problem is collected and asked again once (the gateway's retry).
UPGRADE_MAX_LINES = 5
# What the prompt asks for: two to five bullets (fewer when the paragraph supports fewer), each at
# most `writing.BULLET_WORDS`' 32 words — said as 30 so a line written to the limit still fits.
UPGRADE_MIN_BULLETS = 2
UPGRADE_MAX_BULLETS = 5
UPGRADE_MAX_WORDS = 30
UPGRADE_MAX_SKILLS = 8
UPGRADE_SKILL_LIMIT = 60
UPGRADE_GROUP_LIMIT = 40
# The share of words two lines share above which they say the same thing (`_words`, as `_same_fix`).
_SAME_LINE = 0.8


def _clean_line(v: str) -> str:
    return _BULLET_MARK.sub("", " ".join(str(v).split())).strip().strip('"“”').strip()


def _same_line(a: str, b: str) -> bool:
    x, y = _words(a), _words(b)
    return bool(x and y) and len(x & y) / len(x | y) >= _SAME_LINE


def _on_cv(name: str, cv: Any) -> bool:
    """Whether the CV's skills list names `name` already: as a skill or an alias, or a spelling of
    one (`text_has_term`: "Postgres" is PostgreSQL; "C#" is in "C# / .NET")."""
    key = normalise_term(name)
    return any(normalise_term(n) == key or text_has_term(n, name) for s in cv.skills for n in [s.name, *(s.aliases or [])])


class UpgradeSkillOut(Model):
    name: str
    group: Opt[str] = None


class UpgradeReply(Model):
    """The bullets for one role or project, an optional context line, and the skills they show.

    Validation context: `cv` (the master CV), `text` (the person's paragraph), `kind` (the
    `UpgradeKind`), `existing` (the role's bullets now; none for a new entry) and `entry` (a new
    entry's title, organisation and location, which a line may name).

    `context` is one line on the employer or project — sector, scale, product — kept only for a new
    entry; it needn't open with a verb. Each bullet must open with an action verb and no weak phrase
    (`domain.writing`), run 6–32 words (`BULLET_WORDS`), use no cliché (`CLICHES`), add no number or
    capitalised name the CV and the paragraph don't have (`new_figures`, `new_names`), and not repeat
    a bullet the role has or another one here. One to five lines in all. Skills the paragraph and the
    bullets don't show, or the CV lists already, are dropped rather than asked again: a skill is a
    suggestion the person unticks, and a retry for one would cost more than it saves."""

    context: Opt[str] = None
    bullets: list[str]
    skills: list[UpgradeSkillOut] = []

    @field_validator("bullets")
    @classmethod
    def _clean_bullets(cls, v: list[str]) -> list[str]:
        return [line for line in (_clean_line(b) for b in v) if line]

    @field_validator("context")
    @classmethod
    def _clean_context(cls, v: str | None) -> str | None:
        return _clean_line(v) or None if v else None

    @model_validator(mode="after")
    def _held_to_the_paragraph(self, info: ValidationInfo) -> "UpgradeReply":
        # Here, not at the top: `domain.writing` reaches `cv_profile`, which imports this module.
        from ..domain.vocab import OTHER_SKILLS, skill_groups
        from ..domain.writing import BULLET_WORDS, bullet_length, cliches_in, opens_with_action, weak_opening

        ctx = info.context or {}
        cv, paragraph = ctx.get("cv"), str(ctx.get("text") or "")
        existing = [str(b) for b in ctx.get("existing") or []]
        if self.context and ctx.get("kind") not in ("new_role", "new_project"):
            self.context = None  # an existing role has its context already
        source = "\n".join([master_cv_text(cv) if cv is not None else "", paragraph])
        names_from = "\n".join([source, str(ctx.get("entry") or "")])
        problems: list[str] = []
        if not self.bullets:
            problems.append("Write at least one bullet.")
        if len(self.bullets) + bool(self.context) > UPGRADE_MAX_LINES:
            problems.append(f"Write at most {UPGRADE_MAX_LINES} lines in all, the context line included.")
        low, high = BULLET_WORDS
        lines = [("The context line", self.context)] if self.context else []
        lines += [(f"Bullet {i + 1}", b) for i, b in enumerate(self.bullets)]
        for label, line in lines:
            n, length = bullet_length(line)
            if length == "too_long":
                problems.append(f"{label} is {n} words; keep it to {high} or fewer.")
            elif length == "too_short" and label != "The context line":
                problems.append(f"{label} is {n} words; say what was done and what changed, in at least {low}.")
            if label != "The context line":
                if weak := weak_opening(line):
                    problems.append(f'{label} uses "{weak}": open with what was done (Built, Led, Cut, Reconciled…).')
                elif not opens_with_action(line):
                    problems.append(f"{label} must open with an action verb (Built, Led, Cut, Reconciled…).")
            if found := cliches_in(line):
                problems.append(f"{label}: take out {', '.join(found)}; show the quality through what was done.")
            if figures := new_figures(line, source):
                problems.append(f"{label}: take out {', '.join(figures)}; use no number the paragraph or the CV doesn't give.")
            if names := new_names(line, names_from):
                problems.append(
                    f"{label}: take out {', '.join(names)}; name no employer, client, product or tool the paragraph or the CV doesn't."
                )
        for i, line in enumerate(self.bullets):
            if any(_same_line(line, old) for old in existing):
                problems.append(f"Bullet {i + 1} repeats a line the role already has; say something new or leave it out.")
            elif any(_same_line(line, other) for other in self.bullets[:i]):
                problems.append(f"Bullet {i + 1} repeats another bullet; merge them or leave one out.")
        if problems:
            raise fail("upgrade", " ".join(problems))

        shown = "\n".join([paragraph, *self.bullets])
        groups = {label.casefold(): label for label, _ in skill_groups(cv.skills)} if cv is not None else {}
        kept: list[UpgradeSkillOut] = []
        seen: set[str] = set()
        for skill in self.skills:
            name = " ".join(skill.name.split()).strip(" .,;")
            key = normalise_term(name)
            if not name or len(name) > UPGRADE_SKILL_LIMIT or key in seen or not text_has_term(shown, name):
                continue
            if cv is not None and _on_cv(name, cv):
                continue
            seen.add(key)
            group = " ".join((skill.group or "").split())[:UPGRADE_GROUP_LIMIT].strip()
            # A CV laid out as one list stays one (as `vocab.skill_groups` reads it): no group. On a
            # grouped one, the CV's own spelling of a group it has; "Other skills" is no group.
            group = (groups.get(group.casefold(), group) if groups else "") if group.casefold() != OTHER_SKILLS.casefold() else ""
            kept.append(UpgradeSkillOut(name=name, group=group or None))
        self.skills = kept[:UPGRADE_MAX_SKILLS]
        return self


# 15 Dec (M49): Luna's pass over the whole CV for "Improve with Luna" (`cv.improve`): the summary,
# every experience and project bullet and the skills list, made shorter and stronger, with the
# keywords the person's jobs ask for that the CV backs (or that the person ticked as true). Each line
# is held in code to *its own original*: a rewrite may reword and cut, never add a number, a name or
# a skill the line didn't have, except an allowed keyword. Unlike `UpgradeReply`, a line that breaks
# a rule is dropped (the original stays), never asked again: one bad line out of thirty is no reason
# to pay for the whole CV twice. What was dropped, and why, is kept on the reply (`dropped`).
IMPROVE_AIM_WORDS = 25
IMPROVE_MAX_ADDED_SKILLS = 10
IMPROVE_SKILL_LIMIT = 60


class ImproveLineOut(Model):
    id: str
    text: str
    keywords: list[str] = []


class ImproveSummaryOut(Model):
    text: str
    keywords: list[str] = []


def skill_key(name: str) -> str:
    """Two names are one skill when they differ only in case, spaces, dots, hyphens or underscores
    ("Next.js", "nextjs", "Next JS"). The web's `improveSkillKey` is the same rule."""
    return re.sub(r"[\s._\-]+", "", normalise_text(name).casefold())


def _with_plurals(text: str) -> str:
    """`text` and each of its words with and without a plural "s", so a rewrite that says "API" for
    the line's "APIs" (or the other way) isn't read as naming something new."""
    words = _tokens(text)
    return " ".join([text, *(w[:-1] for w in words if len(w) > 2 and w.endswith("s")), *(f"{w}s" for w in words)])


def improved_line(
    after: str,
    before: str,
    *,
    header: str = "",
    allowed: list[str],
    vocabulary: list[str],
    gaps: Sequence[str] = (),
    bullet: bool = True,
) -> tuple[str | None, list[str], str | None]:
    """One rewrite held to its original: `(text, keywords gained, None)` when it is kept,
    `(None, [], None)` when it says the same as the original, and `(None, [], reason)` when it is
    dropped. `header` is the role's title and organisation, which a line may name. `gaps` are the
    gaps the person didn't tick: one the original doesn't have drops the line however it's written."""
    from ..domain.writing import BULLET_WORDS, cliches_in, weak_opening

    text = _clean_line(after)
    if not text:
        return None, [], "empty"
    # Repairs, not reasons to drop: the original's full stop (or none), whichever the CV uses.
    ends = before.rstrip().endswith(".")
    if ends and not text.endswith((".", "!", "?")):
        text += "."
    elif not ends and text.endswith(".") and not text.endswith(".."):
        text = text[:-1].rstrip()
    if normalise_text(text) == normalise_text(before):
        return None, [], None
    gained = [k for k in allowed if text_has_term(text, k) and not text_has_term(before, k)]
    if unticked := [g for g in gaps if text_has_term(text, g) and not text_has_term(before, g)]:
        return None, [], f"names {', '.join(unticked)}, which wasn't ticked"
    rest = text
    for k in sorted(allowed, key=len, reverse=True):
        rest = _without(rest, k)
    if figures := new_figures(rest, before):
        return None, [], f"adds {', '.join(figures)}"
    if names := new_names(rest, _with_plurals(" ".join([before, header]))):
        return None, [], f"names {', '.join(names)}"
    if skills := _skills_named(text, _with_plurals(before), allowed, vocabulary):
        return None, [], f"names {', '.join(skills)}"
    n, was = len(text.split()), len(before.split())
    # Never longer than the original, but for the keywords it gained (and a word to put each in).
    room = sum(len(k.split()) + 1 for k in gained)
    if n > was + room:
        return None, [], f"is {n} words, longer than the original's {was}"
    if bullet and n > BULLET_WORDS[1] and n > was:
        return None, [], f"is {n} words"
    if bullet and (weak := weak_opening(text)) and weak_opening(before) != weak:
        return None, [], f'uses "{weak}"'
    if new_cliches := [c for c in cliches_in(text) if c not in cliches_in(before)]:
        return None, [], f"uses {', '.join(new_cliches)}"
    return text, gained, None


class ImproveReply(Model):
    """The summary, the bullets that changed (by id) and the skills list, tidied.

    Validation context: `cv` (the master CV), `allowed` (the keywords that may be worked in: the
    backed ones the person kept and the gaps they ticked), `gaps` (every gap offered; the unticked
    ones may not appear in any case or spelling) and `vocabulary` (every skill term WERA knows, so a
    line can't name one its original doesn't). Each line goes through
    `improved_line`; a line with an id the CV doesn't have, or one already seen, is dropped too.
    `keywords` on each kept line are code's: the allowed terms it has that its original didn't.

    Skills: each name must be one the list has (`skill_key`) or an allowed keyword the list doesn't
    name in any spelling; anything else is dropped. Skills the reply left out go back on at the end,
    except a second spelling of one kept — that is the deduplication."""

    summary: Opt[ImproveSummaryOut] = None
    lines: list[ImproveLineOut] = []
    skills: Opt[list[str]] = None
    # What code dropped, by id ("skills:<name>" for a skill), with why — for the log, never the page
    # (private, so it is no part of the schema the model is sent).
    _dropped: dict[str, str] = PrivateAttr(default_factory=dict)

    @property
    def dropped(self) -> dict[str, str]:
        return self._dropped

    @model_validator(mode="after")
    def _held_to_each_line(self, info: ValidationInfo) -> "ImproveReply":
        ctx = info.context or {}
        cv = ctx.get("cv")
        if cv is None:
            return self
        allowed = [str(t) for t in ctx.get("allowed") or [] if str(t).strip()]
        vocabulary = [str(t) for t in ctx.get("vocabulary") or [] if str(t).strip()]
        keys = {normalise_term(t) for t in allowed}
        gaps = [str(t) for t in ctx.get("gaps") or [] if str(t).strip() and normalise_term(str(t)) not in keys]
        dropped: dict[str, str] = {}

        if self.summary is not None:
            if cv.summary is None:
                dropped["summary"] = "the CV has no summary"
                self.summary = None
            else:
                text, gained, why = improved_line(
                    self.summary.text, cv.summary.text, allowed=allowed, vocabulary=vocabulary, gaps=gaps, bullet=False
                )
                if why:
                    dropped[cv.summary.id] = why
                self.summary = ImproveSummaryOut(text=text, keywords=gained) if text else None

        owners = {b.id: (b.text, f"{r.title} {r.org}") for r in [*cv.experience, *cv.projects] for b in r.bullets}
        kept: list[ImproveLineOut] = []
        for line in self.lines:
            key = line.id.strip()
            if key not in owners or any(k.id == key for k in kept):
                dropped[key or "?"] = "not a bullet on the CV" if key not in owners else "said twice"
                continue
            before, header = owners[key]
            text, gained, why = improved_line(line.text, before, header=header, allowed=allowed, vocabulary=vocabulary, gaps=gaps)
            if why:
                dropped[key] = why
            if text:
                kept.append(ImproveLineOut(id=key, text=text, keywords=gained))
        self.lines = kept

        if self.skills is not None:
            self.skills = self._tidied(cv, self.skills, allowed, dropped)
        self._dropped = dropped
        return self

    @staticmethod
    def _tidied(cv: Any, names: list[str], allowed: list[str], dropped: dict[str, str]) -> list[str]:
        own: dict[str, str] = {}
        for s in cv.skills:
            own.setdefault(skill_key(s.name), s.name)
        allowed_by = {normalise_term(k): k for k in allowed}
        out: list[str] = []
        placed: set[str] = set()
        added = 0
        for raw in names:
            name = " ".join(str(raw).split()).strip(" .,;")
            key = skill_key(name)
            if not name or key in placed:
                continue
            if key in own:
                out.append(name if len(name) <= IMPROVE_SKILL_LIMIT else own[key])
                placed.add(key)
                continue
            term = allowed_by.get(normalise_term(name))
            if term is None or _on_cv(term, cv) or added >= IMPROVE_MAX_ADDED_SKILLS:
                dropped[f"skills:{name}"] = "not on the list and not an allowed keyword" if term is None else "listed already"
                continue
            out.append(term)
            placed.add(skill_key(term))
            added += 1
        # Nothing comes off the list but a second spelling of a skill kept.
        for s in cv.skills:
            if (key := skill_key(s.name)) not in placed:
                out.append(s.name)
                placed.add(key)
        return out


# 4 Dec (M9): Luna's read of the CV-strength numbers (`cv.review`), shown at the top of the master CV.
# Code measured everything; the reply only puts it into words, so it is held to what it was sent.
# 6 Dec (M25): a one-sentence diagnosis and at most three numbered fixes, each tied to a reason code
# counted (`cv_strength.reasons_of`) — the three free sentences read as generic advice.
DIAGNOSIS_LIMIT = 200
FIX_LIMIT = 220
MAX_FIXES = 3
# The share of words two actions share above which they are the same fix said twice.
_SAME_FIX = 0.8
# Ends a sentence or a lead-in, so the word after it is capitalised for that reason alone.
_SENTENCE_START = re.compile(r"(?:^|[.!?:]\s*)$")


def _names_skill(text: str, term: str) -> bool:
    """Does `text` name the skill `term`? The vocabulary is the posts' keywords, and posts list
    plain words as skills ("Skills", "Make", "Tools", "security"). So a term that is one plain word
    counts only when it is capitalised in the middle of a sentence, the way a product is named
    ("add Kafka"); "make sure your skills list…" names nothing (5 Dec: two replies were refused for
    "Make" and "Skills"). Any other term ("RAG", "PyTorch", "Node.js", "machine learning")
    matches as `text_has_term` does."""
    if not (term.isalpha() and (term.islower() or term.istitle())):
        return text_has_term(text, term)
    name = re.compile(rf"(?<!\w){re.escape(term.title())}(?!\w)")
    return any(not _SENTENCE_START.search(text[: m.start()]) for m in name.finditer(text))


def _skills_named(text: str, source: str, allowed: list[str], vocabulary: list[str]) -> list[str]:
    """The skills of `vocabulary` that `text` names and neither `source` nor `allowed` gives. The
    allowed terms are taken out first, so "financial modelling" allowed doesn't trip on "modelling"."""
    rest = normalise_text(text)
    for term in sorted(allowed, key=len, reverse=True):
        rest = re.sub(rf"(?<!\w){re.escape(normalise_text(term))}(?!\w)", " ", rest, flags=re.IGNORECASE)
    keys = {normalise_text(t).casefold() for t in allowed}
    return [
        t
        for t in vocabulary
        if len(t) > 1 and normalise_text(t).casefold() not in keys and not text_has_term(source, t) and _names_skill(rest, t)
    ]


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", normalise_text(text).casefold()))


def _same_fix(a: ReviewFix, b: ReviewFix) -> bool:
    """Two fixes are one said twice when their actions share most of their words, or they name the
    same skill in the same area."""
    if a.term and b.term and a.term.casefold() == b.term.casefold() and a.area.casefold() == b.area.casefold():
        return True
    x, y = _words(a.action), _words(b.action)
    return bool(x and y) and len(x & y) / len(x | y) >= _SAME_FIX


class CvReviewReply(Model):
    """6 Dec (M25): a one-sentence diagnosis of what holds the CV back against the jobs, and one to
    `MAX_FIXES` numbered fixes — each an edit to the CV, tied to a reason WERA counted.

    Validation context: `input` (the text the model was sent), `allowed` (the terms it was given —
    the gaps, the parts' labels, the search titles, the reasons' labels, the best jobs' titles),
    `vocabulary` (every skill WERA knows of — the posts' keywords, the CV's skills, the common tech),
    `areas` (what a fix's `area` may be: the parts' labels, "Search: <title>", "Skills") and `terms`
    (the gap terms a fix's `term` may name).

    The diagnosis is cut to its first sentence and the fixes to the first `MAX_FIXES`; a reason or an
    action to whole sentences of at most `FIX_LIMIT` characters. Asked again (the gateway's one retry)
    when any of them uses a number `input` doesn't give (`new_figures`) or names a skill of
    `vocabulary` that isn't among `allowed` (`_names_skill`, so the posts' plain words aren't
    skills), when an area isn't one of `areas`, or when a fix repeats another. A `term` that isn't a
    gap term isn't worth a retry: it is dropped, so the card offers no Add for something it doesn't
    list. Without an `input` nothing is checked against it."""

    diagnosis: Term
    fixes: list[ReviewFix]

    @field_validator("diagnosis")
    @classmethod
    def _one_sentence(cls, v: str) -> str:
        return whole_sentences(v, DIAGNOSIS_LIMIT, most=1) or ""

    @field_validator("fixes")
    @classmethod
    def _at_most(cls, v: list[ReviewFix]) -> list[ReviewFix]:
        out: list[ReviewFix] = []
        for f in v[:MAX_FIXES]:
            reason, action = whole_sentences(f.reason, FIX_LIMIT, most=2), whole_sentences(f.action, FIX_LIMIT, most=2)
            if not reason or not action:
                raise fail("fixes", f"Keep each fix's reason and action to whole sentences of {FIX_LIMIT} characters at most.")
            out.append(
                ReviewFix(area=" ".join(f.area.split()), reason=reason, action=action, term=(f.term or "").strip() or None)
            )
        return out

    @model_validator(mode="after")
    def _held_to_the_numbers(self, info: ValidationInfo) -> "CvReviewReply":
        if not self.diagnosis:
            raise fail("diagnosis", f"Write the diagnosis as one whole sentence, {DIAGNOSIS_LIMIT} characters at most.")
        if not self.fixes:
            raise fail("fixes", f"Give one to {MAX_FIXES} fixes.")
        ctx = info.context or {}
        problems: list[str] = []
        areas = {" ".join(str(a).split()).casefold(): str(a) for a in ctx.get("areas") or []}
        terms = {str(t).strip().casefold(): str(t) for t in ctx.get("terms") or [] if str(t).strip()}
        for f in self.fixes:
            if areas:
                if f.area.casefold() in areas:
                    f.area = areas[f.area.casefold()]
                else:
                    problems.append(f"{f.area!r} isn't an area: use one of {', '.join(areas.values())}.")
            if f.term is not None:
                f.term = terms.get(f.term.casefold())
        if any(_same_fix(a, b) for i, a in enumerate(self.fixes) for b in self.fixes[i + 1 :]):
            problems.append("Give each fix once: no two fixes may make the same change.")
        source = str(ctx.get("input") or "")
        if source:
            texts = [self.diagnosis, *(t for f in self.fixes for t in (f.reason, f.action))]
            figures = list(dict.fromkeys(n for t in texts for n in new_figures(t, source)))
            if figures:
                problems.append(f"Take out {', '.join(figures)}: use no number the input doesn't give.")
            allowed = [str(t) for t in ctx.get("allowed") or [] if str(t).strip()]
            vocabulary = list(dict.fromkeys(str(v).strip() for v in ctx.get("vocabulary") or []))
            named = list(dict.fromkeys(n for t in texts for n in _skills_named(t, source, allowed, vocabulary)))
            if named:
                problems.append(f"Take out {', '.join(named[:5])}: name only the skills in the input.")
        if problems:
            raise fail("review", " ".join(problems))
        return self


SUMMARY_LIMITS = {"duties": 4, "must_haves": 5, "nice_to_haves": 4, "perks": 3, "watch_outs": 3}


class JobSummaryOutput(Model):
    """The post in a minute's reading. Held to the post in code: an item whose numbers aren't in
    the post, or most of whose words aren't, is dropped (`verbatim.supported`), and so is a gist
    that isn't — a summary the person can't trust is worse than reading the post."""

    gist: str
    duties: list[str]
    must_haves: list[str]
    nice_to_haves: list[str]
    perks: list[str]
    watch_outs: list[str]

    @model_validator(mode="after")
    def _held_to_the_post(self, info: ValidationInfo) -> "JobSummaryOutput":
        post = (info.context or {}).get("post") if info.context else None
        if post is None:
            return self
        stems = stems_of(post)
        if not supported(self.gist, post, share=0.5, stems=stems):
            self.gist = ""
        for name, limit in SUMMARY_LIMITS.items():
            kept = [" ".join(i.split()) for i in getattr(self, name) if supported(i, post, stems=stems)]
            setattr(self, name, list(dict.fromkeys(kept))[:limit])
        return self


# ---- job.translate (4 Dec, M13) ----

# A translation runs a little shorter or longer than its source (German ~1.2× English), never half
# or double: outside these it dropped part of the ad, or added to it.
TRANSLATION_RATIO = (0.5, 2.0)
# Below this the ratio says nothing: "Python-Entwickler" → "Python developer" is fine at any ratio.
_RATIO_FROM = 120
# A number as an ad writes it, its thousands marks and decimal point in any of the four languages'
# styles: "50.000", "50,000", "50 000", "3,5". Compared by its digits alone, so a translation that
# writes "50,000" for "50.000" still keeps the number.
_AD_NUMBER = re.compile(r"\d+(?:[.,'   ]\d{3}(?!\d))*(?:[.,]\d+)?")


def ad_numbers(text: str) -> set[str]:
    """The numbers in `text`, as their digits with leading zeros off ("01.03.2025" → "1032025")."""
    return {re.sub(r"\D", "", m).lstrip("0") or "0" for m in _AD_NUMBER.findall(text)}


class JobTranslation(Model):
    """A job ad in another language, as Markdown (`job.translate`). Validation context: `source`
    (the ad as written). Asked again (the gateway's one retry) when it is empty, when a number of the
    source is missing from it — a salary, a date, a number of years — or when its length is outside
    `TRANSLATION_RATIO` of the source's. Without a `source` only emptiness is checked."""

    text: str

    @model_validator(mode="after")
    def _the_whole_ad(self, info: ValidationInfo) -> "JobTranslation":
        self.text = self.text.strip()
        if not self.text:
            raise fail("text", "Return the whole ad, translated, as Markdown.")
        source = str((info.context or {}).get("source") or "")
        if not source:
            return self
        problems: list[str] = []
        if missing := sorted(ad_numbers(source) - ad_numbers(self.text)):
            problems.append(f"Keep every number exactly as the ad writes it; these are missing: {', '.join(missing[:8])}.")
        if len(source) >= _RATIO_FROM:
            ratio = len(self.text) / len(source)
            low, high = TRANSLATION_RATIO
            if not low <= ratio <= high:
                problems.append(f"The translation is {ratio:.1f} times the ad's length; translate all of it and add nothing.")
        if problems:
            raise fail("translation", " ".join(problems))
        return self


# ---- company.brief (18 Nov) ----

BRIEF_PER_TOPIC = 2
BRIEF_MAX = 8


class BriefItemOutput(Model):
    topic: Literal["what_they_do", "who_they_serve", "size_or_stage", "values", "why_the_role"]
    text: str
    source: Literal["post", "site"]
    quote: str


class CompanyBriefOutput(Model):
    """What the post and the company's page say about it. Every item carries the words it came
    from, and is dropped unless those words are in the source it names (`verbatim.appears_in`) and
    the item says no more than they do (`verbatim.supported`): nothing unverified about an
    employer can reach a letter (LTR-02)."""

    items: list[BriefItemOutput]

    @model_validator(mode="after")
    def _quoted(self, info: ValidationInfo) -> "CompanyBriefOutput":
        ctx = info.context or {}
        if "post" not in ctx:
            return self
        sources = {"post": ctx.get("post") or "", "site": ctx.get("site") or ""}
        kept: list[BriefItemOutput] = []
        per: dict[str, int] = {}
        for item in self.items:
            text = sources[item.source]
            if not (text and quoted_in(item.quote, text) and supported(item.text, item.quote, share=0.5)):
                continue
            if per.get(item.topic, 0) >= BRIEF_PER_TOPIC:
                continue
            per[item.topic] = per.get(item.topic, 0) + 1
            kept.append(item)
        self.items = kept[:BRIEF_MAX]
        return self


class JobAnalysisOutput(Model):
    role_profile: RoleProfileOutput
    strategic_context: QuotedContext


# ---- strategist.plan ----
#
# The Strategist's reply, and the checks that keep it to what it was asked. It may rank the
# boards it was shown and propose a few it wasn't; it may not invent a market the person isn't
# looking in, put a board in a market it doesn't serve, or turn a search term into a query
# language (`"`, `OR`) that would change what a board search asks.

_HOST = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_OPERATORS = re.compile(r'["()]|\b(?:OR|AND|NOT)\b')
_LANG = re.compile(r"[a-z]{2}")
TERMS_PER_MARKET = 8
PROPOSALS_PER_PLAN = 2


class LocalTermOutput(Model):
    term: Term
    language: Term
    title: Term


class ProposedBoardOutput(Model):
    domain: Term
    name: Term
    sectors: list[str]
    # Unbounded on purpose. It is never stored or shown — it is there so the model has to justify
    # a suggestion before making it — and as a `Reason` its 200-character cap failed the first
    # live plan, spending a retry on a sentence nobody reads.
    why: str


class MarketOutput(Model):
    country: Term
    languages: list[str]
    search_terms: Annotated[list[LocalTermOutput], count(0, 20, "", "At most 20 search terms per market")]
    boards: list[str]
    proposed_boards: Annotated[list[ProposedBoardOutput], count(0, 5, "", "At most 5 proposed boards per market")]


class StrategistOutput(Model):
    field: Term
    markets: Annotated[list[MarketOutput], count(0, 8, "", "At most 8 markets")]

    @model_validator(mode="after")
    def _within_what_was_asked(self, info: ValidationInfo) -> "StrategistOutput":
        """Filters, like the rest of this module: a stray market or an unknown board is dropped,
        and the call keeps everything it got right."""
        ctx = info.context or {}
        if "boards" not in ctx:
            return self
        from ..http import is_denied

        countries: set[str] = ctx.get("countries") or set()
        boards: dict[str, list[str]] = ctx["boards"]  # known domain → countries it serves ([] = all)
        titles = {t.casefold() for t in ctx.get("titles") or []}
        kept: dict[str, MarketOutput] = {}
        for m in self.markets:
            m.country = m.country.strip().upper()
            if m.country in kept or (countries and m.country not in countries):
                continue
            m.languages = list(
                dict.fromkeys(lang.strip().lower() for lang in m.languages if _LANG.fullmatch(lang.strip().lower()))
            )
            terms: list[LocalTermOutput] = []
            for t in m.search_terms:
                t.term = " ".join(_OPERATORS.sub(" ", t.term).split())
                t.language = t.language.strip().lower()
                usable = t.term and len(t.term) <= 60 and t.language in m.languages and t.title.casefold() in titles
                if usable and t.term.casefold() not in {x.term.casefold() for x in terms}:
                    terms.append(t)
            m.search_terms = terms[:TERMS_PER_MARKET]
            m.boards = list(
                dict.fromkeys(
                    d.strip().lower()
                    for d in m.boards
                    if d.strip().lower() in boards and (not boards[d.strip().lower()] or m.country in boards[d.strip().lower()])
                )
            )
            proposed: list[ProposedBoardOutput] = []
            for p in m.proposed_boards:
                p.domain = p.domain.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
                if _HOST.fullmatch(p.domain) and p.domain not in boards and not is_denied(f"https://{p.domain}/"):
                    proposed.append(p)
            m.proposed_boards = proposed
            kept[m.country] = m
        self.markets = list(kept.values())
        return self


# ---- cv.profile ----
#
# The judgement half of the CV rubric. Everything a regex or a lookup can answer — identity,
# per-role tools, numeric achievements — is computed in `domain.cv_profile`, so the model is only
# asked what needs reading, and everything it returns is checked against the CV.


class ImpliedMetric(Model):
    """An achievement that implies a number without stating one, for the applicant to quantify."""

    bullet_id: Term
    phrase: Term


class CrossFunctionalTrait(Model):
    trait: Term
    bullet_ids: list[str]


class CvProfileOutput(Model):
    primary_domains: Annotated[list[Term], count(0, 5, "", "At most 5 domains")]
    methodologies: Annotated[list[Term], count(0, 10, "", "At most 10 methodologies")]
    implied_metrics: Annotated[list[ImpliedMetric], count(0, 10, "", "At most 10 implied metrics")]
    strongest_cross_functional_trait: CrossFunctionalTrait | None

    @model_validator(mode="after")
    def _backed_by_the_cv(self, info: ValidationInfo) -> "CvProfileOutput":
        """Filters, not vetoes, like `Cites`: a methodology the CV never names, a phrase that
        isn't in the bullet it names, and a trait with no line behind it are each dropped."""
        cv = _cv(info)
        if cv is None:
            return self
        from ..domain.vocab import master_cv_text, text_has_term

        text = master_cv_text(cv)
        self.methodologies = [m for m in self.methodologies if text_has_term(text, m)]
        lines = {b.id: b.text for r in [*cv.experience, *cv.projects] for b in r.bullets}
        # The phrase, not the line: measured live, the model returned whole bullets here, which
        # points at a line without saying which part of it is the result to quantify.
        self.implied_metrics = [
            m
            for m in self.implied_metrics
            if m.bullet_id in lines
            and appears_in(m.phrase, lines[m.bullet_id])
            and len(m.phrase.strip(" .")) < 0.8 * len(lines[m.bullet_id].strip(" ."))
        ]
        trait = self.strongest_cross_functional_trait
        if trait is not None:
            trait.bullet_ids = [i for i in trait.bullet_ids if i in lines]
            if not trait.bullet_ids:
                self.strongest_cross_functional_trait = None
        return self


# ---- cv.tailor, letter.write, answers.draft ----


class RolePick(Model):
    """One master-CV role, and which of its lines to show (TAIL-01).

    Ids only. There is deliberately no `text` field — see `TailorSelection`.
    """

    role_id: Annotated[str, required("Name the role this belongs to")]
    bullet_ids: Annotated[list[str], count(1, None, "A role needs at least one line")]

    @model_validator(mode="after")
    def _bullets_belong_to_role(self, info: ValidationInfo) -> "RolePick":
        """The role must exist, and each line must be one of *that* role's lines.

        Checking the pair rather than each id separately is what stops a bullet being filed under
        a role it did not come from: every id would still be "in the master CV", and the rendered
        CV would attribute real work to the wrong employer.

        A filter, like `Cites`, not a veto (14 Nov). This raised, and on 13 Nov 4 of 11
        `cv.tailor` calls were rejected whole — and paid for again — for one misfiled id or one
        respelled skill, the rest of the selection sound. The line is still never shown under the
        wrong employer: it is left out. 6 Dec: a role left with no lines is no longer dropped —
        `nodes.tailor` shows every role and gives this one its best line of its own.
        """
        cv = _cv(info)
        if cv is None:
            return self
        role = next((r for r in [*cv.experience, *cv.projects] if r.id == self.role_id), None)
        mine = {b.id for b in role.bullets} if role is not None else set()
        self.bullet_ids = [i for i in self.bullet_ids if i in mine]
        return self


class TailorSelection(Model):
    """cv.tailor's reply: which master-CV lines to show, and in what order (TAIL-01).

    **Selection, not writing — and the schema is what makes that true, not the prompt.** This
    replaced a `TailorOutput` that carried each bullet's `text`, so the model re-typed every line
    on every call. The wording drifted, the citation guard (§8.5) rejected the drift, a
    `guard.repair` call fired per failing line, and whatever still failed was dropped — a
    different set each run, which is why the same job produced a different CV every time.

    Strict JSON schema could not have caught that: it enforces shape, and a drifted bullet is
    perfectly well-shaped. So the fix is the absence of a field. Nothing here is free text —
    every value is an id or a skill drawn from the CV's own list — so drifted wording is not
    merely invalid, it is unrepresentable. `nodes.tailor` copies the text from the master CV.
    """

    # None when the CV has no summary to show, or when the model chose to omit it. Either way
    # `nodes.tailor.master_summary` decides the fallback, not the model (TAIL-07).
    summary_id: str | None
    experience: list[RolePick]
    projects: list[RolePick]
    skills: list[Term]
    omitted_bullet_ids: list[str]

    @model_validator(mode="after")
    def _each_role_in_its_own_section(self, info: ValidationInfo) -> "TailorSelection":
        """6 Dec: a role is filed under its own section, once — moved and merged, never refused.

        Two live packs put EuroScout Pro and Wera Flow (projects) under Experience, one of them
        above the ITU job and again under Projects. Each pick's lines are still that role's own
        (`RolePick`), so nothing is misattributed; the reply only filed the role in the wrong list.
        Refusing it would pay for the whole call again over a filing slip, so the pick is moved to
        the section the master CV keeps it in, and a role named twice keeps its first place with
        the second pick's other lines after its own. A role the CV doesn't have is left where it
        is: `RolePick` has already emptied it, and `nodes.tailor` shows only the CV's roles.
        """
        cv = _cv(info)
        if cv is None:
            return self
        project_ids = {r.id for r in cv.projects}
        experience: dict[str, RolePick] = {}
        projects: dict[str, RolePick] = {}
        for pick in [*self.experience, *self.projects]:
            into = projects if pick.role_id in project_ids else experience
            if pick.role_id in into:
                kept = into[pick.role_id]
                kept.bullet_ids = list(dict.fromkeys([*kept.bullet_ids, *pick.bullet_ids]))
            else:
                into[pick.role_id] = pick
        self.experience, self.projects = list(experience.values()), list(projects.values())
        return self

    @field_validator("summary_id")
    @classmethod
    def _summary_is_the_summary(cls, v: str | None, info: ValidationInfo) -> str | None:
        """The professional profile is the CV's own summary line or nothing.

        Narrower than "any known id" on purpose: a bullet promoted to the top of the page reads
        as a profile the applicant wrote, and they didn't.
        """
        cv = _cv(info)
        if v and cv is not None:
            expected = cv.summary.id if cv.summary else None
            if v != expected:
                return None  # not the summary: no profile selected, and `nodes.tailor` falls back
        return v

    @field_validator("skills")
    @classmethod
    def _skills_from_cv(cls, v: list[Term], info: ValidationInfo) -> list[Term]:
        """TAIL-01: the tailored CV may reorder and drop, never invent."""
        cv = _cv(info)
        if cv is not None:
            known = _known_skills(cv)
            return [t for s in v if (t := _skill_term(s)).casefold() in known]  # a respelled or invented one is left out
        return v

    @field_validator("omitted_bullet_ids")
    @classmethod
    def _omitted_exist(cls, v: list[str], info: ValidationInfo) -> list[str]:
        """A line can only be "left out" if it was there to leave out — otherwise the review
        screen offers the person a bullet they can't add back."""
        cv = _cv(info)
        if cv is not None:
            # Not an education entry (20 Nov, when they became citable): the tailored CV prints
            # education whole, so there is no entry to leave out or put back.
            known = _known_bullet_ids(cv) - {e.id for e in cv.education}
            return [i for i in v if i in known]
        return v


# TAIL-07's profile length, as `SummaryDraft` holds a reply to it (20 Nov, from 20–90).
SUMMARY_MIN_WORDS = 40
SUMMARY_MAX_WORDS = 100


class SummaryDraft(Cites):
    """TAIL-07: a professional profile composed from cited master-CV lines.

    The one piece of CV prose a model is allowed to write, and only when the master CV has no
    summary of its own to select — see `SUMMARY_WRITE` for why the exception exists and how it is
    bounded. `Cites` gives it the id filter; `nodes.tailor` then puts it through the same citation
    guard as a letter paragraph, so an unsupported profile is repaired or dropped rather than
    printed at the top of the page.

    The word bound is a validator for the same reason `LetterOutput._length` is: strict mode
    ignores `maxLength`, and a profile that runs to a paragraph stops being a profile.

    40–100 since 20 Nov (was 20–90). The JobLeads review (19 Nov) put a CV profile at 50–100
    words, and `SUMMARY_WRITE` now asks for 50–90; the bound is wider than the ask on both sides
    so a profile a few words off is kept rather than paid for twice, while a two-line stub — the
    20-word floor allowed one — is asked for again.
    """

    @model_validator(mode="after")
    def _length(self) -> "SummaryDraft":
        n = len(self.text.split())
        if not SUMMARY_MIN_WORDS <= n <= SUMMARY_MAX_WORDS:
            raise fail("length", f"The profile is {n} words; write between {SUMMARY_MIN_WORDS} and {SUMMARY_MAX_WORDS}")
        return self


# The sign-off is a closed set rather than free text: there are three forms a cover letter ends
# with, and everything else a model reaches for ("Warmest regards", "Yours faithfully, with
# thanks") is either wrong for the register or wrong for the century.
type Valediction = Literal["Sincerely", "Best regards", "Respectfully"]


class LetterParagraph(Cites):
    """One cited paragraph, and the competency it is making the case for.

    `theme` is deliberately write-only — nothing renders it. Naming the competency is what stops
    a paragraph being a second helping of the one before it: a model that has to label what this
    paragraph is proving writes a paragraph that proves one thing.
    """

    theme: str = ""
    # Which segment of the letter template this paragraph is. Defaulted rather than required so
    # a reply that leaves it out costs a label, not a retry — the letter is still the letter.
    section: LetterSection = "core_value_proposition"


class LetterOutput(Model):
    greeting: Annotated[str, required("Add a greeting")]
    paragraphs: Annotated[list[LetterParagraph], count(3, 4, "Write 3 or 4 paragraphs", "Write 3 or 4 paragraphs")]
    signoff: Annotated[str, required("Add a sign-off")]
    # Which opening the letter commits to. Also write-only, and also not decoration: the opening
    # used to be whatever the model drifted into, which was usually a restatement of the job title.
    # Choosing from a closed set forces a decision about what the first sentence is *for*.
    hook_type: HookType = "Introduction"
    company_quote: str  # LTR-02: one fact quoted word for word from the post
    # LTR-06: a second verbatim fact, about how the company works — its remote or hybrid policy,
    # learning budget, sponsorship, how it's structured. Empty when the post states none, which
    # is common and is not a failure: an invented policy is far worse than a missing paragraph.
    # Verified by exact substring against the post, exactly like `company_quote`.
    policy_quote: str = ""
    # 18 Nov: a fact from the company's own site, word for word from the page the company brief
    # read. Empty without a brief. Checked against that page's stored text in `nodes.tailor`.
    site_quote: str = ""

    @field_validator("greeting")
    @classmethod
    def _no_dead_salutation(cls, v: str) -> str:
        """ "To Whom It May Concern" dates a letter by about forty years, and "Dear Sir or Madam"
        guesses at something it has no business guessing at.

        Corrected rather than rejected: the salutation is one line of furniture and the rest of
        the letter may be perfectly good, so spending a retry — of two — on the greeting would be
        a poor trade. `nodes.tailor` has no say in this; it arrives already fixed.
        """
        dead = ("to whom it may concern", "dear sir or madam", "dear sir/madam", "dear sirs", "dear sir", "dear madam")
        return "Dear Hiring Team," if v.strip().lower().rstrip(",:").strip() in {d.rstrip(",:") for d in dead} else v

    @field_validator("signoff")
    @classmethod
    def _valediction(cls, v: str) -> str:
        """The sign-off, normalised to one of the three forms.

        The name on the second line is replaced at render time from the master CV (TAIL-02), so
        only the valediction itself matters here — and an unrecognised one becomes "Sincerely"
        rather than failing the letter, for the same reason as the greeting above.
        """
        first, _, rest = v.partition("\n")
        allowed = {"sincerely": "Sincerely", "best regards": "Best regards", "respectfully": "Respectfully"}
        chosen = allowed.get(first.strip().rstrip(",").strip().lower(), "Sincerely")
        return f"{chosen},\n{rest.strip()}" if rest.strip() else f"{chosen},"

    @model_validator(mode="after")
    def _length(self) -> "LetterOutput":
        """LTR-01's word count, enforced on the model's reply.

        Counted over the paragraphs only — the greeting and sign-off are fixed furniture, and
        including them would make the bound depend on how long a name is.
        """
        count_ = sum(len(p.text.split()) for p in self.paragraphs)
        if not LETTER_MIN_WORDS <= count_ <= LETTER_MAX_WORDS:
            raise fail(
                "length",
                f"The letter is {count_} words; write between {LETTER_MIN_WORDS} and {LETTER_MAX_WORDS}",
            )
        return self


# ---- letter.paragraph (LTR-01, 20 Nov) ----

# A paragraph reply past this is not a paragraph: the longest budget is 90 words, and 400 output
# tokens is roughly 300. Rejected rather than cut, because a cut paragraph ends mid-sentence.
PARAGRAPH_MAX_WORDS = 140


class LetterParagraphOutput(Cites):
    """One paragraph of a cover letter, written in a call of its own (`letters.mode: paragraphs`).

    Only `text` and `sourceIds`: everything else a `LetterOutput` carries — which section this is,
    the greeting, the sign-off, the hook, which employer words may be quoted — is decided in code
    before the call (`nodes.letter_plan.section_plans`), so the model has nothing to get wrong
    there. A reply that leaves out `section` can no longer default into the proof paragraph and be
    cut for citing nothing, which is one of the ways 20 Nov's letters lost a paragraph.

    `Cites` drops an id the CV doesn't have; `nodes.tailor` then keeps only the ids this section
    was given, so a paragraph can cite nothing it wasn't shown.
    """

    @model_validator(mode="after")
    def _length(self) -> "LetterParagraphOutput":
        n = len(self.text.split())
        if n > PARAGRAPH_MAX_WORDS:
            raise fail("length", f"The paragraph is {n} words; keep it to its budget")
        return self


# ---- letter.adapt (6 Dec) ----


class LetterAdaptOutput(Model):
    """A cover letter adapted from the person's own (`nodes.letter_adapt`), in one call so it reads
    as one letter: only the paragraphs, each with the ids it draws on — `ml-*` paragraphs of their
    letter and CV line ids alike. The greeting and sign-off are made in code, as for every letter.

    3–5 paragraphs, because a person's letter has its own shape and keeping it is the point; the
    word bound is `LetterOutput`'s, enforced here for the same reason (strict mode ignores
    `maxLength`). `Cites` drops an id that is neither, given the guard's CV as context.
    """

    paragraphs: Annotated[list[Cites], count(3, 5, "Write 3 to 5 paragraphs", "Write 3 to 5 paragraphs")]

    @model_validator(mode="after")
    def _length(self) -> "LetterAdaptOutput":
        n = sum(len(p.text.split()) for p in self.paragraphs)
        if not LETTER_MIN_WORDS <= n <= LETTER_MAX_WORDS:
            raise fail("length", f"The letter is {n} words; write between {LETTER_MIN_WORDS} and {LETTER_MAX_WORDS}")
        return self


class AnswerDraft(Model):
    id: Annotated[str, required("Name the question this answers")]
    answer: str | None  # null = "your answer needed" (ANS-02/03)
    source_ids: list[str]

    @model_validator(mode="after")
    def _cited_when_answered(self) -> "AnswerDraft":
        """An answer must cite the master CV, or be left for the person (ANS-02/03).

        Left for the person rather than rejected (14 Nov): this raised for the whole reply, and on
        13 Nov 2 of 3 `answers.draft` calls were paid for twice because one answer of several
        cited nothing. An uncited answer still never reaches the form — it becomes "your answer
        needed", which is what a null answer already means.
        """
        if self.answer and not self.source_ids:
            self.answer = None
        return self


class AnswersOutput(Model):
    answers: list[AnswerDraft]


# ---- guard.repair (§8.5 step 6) ----


class RepairOutput(Model):
    """One repaired item, or null when the model can't fix it from the cited sources."""

    item: Cites | None


# ---- guard.claims ----
#
# The citation guard checks numbers and named skills, which a regex can do. It cannot check a
# claim: "the team adopted it for all outbound LLM traffic" passed it, against a CV line that
# says only "wrote prompt templates and evaluation notes … with the security team". This is the
# check that can, held to the same rule as everything else here — a finding is a quote.


class ClaimFinding(Model):
    location: Term  # which paragraph, as given ("p0")
    claim: Term  # the unsupported words, copied from that paragraph


class ClaimCheck(Model):
    findings: Annotated[list[ClaimFinding], count(0, 20, "", "At most 20 findings")]

    @field_validator("findings")
    @classmethod
    def _quoted_from_the_paragraph(cls, v: list[ClaimFinding], info: ValidationInfo) -> list[ClaimFinding]:
        """A finding that isn't a quote from the paragraph it names is dropped: the checker may
        point at words, never put them in a letter's mouth."""
        texts: dict[str, str] | None = (info.context or {}).get("paragraphs") if info.context else None
        if texts is None:
            return v
        return [f for f in v if f.location in texts and appears_in(f.claim, texts[f.location])]


# ---- job.normalise and email.extract ----


class NormalisedJob(Model):
    # A way to say "this page isn't a job" that is an answer, not a failure. Without it a model
    # shown an advert slot or a listing correctly returned no title — which failed `required`,
    # was retried, failed again, and then fell through to a paid Firecrawl scrape of the same
    # non-job (seen in Logfire on a live harvest, 2026-11-10).
    is_job_posting: bool
    title: str | None
    company: str | None
    location: Location

    @model_validator(mode="after")
    def _a_posting_has_its_facts(self) -> "NormalisedJob":
        if self.is_job_posting and not ((self.title or "").strip() and (self.company or "").strip()):
            raise fail("required", "A job posting needs its title and company; if this isn't one, set isJobPosting to false")
        return self

    remote: RemoteMode | None
    salary: Opt[Salary] = None
    language: str
    seniority: Opt[Seniority] = None
    posted_at: Opt[str] = None
    # LIFE-02: the closing date or application deadline, as YYYY-MM-DD, when the page states one.
    closes_at: Opt[str] = None


class JobCard(Model):
    """A job spotted in an alert email, before the full post is fetched."""

    title: Annotated[str, required("Add a title")]
    company: Annotated[str, required("Add a company")]
    location_raw: str
    url_token: Opt[str] = None  # MAIL-05: links are replaced by tokens before the call


class JobCardList(Model):
    cards: list[JobCard]


# ---- company.industry (ATS-05, 30 Nov) ----
#
# One NACE Rev. 2 section per company, in one batch per discovery pass. The section is checked
# against config/industries.yaml in code (`services.companies.classify_pending`): a letter that
# isn't in the list, or a key that wasn't sent, is dropped and the company stays untagged.


class IndustryPick(Model):
    key: Term  # the company's key as sent: "vendor:token"
    section: Term  # a NACE Rev. 2 section letter, A to U


class IndustryPickList(Model):
    picks: list[IndustryPick]


# ---- cv.optimise (ATSC-10, 22 Nov) ----
#
# The CV-for-ATS optimiser's rewrites. Each is held to its cited lines in code after this
# (`nodes.ats_optimise._check`): the citation guard, the keyword rule, the bullet's length and the
# page. So this filters only what can't be argued with — a bullet that wasn't sent is dropped,
# and only the first rewrite of each is kept — and trims the reason rather than costing a retry.
# No `composed` field: WERA's own code marks a rewrite composed, never a model.

OPTIMISE_REASON_LIMIT = 120


class OptimisedBullet(Model):
    bullet: Term  # the bullet's key, as sent ("s0.i1.b2")
    text: Term  # the bullet rewritten
    sources: list[str]  # master-CV line ids the rewrite draws on, the bullet's own first
    keyword: Term  # the target keyword it now carries
    reason: str = ""  # one line: what changed and why

    @field_validator("reason")
    @classmethod
    def _short_reason(cls, v: str) -> str:
        v = " ".join((v or "").split())
        if len(v) > OPTIMISE_REASON_LIMIT:
            v = v[: OPTIMISE_REASON_LIMIT + 1].rsplit(" ", 1)[0].rstrip(" ,;:-") or v[:OPTIMISE_REASON_LIMIT]
        return v


class OptimiseOutput(Model):
    bullets: list[OptimisedBullet]

    @field_validator("bullets")
    @classmethod
    def _only_bullets_sent(cls, v: list[OptimisedBullet], info: ValidationInfo) -> list[OptimisedBullet]:
        sent = (info.context or {}).get("bullets") if info.context else None
        if sent is None:
            return v
        seen: set[str] = set()
        out: list[OptimisedBullet] = []
        for b in v:
            key = b.bullet.strip()
            if key in sent and key not in seen:
                seen.add(key)
                out.append(b.model_copy(update={"bullet": key}))
        return out
