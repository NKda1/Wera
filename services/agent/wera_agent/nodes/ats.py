"""ATS check (SPEC §8.3, ATSC-01…05): coverage and format checks, computed in code."""

import math
import re
import unicodedata

from ..domain import vocab
from ..domain.dates import ym_bounds
from ..domain.degrees import looks_like_degree
from ..domain.filters import title_tokens
from ..domain.scoring import ats_coverage, js_round
from ..domain.vocab import (
    backed_by,
    backs_term,
    education_text,
    group_key,
    master_cv_text,
    names_a_product,
    normalise_text,
    not_a_skill,
    role_header,
    skill_groups,
    skill_text,
    text_has_ask,
    text_has_term,
)
from ..schemas.cv import MasterCV
from ..schemas.jobs import FitEvidence, Job, JobKeyword
from ..schemas.pack import (
    AtsCompare,
    AtsKeyword,
    AtsPart,
    AtsReport,
    AtsSpan,
    Cited,
    CompareKeyword,
    CoverLetter,
    FormatCheck,
    SkillGroup,
    TailoredCV,
)

# Roughly two lines of skills per page, for a CV whose skills are one list. A character budget
# rather than a count, because ten long skill names and ten short ones are not the same amount of
# page. 6 Dec: a CV that groups its skills is not held to this or to `MAX_SKILLS` — it prints
# every skill, one line per group, as the person laid it out (`reconcile_skills`), and
# `fit_page` trims only when the page needs it.
SKILLS_LINE_CHARS = 190
# And a count as well (20 Nov): the JobLeads review of 19 Nov asked for 8–15 skills, tailored per
# job, and two lines of short names held up to 25. More than 15 reads as a list of everything,
# which is the opposite of tailored. It was 25, and only in the score (`ats_score`'s length part);
# now `reconcile_skills` stops at it too, so WERA no longer writes a line it then marks down.
MAX_SKILLS = 15


def tailored_text(doc: TailoredCV, cv: MasterCV) -> str:
    return "\n".join([*_body_lines(doc, cv), " · ".join(doc.skills)])


def _body_lines(doc: TailoredCV, cv: MasterCV) -> list[str]:
    """The document without its skills line — what the skills line is reconciled *against*.

    **Everything the export prints**, which is why the master CV is needed here: `export/content.ts`
    renders role headers and the whole education section from the master CV (TAIL-02), so they are
    on the page a parser reads even though the pack doesn't carry their text.

    Leaving them out understated coverage in a way that then misled the applicant twice over. A
    post asking for "Computer Science" was marked unmatched against a CV reading "BA (Hons) in
    Computer Science (Tripos) — University of Cambridge", so the term was reported as a gap to go
    and fill, and the headline percentage was measuring a document narrower than the PDF.
    """
    roles = {r.id: r for r in [*cv.experience, *cv.projects]}
    headers = [role_header(roles[i.role_id]) for s in doc.sections for i in s.items if i.role_id in roles]
    bullets = [b.text for s in doc.sections for i in s.items for b in i.bullets]
    return [doc.summary.text, *headers, *bullets, *[education_text(e) for e in cv.education]]


def skill_lines(doc: TailoredCV) -> list[str]:
    """The skills section as printed: one line per group (6 Dec), else the single line."""
    if doc.skill_groups:
        return [f"{g.label}: {', '.join(g.items)}" for g in doc.skill_groups if g.items]
    return [" · ".join(doc.skills)] if doc.skills else []


# `estimate_pages`' measure of a page, in lines of body text, and of a printed line, in characters.
# 6 Dec: fitted to RenderCV's default theme (`engineeringresumes`, A4), measured from its renders
# of eight CVs from half a page to a page and a quarter (the last inked row of each PNG). The old
# 46 lines at 80–95 characters, with 1.4 a role header, read 20% long: a CV of the applicant's own
# shape — a 4-line summary, four roles with 2+1+1+1 lines, two projects with 2+1, one degree and
# five grouped skill lines — fills one page in that theme, and was estimated at 1.3, so trimming
# to the estimate would have cut lines the page had room for. The theme sets ~115 characters a
# line. `tests/test_tailor_mirror.py` holds the estimate to that CV.
PAGE_LINES = 45
LINE_CHARS = 115
ROLE_HEADER_LINES = 1.0
# How far over a page `fit_page` lets the unrounded estimate go. The fit above is within about 2%
# of the render either way, and that CV, a full page, comes out at 1.007: any less and the fit
# step would trim a line from a CV that fits. `estimate_pages` itself rounds to a tenth.
FIT_SLACK = 0.01


def estimate_pages(doc: TailoredCV, cv: MasterCV) -> float:
    return js_round(_pages(doc, cv) * 10) / 10


def _pages(doc: TailoredCV, cv: MasterCV) -> float:
    """`estimate_pages`, unrounded."""

    def lines(chars: int, per_line: int = LINE_CHARS) -> int:
        return max(1, math.ceil(chars / per_line))

    total = 4.0  # name, contact line, rule, spacing
    total += lines(len(doc.summary.text)) + 0.5
    for s in doc.sections:
        total += 1.6  # heading
        for item in s.items:
            total += ROLE_HEADER_LINES
            for b in item.bullets:
                total += lines(len(b.text)) + 0.25
    total += 1.6 + len(cv.education) * 1.4  # education
    skills = skill_lines(doc)
    total += 1.6 + sum(lines(len(line)) for line in skills) if skills else 0.0
    return total / PAGE_LINES


# ATSC-05, the same rule `export/lint.ts` applies to the file it renders: letters, digits and
# single hyphens. A name with an accent or an apostrophe fails it, which is the point of checking.
FILE_NAME = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-(?:CV|Letter)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\.(?:pdf|docx)")


def _name_part(s: str) -> str:
    """`export/content.ts`'s `part`, so the name checked here is the name the file gets."""
    kept = "".join(c for c in unicodedata.normalize("NFKD", s) if c.isalnum() or c == " ")
    return "-".join(kept.split())


def cv_file_name(cv: MasterCV, company: str) -> str:
    """ATSC-05: First-Last-CV-Company.pdf, built the way the export builds it.

    This used to be its own spelling of the rule, and the two disagreed: "Siobhán O'Neill" became
    `Siobhán-O'Neill-CV-…` here and `Siobhan-ONeill-CV-…` on the actual file, so a check on this
    name was a check on a file nobody would download.
    """
    return f"{_name_part(cv.person.name) or 'CV'}-CV-{_name_part(company) or 'Company'}.pdf"


def _skill_for_term(cv: MasterCV, term: str) -> str | None:
    """The CV's own spelling of a keyword, if the CV lists it as a skill.

    Only a *named* skill counts. A keyword that appears only inside a bullet is backed by the CV
    but is not a skill the applicant claims, and promoting it to the skills line would be WERA
    writing a claim rather than selecting one. ATSC-04 calls that a gap, which is the right
    answer: "add only if true" is the applicant's call to make.

    3 Dec: a skill that says the same thing in other words counts too (`vocab.backs_term` on the
    skill and its aliases) — "Contract Drafting" is the skill a post's "drafting contracts" asks for.
    """
    return next((s.name for s in cv.skills if text_has_term(skill_text(s), term)), None) or next(
        (s.name for s in cv.skills if backs_term(skill_text(s), term)), None
    )


def _said_otherwise(master: str, term: str) -> bool:
    """3 Dec: the master CV evidences the term (`vocab.backs_term`) but nowhere in the post's words.

    "Drafted share purchase agreements and ancillary legal documents" is the applicant saying they
    draft legal documents, and no parser will ever read it as "draft legal documents". The line
    that says it is the applicant's claim; the post's wording on the skills line is how a parser
    finds that claim. A term the CV has word for word is not this case: its own line carries it
    (`place_required`), and the rule above about bullet-only keywords stands.
    """
    return not text_has_term(master, term) and backs_term(master, term)


def _stands_in(text: str, keyword: JobKeyword | AtsKeyword) -> str | None:
    """4 Dec (M10): the CV's word for an ask it backs only through an alternative or an
    equivalent (`vocab.backed_by`) — "Claude" for "LLM platforms" any_of [Anthropic, OpenAI] —
    else None, including when the term itself is what backs it."""
    via = backed_by(keyword.term, keyword.any_of, text)
    return via if via is not None and via != keyword.term else None


def _fit_line(names: list[str], cv_pages: int) -> list[str]:
    """As many skills as the line has room for, and never more than `MAX_SKILLS`, in the order
    given.

    Order is therefore load-bearing: whatever `reconcile_skills` puts first is what survives.
    """
    budget = cv_pages * SKILLS_LINE_CHARS
    out: list[str] = []
    length = 0
    for name in names:
        extra = len(name) + (3 if out else 0)  # the " · " separator
        if out and (length + extra > budget or len(out) >= MAX_SKILLS):
            break
        out.append(name)
        length += extra
    return out


# The most lines a role shows (`prompts.CV_TAILOR`: "1–3 of its lines"; `nodes.tailor._mirror`).
LINES_PER_ROLE = 3


def place_required(doc: TailoredCV, *, cv: MasterCV, evidence: FitEvidence) -> TailoredCV:
    """ATSC-07's lift: a required keyword the CV backs in a line the tailor left out is shown.

    A parser and a recruiter both weigh a skill in a line of work above one in the skills list,
    and `cv.tailor` picks lines for strength, not for the post's checklist. So, after it, in code:
    for each required keyword the shown lines don't carry, the first left-out line of a shown
    role that does is brought in — into a free place, or in place of that role's last (weakest)
    line when the last carries no required keyword of its own. Lines are copied from the master
    verbatim, so nothing here writes a claim, and the page budget is unchanged.
    """
    owner = {b.id: r.id for r in [*cv.experience, *cv.projects] for b in r.bullets}
    master = {b.id: b.text for r in [*cv.experience, *cv.projects] for b in r.bullets}
    # 4 Dec (M10): a grouped ask is carried by any of its alternatives (`vocab.text_has_ask`).
    required = [k for k in evidence.keywords if k.weight == "required"]
    items = {i.role_id: i for sec in doc.sections for i in sec.items}

    def shown_text() -> str:
        return "\n".join(b.text for i in items.values() for b in i.bullets)

    for keyword in required:
        if text_has_ask(shown_text(), keyword.term, keyword.any_of):
            continue
        shown_ids = {sid for i in items.values() for b in i.bullets for sid in b.source_ids}
        for line_id, text in master.items():
            item = items.get(owner[line_id])
            if item is None or line_id in shown_ids or not text_has_ask(text, keyword.term, keyword.any_of):
                continue
            line = Cited(text=text, source_ids=[line_id])
            if len(item.bullets) < LINES_PER_ROLE:
                item.bullets.append(line)
            elif not any(text_has_ask(item.bullets[-1].text, k.term, k.any_of) for k in required):
                doc.omitted_bullet_ids = [*doc.omitted_bullet_ids, *item.bullets[-1].source_ids]
                item.bullets[-1] = line
            else:
                continue
            doc.omitted_bullet_ids = [i for i in doc.omitted_bullet_ids if i != line_id]
            break
    return doc


def _spelling(cv: MasterCV, name: str, term: str) -> str:
    """6 Dec: how the skills line spells the CV's skill `name` for a post asking for `term`: the
    post's spelling when it is one of that skill's own aliases ("Kubernetes" for a "K8s" listing
    "Kubernetes"), else the CV's name. Never "term (name)" — "automated testing (unit testing)"
    was WERA writing a skill nobody listed. The ATS report still credits the term (`_skill_credit`).
    """
    skill = next((s for s in cv.skills if s.name == name), None)
    if skill is None or _occurrences(name, term):
        return name
    return next((a for a in skill.aliases or [] if vocab.normalise_term(a) == vocab.normalise_term(term)), name)


def _asks_for(skill_name: str, evidence: FitEvidence) -> JobKeyword | None:
    """The post's keyword this skill answers, if any — said, in other words, or as the class
    member a grouped ask names (`_skill_credit`'s rule) — required first."""
    ranked = sorted(evidence.keywords, key=lambda k: k.weight != "required")
    return next((k for k in ranked if text_has_ask(skill_name, k.term, k.any_of) or _skill_credit([skill_name], k)), None)


def _grouped_skills(doc: TailoredCV, cv: MasterCV, evidence: FitEvidence) -> TailoredCV:
    """6 Dec: the skills in the master CV's own groups and group order, every one of them.

    Within a group, what the post asks for comes first and the rest follow in the CV's order, so
    the line a recruiter's eye lands on is the relevant one without the layout changing. Every
    master skill stays — the person's list, which they ordered — unless the page forces a trim
    (`fit_page`), which takes the least relevant group's last skill and never one the post asks
    for. No skill is added: the post's words for a skill the CV names differently show as the CV's
    own (`_spelling`), and a term the CV says only in a line stays a gap, as ATSC-04 has it.

    The threshold doesn't apply: with every skill shown, the line already covers all it can.
    """
    groups: list[SkillGroup] = []
    for label, skills in skill_groups(cv.skills):
        asked: list[str] = []
        rest: list[str] = []
        for skill in skills:
            keyword = _asks_for(skill_text(skill), evidence)
            if keyword is None:
                rest.append(skill.name.strip())
            else:
                asked.append(_spelling(cv, skill.name, keyword.term).strip())
        items = list(dict.fromkeys([*asked, *rest]))
        if items:
            groups.append(SkillGroup(label=label, items=items))
    doc.skill_groups = groups
    doc.skills = [i for g in groups for i in g.items]
    return doc


def reconcile_skills(doc: TailoredCV, *, cv: MasterCV, evidence: FitEvidence, cv_pages: int, threshold: float) -> TailoredCV:
    """ATSC-02/03 without a model: cover what the post asks for by selecting from the CV's own
    skills, instead of asking the writing tier to tailor the whole CV again.

    This replaces the re-tailor loop. Mean coverage measured **48%** against a 0.75 threshold, so
    `should_retry_tailoring` fired on nearly every pack and re-ran `cv.tailor` *and*
    `letter.write` up to three times — on a tier that returned usable output 63.6% of the time.
    That loop was most of a pack's wall clock and most of its failures, and it was paying a model
    to solve a problem that needs no model: a keyword the CV already backs just has to appear.

    Stops at the threshold rather than covering everything it could. A skills line carrying every
    term the post happened to mention clears the robot and reads as keyword spam to the human who
    sees it next, and the human is the one who decides.

    6 Dec: a CV that groups its skills ("Languages: …") keeps its groups, every skill in them
    (`_grouped_skills`); this single, budgeted line is for a CV that lists them as one.
    """
    if skill_groups(cv.skills):
        return _grouped_skills(doc, cv, evidence)
    doc.skill_groups = []
    body_lines = _body_lines(doc, cv)
    body = "\n".join(body_lines)
    master = master_cv_text(cv)
    # What the post asks for that the CV can back, best-value first: a term the body doesn't
    # already carry is the one that moves coverage, and `required` counts double in
    # `ats_coverage`. `sorted` is stable, so the post's own order breaks ties.
    ranked = sorted(evidence.keywords, key=lambda k: (text_has_ask(body, k.term, k.any_of), k.weight != "required"))

    chosen: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        if name.casefold() not in seen:
            seen.add(name.casefold())
            chosen.append(name)

    for keyword in ranked:
        # Measured on the line that will actually ship, not on everything chosen so far. The
        # skills line is capped by `_fit_line` *after* this loop, so a run that picked more terms
        # than fit on the page used to stop at a threshold the stored document then missed — the
        # function reported success against a line it had not produced. Checking the budgeted
        # line means the loop either clears the threshold for real or runs out of keywords
        # trying, and `_fit_line` keeps the best-ranked of them either way.
        if _coverage(body_lines, _fit_line(chosen, cv_pages), evidence) >= threshold:
            break
        name = _skill_for_term(cv, keyword.term)
        if name is not None:
            # The CV's own spelling (6 Dec; it was "PostgreSQL (Postgres)", the post's word first
            # with the CV's in brackets). The post's spelling only when the skill lists it as an
            # alias, and the report credits the term either way (`_skill_credit`).
            add(_spelling(cv, name, keyword.term))
        elif not text_has_term(body, keyword.term) and _said_otherwise(master, keyword.term) and _skill_like(keyword.term):
            # 3 Dec: no skill names it, but a line of the CV says it in its own words — so the
            # post's words go on the skills line, where a parser can read the claim.
            add(keyword.term)
        elif (
            not text_has_ask(body, keyword.term, keyword.any_of)
            and (via := _stands_in(master, keyword)) is not None
            and _skill_like(keyword.term)
            and not names_a_product(keyword.term)
            and (own := _skill_for_term(cv, via)) is not None
        ):
            # 4 Dec (M10): backed through the CV's own alternative — "Claude" for "LLM platforms"
            # any_of [Anthropic, OpenAI]. 6 Dec: shown as the CV's own skill alone, and only one
            # it lists; it was "LLM platforms (Claude)". Never when the post's term is itself a
            # product: the report would credit OpenAI to a CV that names Claude.
            add(own)

    # Then the model's own picks, for whatever space is left. It chose them against this job, so
    # they are better filler than master-CV order would be.
    for name in doc.skills:
        add(name)

    doc.skills = _fit_line(chosen, cv_pages)
    return doc


def _skill_credit(skills: list[str], keyword: JobKeyword | AtsKeyword) -> bool:
    """6 Dec: whether a skill shown on the page answers the keyword under its own name.

    The skills line used to print "drafting contracts (Contract Drafting)" and "LLM platforms
    (Claude)" so the post's words were on the page. The CV's own names stand alone now, and this is
    what keeps the score from dropping for it: a term counts as on the CV when a shown skill says
    it in other words (`vocab.backs_term`, "Contract Drafting" for "drafting contracts"), or is the
    member of a class the post asks for (`vocab.backed_by`, "Claude" for "LLM platforms") — the
    cases the bracketed form was written for, and no others: never for a post's term that is
    itself a product, which the bracket never wrote either.
    """
    for skill in skills:
        if backs_term(skill, keyword.term):
            return True
        if _skill_like(keyword.term) and not names_a_product(keyword.term) and backed_by(keyword.term, keyword.any_of, skill):
            return True
    return False


def _on_page(text: str, skills: list[str], keyword: JobKeyword | AtsKeyword) -> bool:
    """`matched`: the post's term (or one of its alternatives) on the page, or a shown skill that
    answers it (`_skill_credit`)."""
    return text_has_ask(text, keyword.term, keyword.any_of) or _skill_credit(skills, keyword)


def fit_page(doc: TailoredCV, *, cv: MasterCV, evidence: FitEvidence, cv_pages: int) -> TailoredCV:
    """6 Dec: trims the CV to `cv_pages` by `estimate_pages`, after `place_required` and
    `reconcile_skills`. Replaces the "about 6 lines in total" the model was told, which it met by
    dropping whole roles.

    First the surplus lines: the last line of the role with the most lines — the weakest, since
    each role's lines are strongest first — and never a role's last line, so every role stays
    shown. A line that is the only one carrying a required keyword is passed over while there is
    another to take (`place_required` put it there). Then, if the page is still over, skills: the
    least relevant group's last skill, never one the post asks for. What can't be trimmed stays,
    and the ATS card says the page is over.
    """
    required = [k for k in evidence.keywords if k.weight == "required"]

    def carries_alone(item, line: Cited) -> bool:  # noqa: ANN001 — a CvItem
        others = "\n".join(b.text for s in doc.sections for i in s.items for b in i.bullets if b is not line)
        return any(text_has_ask(line.text, k.term, k.any_of) and not text_has_ask(others, k.term, k.any_of) for k in required)

    while _pages(doc, cv) > cv_pages + FIT_SLACK:
        items = [i for s in doc.sections for i in s.items if len(i.bullets) > 1]
        if items:
            # Most lines first; of equals, the one further down the page.
            ranked = sorted(enumerate(items), key=lambda p: (len(p[1].bullets), p[0]), reverse=True)
            pick = next(
                ((i, j) for _, i in ranked for j in range(len(i.bullets) - 1, 0, -1) if not carries_alone(i, i.bullets[j])), None
            )
            item, index = pick or (ranked[0][1], len(ranked[0][1].bullets) - 1)
            dropped = item.bullets.pop(index)
            doc.omitted_bullet_ids = [
                *doc.omitted_bullet_ids,
                *(i for i in dropped.source_ids if i not in doc.omitted_bullet_ids),
            ]
            continue
        if not _trim_skill(doc, evidence):
            break
    return doc


def _trim_skill(doc: TailoredCV, evidence: FitEvidence) -> bool:
    """One skill off for the page: the last one the post doesn't ask for, from the group with
    fewest it does ask for (of equals, the later group). False when every skill left is asked for."""
    if doc.skill_groups:
        candidates = []
        for gi, group in enumerate(doc.skill_groups):
            asked = [_asks_for(i, evidence) is not None for i in group.items]
            spare = [n for n, a in enumerate(asked) if not a]
            if spare:
                candidates.append((sum(asked), -gi, gi, spare[-1]))
        if not candidates:
            return False
        _, _, gi, index = min(candidates)
        group = doc.skill_groups[gi]
        group.items.pop(index)
        doc.skill_groups = [g for g in doc.skill_groups if g.items]
        doc.skills = [i for g in doc.skill_groups for i in g.items]
        return True
    spare = [n for n, name in enumerate(doc.skills) if _asks_for(name, evidence) is None]
    if not spare:
        return False
    doc.skills.pop(spare[-1])
    return True


def _coverage(body_lines: list[str], skills: list[str], evidence: FitEvidence) -> float:
    """What coverage would be with this skills line.

    Recomputed per candidate rather than solved up front: adding a skill can only raise coverage,
    so the first line that clears the threshold is also the shortest one that does.
    """
    text = "\n".join([*body_lines, " · ".join(skills)])
    # `in_master_cv` is not part of the coverage sum (see `ats_coverage` — it weighs `weight` and
    # reads `matched`), so it isn't computed here. `build_ats` fills it in properly for the report.
    return ats_coverage(
        [
            AtsKeyword(term=k.term, weight=k.weight, matched=_on_page(text, skills, k), in_master_cv=True)
            for k in evidence.keywords
        ]
    )


def build_ats(
    doc: TailoredCV,
    *,
    cv: MasterCV,
    evidence: FitEvidence,
    cv_pages: int,
    job: Job,
    letter: CoverLetter | None = None,
    text: str | None = None,
    pages: int | None = None,
) -> AtsReport:
    """`text` and `pages` are the CV file's when it has been rendered (EXP-01): everything it
    prints, and the page count of the PDF itself. Without them the text is the tailored CV's and
    the page count an estimate from line lengths, which is what a pack has while it is drafted."""
    text = text if text is not None else tailored_text(doc, cv)
    master = master_cv_text(cv)
    letter_text = "\n".join(p.text for p in letter.paragraphs) if letter else None
    keywords = [
        AtsKeyword(
            term=k.term,
            weight=k.weight,
            # 4 Dec (M10): literal still — the term or one of the post's own alternatives for it.
            # 6 Dec: or a shown skill that answers it under the CV's own name (`_skill_credit`).
            matched=_on_page(text, doc.skills, k),
            # 3 Dec: backed when the CV says it, in the post's words or its own (`vocab.backs_term`).
            # 4 Dec (M10): or through an alternative or an equivalent (`vocab.backed_by`), with the
            # CV's word kept so the panel can say "on your CV via Claude".
            in_master_cv=(via := backed_by(k.term, k.any_of, master)) is not None,
            category=k.category,
            in_letter=text_has_ask(letter_text, k.term, k.any_of) if letter_text is not None else None,
            any_of=k.any_of,
            backed_by=via if via != k.term else None,
        )
        for k in evidence.keywords
    ]
    if pages is not None:
        # `export/lint.ts`'s wording, since it is the same count of the same file.
        fits = pages <= cv_pages
        page_msg = f"{pages} page{'' if pages == 1 else 's'}" if fits else f"{pages} pages, over the {cv_pages}-page limit"
        measured = float(pages)
    else:
        measured = estimate_pages(doc, cv)
        fits = measured <= cv_pages
        page_msg = (
            f"About {cv_pages} page{'s' if cv_pages > 1 else ''}, estimated"
            if fits
            else f"About {_num(measured)} pages, estimated — trim to {cv_pages}"
        )
    file_name = cv_file_name(cv, job.company)
    score, best, parts = ats_score(doc, cv, keywords, job=job, fits=fits, file_ok=bool(FILE_NAME.fullmatch(file_name)), text=text)
    return AtsReport(
        keywords=keywords,
        coverage=ats_coverage(keywords),
        backed_coverage=ats_coverage([k for k in keywords if k.in_master_cv]),
        # Over the backed keywords only, because those are the only ones the letter is allowed
        # to use (`nodes.letter_plan`): a letter is not short of a keyword it was told never to claim.
        # Nothing backed means nothing to cover, which is no measurement rather than 0%.
        letter_coverage=(
            ats_coverage([k.model_copy(update={"matched": bool(k.in_letter)}) for k in keywords if k.in_master_cv])
            if letter_text is not None and any(k.in_master_cv for k in keywords)
            else None
        ),
        pages=measured,
        # Only what this module can actually measure. It used to also report a single column, an
        # extractable file and no tables as passed — written as `pass_=True`, for a PDF that did
        # not exist yet. The rendered file is linted where it is rendered (`export/lint.ts`), and
        # the review rail shows that result in place of these once it has it.
        format_checks=[
            FormatCheck(id="pages", pass_=fits, message=page_msg),
            FormatCheck(
                id="file_name",
                pass_=bool(FILE_NAME.fullmatch(file_name)),
                message=file_name if FILE_NAME.fullmatch(file_name) else f"{file_name} isn't First-Last-CV-Company.pdf",
            ),
        ],
        score=score,
        best_score=best,
        parts=parts,
        suggested_skills=suggested_skills(cv, keywords),
        cv_version=cv.version,
    )


def _skill_like(term: str) -> bool:
    """A term a skills line can carry: not a trait, a field of study or a degree."""
    return not not_a_skill(term) and not looks_like_degree(term)


def suggested_skills(cv: MasterCV, keywords: list[AtsKeyword]) -> list[str]:
    """ATSC-07: keywords the CV backs in a line but doesn't list as a skill — one per skill, however
    the post spelled it ("REST APIs" and "RESTful APIs" were two suggestions on 14 Nov), and never a
    field of study or a trait ("Computer Science", "Engineering")."""
    out: list[str] = []
    seen: set[str] = set()
    for k in keywords:
        if not k.in_master_cv or _skill_for_term(cv, k.term) is not None:
            continue
        # 4 Dec (M10): backed by a skill the CV already lists ("Claude" for "LLM platforms"): the
        # skills line can carry it as that skill (`reconcile_skills`), so it is no new skill to add.
        if k.backed_by and any(text_has_term(skill_text(s), k.backed_by) for s in cv.skills):
            continue
        key = group_key(k.term)
        if not _skill_like(k.term) or key in seen:
            continue
        seen.add(key)
        out.append(k.term)
    return out


# ---------------------------------------------------------------------------
# ATSC-07 (14 Nov): the ATS score — five parts, in code, modelled on how a parser and a recruiter's
# keyword search read a CV. Coverage alone (what this module measured before) says whether the
# words are there; a recruiter also asks where they are, whether the CV is for this role, and
# whether it parses. Each part says why it scored what it did.

PART_MAX = {"keywords": 45.0, "evidence": 20.0, "alignment": 15.0, "structure": 10.0, "length": 10.0}
# A methodology is softer evidence than a named skill or tool: a parser matches it, a recruiter
# discounts it. Required still counts double, as in `ats_coverage`.
CATEGORY_WEIGHT = {"methodology": 0.75}
# More than this and a term reads as stuffing to the human who sees the CV after the parser.
MAX_REPEATS = 4


def _weighted(keywords: list[AtsKeyword], hit) -> float:  # noqa: ANN001 — a predicate on a keyword
    total = got = 0.0
    for k in keywords:
        w = (2.0 if k.weight == "required" else 1.0) * CATEGORY_WEIGHT.get(k.category or "", 1.0)
        total += w
        got += w if hit(k) else 0.0
    return 1.0 if total == 0 else got / total


def _occurrences(text: str, term: str) -> int:
    return len(re.findall(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", text.lower()))


def title_grade(title: str, headline: str | None, summary: str) -> tuple[float | None, str]:
    """How plainly the CV says it is for this role, 0–100, and why (20 Nov).

    Graded as resume-matcher's `compute_ats_score` grades it (Apache-2.0, see NOTICE): 100 when
    the role is in the headline, 75 when it is in the summary, otherwise half the share of the
    role's words that appear in either. "The role" is what the title is about (`title_tokens`:
    no level, no brackets, one spelling per word), so "Senior Data Analyst (Hybrid)" is in a
    headline that reads "Data analyst".

    It was the share of words alone, which put a headline naming the role level with a summary
    that happened to use its words in passing — a recruiter's eye goes to the headline first.
    None when the title has no words to look for: there is nothing to measure.
    """
    wanted = sorted(title_tokens(title))
    if not wanted:
        return None, "The job title has no words to look for"

    def has(text: str, word: str) -> bool:
        # Read the way the title was: "ML Engineer" in a headline is "machine learning engineer"
        # to `title_tokens`, so a headline repeating the post's title has every word it wants.
        return word in title_tokens(text) or text_has_term(text, word)

    role = " ".join(wanted)
    if headline and all(has(headline, w) for w in wanted):
        return 100.0, f"The role ({role}) is in your headline"
    if summary and all(has(summary, w) for w in wanted):
        return 75.0, f"The role ({role}) is in your summary, not your headline"
    top = f"{headline or ''}\n{summary}"
    found = [w for w in wanted if has(top, w)]
    share = len(found) / len(wanted)
    if not found:
        return 0.0, f"None of the role's words ({', '.join(wanted)}) in your headline or summary"
    return 50.0 * share, f"{len(found)} of {len(wanted)} of the role's words ({', '.join(wanted)}) in your headline or summary"


def ats_score(
    doc: TailoredCV, cv: MasterCV, keywords: list[AtsKeyword], *, job: Job, fits: bool, file_ok: bool, text: str | None = None
) -> tuple[float, float, list[AtsPart]]:
    """The score, the best this CV could score with every keyword it backs placed, and the parts.

    20 Nov: a part that can't be measured is None, and the score is the measured parts' points
    over their own weight, scaled to 100 (resume-matcher's `compute_ats_score`, Apache-2.0). A
    post that names no keywords used to give the keywords part full marks — 45 points for a
    measurement nobody made, on exactly the posts where WERA knows least. Each part's `max` is
    its weight rescaled, so the card's "points / max" still adds up to the score and to 100.
    """
    bullets = {i.role_id: [b.text for b in i.bullets] for s in doc.sections for i in s.items}
    bullet_text = "\n".join(t for texts in bullets.values() for t in texts)
    # 6 Dec: by month, a year-only start read as its January ("2025" against "2025-02").
    latest = max(cv.experience, key=lambda r: ym_bounds(r.start) or "", default=None)
    latest_text = "\n".join(bullets.get(latest.id, [])) if latest else ""

    keyword_share: float | None = _weighted(keywords, lambda k: k.matched) if keywords else None
    best_share = _weighted(keywords, lambda k: k.matched or k.in_master_cv) if keywords else None
    shown = [k for k in keywords if k.matched and k.weight == "required"] or [k for k in keywords if k.matched]
    evidence: float | None
    if not keywords:
        evidence, evidence_why = None, "Not measured: the post names no keywords to show in your work."
    elif not shown:
        evidence, evidence_why = 0.0, "None of the post's keywords is on the CV yet."
    else:
        in_lines = sum(text_has_ask(bullet_text, k.term, k.any_of) for k in shown) / len(shown)
        in_latest = sum(text_has_ask(latest_text, k.term, k.any_of) for k in shown) / len(shown)
        evidence = 0.75 * in_lines + 0.25 * in_latest
        evidence_why = f"{round(in_lines * len(shown))} of {len(shown)} matched {'required ' if shown[0].weight == 'required' else ''}keywords shown in a line of work, not only the skills list"

    has_summary = bool(doc.summary.text.strip())
    grade, grade_why = title_grade(job.title, cv.person.headline, doc.summary.text)
    # The title is 10 of this part's 15 and a summary the other 5. A title with no words leaves
    # the summary to measure, so the part is the summary alone rather than unmeasured.
    alignment = (10 * grade / 100 + (5 if has_summary else 0)) / 15 if grade is not None else (1.0 if has_summary else 0.0)
    alignment_why = f"{grade_why}; {'a' if has_summary else 'no'} summary"

    sections = {"summary": has_summary, "experience": any(s.kind == "experience" for s in doc.sections),
                "education": bool(cv.education), "skills": bool(doc.skills)}  # fmt: skip
    structure = (2 * sum(sections.values()) + (2 if file_ok else 0)) / 10
    missing = [name for name, ok in sections.items() if not ok]
    structure_why = ("Every section present" if not missing else f"Missing: {', '.join(missing)}") + (
        "" if file_ok else "; file name not First-Last-CV-Company"
    )

    text = text if text is not None else tailored_text(doc, cv)
    stuffed = [k.term for k in keywords if _occurrences(text, k.term) > MAX_REPEATS]
    # 6 Dec: the 15-skill cap is for a single list. Skills in the person's own groups are read a
    # group at a time, the way they laid them out, and a long list there isn't keyword spam.
    few = len(doc.skills) <= MAX_SKILLS or bool(doc.skill_groups)
    length = ((5 if fits else 0) + (3 if not stuffed else 0) + (2 if few else 0)) / 10
    length_why = ", ".join(
        [("fits the page budget" if fits else "over the page budget"),
         (f"{', '.join(stuffed)} repeated more than {MAX_REPEATS} times" if stuffed else "no keyword repeated to excess"),
         (f"{len(doc.skills)} skills listed" + (f" in {len(doc.skill_groups)} groups" if doc.skill_groups else "" if few else f", more than {MAX_SKILLS}"))]
    )  # fmt: skip

    shares: dict[str, float | None] = {"keywords": keyword_share, "evidence": evidence, "alignment": alignment, "structure": structure, "length": length}  # fmt: skip
    labels = {"keywords": "Keywords", "evidence": "Shown in your work", "alignment": "Aimed at this role", "structure": "Sections and format", "length": "Length and density"}  # fmt: skip
    hits = sum(k.matched for k in keywords)
    whys = {
        "keywords": f"{hits} of {len(keywords)} of the post's keywords on the CV"
        if keywords
        else "Not measured: the post names no keywords.",
        "evidence": evidence_why,
        "alignment": alignment_why,
        "structure": structure_why,
        "length": length_why,
    }
    scored = sum(PART_MAX[pid] for pid, share in shares.items() if share is not None)
    scale = 100.0 / scored  # structure and length are always measured, so never zero
    weight = {pid: (PART_MAX[pid] * scale if shares[pid] is not None else 0.0) for pid in PART_MAX}
    parts = [
        AtsPart(
            id=pid,  # type: ignore[arg-type] — PART_MAX's keys are AtsPart's ids
            label=labels[pid],
            points=None if (share := shares[pid]) is None else js_round(weight[pid] * share * 10) / 10,
            max=js_round(weight[pid] * 10) / 10,
            detail=whys[pid],
        )
        for pid in PART_MAX
    ]
    score = js_round(sum(p.points or 0.0 for p in parts))
    best = score
    if keyword_share is not None and best_share is not None:
        best = js_round(score + weight["keywords"] * (best_share - keyword_share))
    return float(score), float(best), parts


# ---------------------------------------------------------------------------
# ATSC-08 (20 Nov): the job ad beside the CV, after resume-matcher's `jd-comparison-view`
# (Apache-2.0, see NOTICE). Each of the post's keywords is highlighted where it is, on both
# pages, by the matcher every number on the ATS card comes from.


def display_text(text: str) -> str:
    """A page as the side-by-side view shows it, and as `term_spans` reads it: one spelling per
    character (`vocab.normalise_text`) line by line, single spaces, no blank lines.

    Normalised before it is shown, rather than mapped back afterwards, because the matcher reads
    the normalised form: a span on this text is a span on what was matched. And it keeps
    `term_spans` exact — this text with its line breaks read as spaces *is* `normalise_text` of
    it, which is what `text_has_term` searches.
    """
    lines = (normalise_text(line) for line in unicodedata.normalize("NFKC", text).splitlines())
    return "\n".join(line for line in lines if line)


_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_MARKS = re.compile(r"\*\*|__|`")
_MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)
_MD_BULLET = re.compile(r"^\s*[*+-]\s+", re.M)


def ad_text(markdown: str | None) -> str:
    """A post's description as plain text: Markdown's links, emphasis and heading marks taken
    out, list items kept as "• ". Every mark it removes is punctuation, which the matcher reads
    as a word boundary already, so no keyword is found or lost by it."""
    text = _MD_LINK.sub(r"\1", markdown or "")
    text = _MD_BULLET.sub("• ", _MD_HEADING.sub("", text))
    return display_text(_MD_MARKS.sub("", text))


def _searchable(text: str) -> tuple[str, list[int], list[int]]:
    """`text` as `text_has_term` searches it — lower case, one spelling per word — with where
    each of its characters came from: `[lo[i], hi[i])` in `text`.

    `_one_spelling` turns "modelling" into "modeling", so the searched text is not the shown
    text character for character, and a span found in one has to be carried back to the other.
    A respelt word maps as a whole, which is all a match can touch: the boundary keeps a match
    from starting or ending inside a word.
    """
    lowered = text.lower()
    if len(lowered) != len(text):  # "İ" lowers to two characters; per character keeps the count
        lowered = "".join(c.lower()[:1] for c in text)
    out: list[str] = []
    lo: list[int] = []
    hi: list[int] = []
    at = 0
    for m in vocab._SPELLING_RE.finditer(lowered):
        out.append(lowered[at : m.start()])
        lo.extend(range(at, m.start()))
        hi.extend(range(at + 1, m.start() + 1))
        new = vocab._SPELLINGS[m.group(1)]
        out.append(new)
        lo.extend([m.start()] * len(new))
        hi.extend([m.end()] * len(new))
        at = m.end()
    out.append(lowered[at:])
    lo.extend(range(at, len(lowered)))
    hi.extend(range(at + 1, len(lowered) + 1))
    return "".join(out), lo, hi


def term_spans(text: str, term: str) -> list[AtsSpan]:
    """Every place `vocab.text_has_term(text, term)` would match, as spans in `text`.

    The same aliases, in the same order of rules — ambiguous words only as the post wrote them,
    proper nouns only capitalised, everything else by `_alias_re` on the lower-cased text — so
    this finds a span exactly when `text_has_term` says the term is there. `text` is expected in
    `display_text`'s form; `tests/test_compare.py` holds the two to the same answers.
    """
    flat = text.replace("\n", " ")
    hay, lo, hi = _searchable(flat)
    own = set(vocab._reductions(vocab.normalise_term(term))[:2])
    found: set[tuple[int, int]] = set()
    for alias in vocab.aliases_for(term):
        if alias in vocab.AMBIGUOUS_ALIASES and alias not in own:
            continue
        if alias in vocab.CASE_SENSITIVE_ALIASES:
            # Its groups are the boundary characters either side; the word is between them.
            for m in vocab._proper_noun_re(alias).finditer(flat):
                found.add((m.end(1), m.start(2)))
        else:
            for m in vocab._alias_re(alias).finditer(hay):
                found.add((lo[m.start()], hi[m.end() - 1]))
    # One span per place: where aliases overlap ("rest api" inside "rest apis"), the longest.
    out: list[AtsSpan] = []
    for start, end in sorted(found, key=lambda p: (p[0], -p[1])):
        if out and start < out[-1].end:
            continue
        out.append(AtsSpan(start=start, end=end))
    return out


def ask_spans(text: str, term: str, any_of: list[str] | None = None) -> list[AtsSpan]:
    """4 Dec (M10): `term_spans` for a whole ask — the term and each of the post's alternatives
    for it — so a grouped keyword is highlighted wherever `vocab.text_has_ask` would match it.
    Overlaps resolved as `term_spans` resolves them: the earlier start, then the longer."""
    found = sorted({(s.start, s.end) for t in (term, *(any_of or [])) for s in term_spans(text, t)}, key=lambda p: (p[0], -p[1]))
    out: list[AtsSpan] = []
    for start, end in found:
        if out and start < out[-1].end:
            continue
        out.append(AtsSpan(start=start, end=end))
    return out


def _shown_via(cv_text: str, keyword: AtsKeyword) -> str | None:
    """The alternative that matched a grouped ask on the page, when the term itself didn't:
    "Anthropic" for "LLM platforms" (4 Dec, M10). None when the term is on the page as written."""
    if not keyword.any_of or text_has_term(cv_text, keyword.term):
        return None
    return next((m for m in keyword.any_of if text_has_term(cv_text, m)), None)


def compare(job: Job, keywords: list[AtsKeyword], cv_text: str, *, master: str) -> AtsCompare:
    """The side-by-side view of a pack: its ATS report's keywords, found on the ad, on `cv_text`
    (the text that report measures — the CV file's) and on `master` (`vocab.master_cv_text`).

    Each keyword's status is measured again here, by the spans themselves, rather than copied
    from the stored report — so a keyword is green exactly when it is highlighted on the CV. The
    two only differ when the matcher has learnt a spelling since the report was stored: the live
    check on 20 Nov found "Financial Modeling", "comps" and "PitchBook" unmatched on packs
    measured that morning, before their synonym groups existed. `stale` says so, and the card
    catches up on the pack's next edit (`Store._measure_ats`).
    """
    job_text = ad_text(job.description_md)
    cv_text = display_text(cv_text)
    rows: list[CompareKeyword] = []
    measured: list[AtsKeyword] = []
    for k in keywords:
        cv_spans = ask_spans(cv_text, k.term, k.any_of)
        # 4 Dec (M10): backed through an alternative or an equivalent counts as in the master CV
        # (`vocab.backed_by`), so "LLM platforms" is "could add" to a CV building on Claude, not
        # "need new experience". `matched` stays the spans: the words a parser finds on the page.
        # 6 Dec: or the report's own credit for a shown skill under the CV's name (`_skill_credit`)
        # where the page still backs the term — "unit testing" for "automated testing" has no span.
        via = backed_by(k.term, k.any_of, master)
        credited = k.matched and not cv_spans and backed_by(k.term, k.any_of, cv_text) is not None
        now = k.model_copy(update={"matched": bool(cv_spans) or credited, "in_master_cv": via is not None})
        measured.append(now)
        rows.append(
            CompareKeyword(
                term=k.term,
                weight=k.weight,
                status="matched" if now.matched else "in_cv" if now.in_master_cv else "missing",
                job_spans=ask_spans(job_text, k.term, k.any_of),
                cv_spans=cv_spans,
                any_of=k.any_of,
                backed_by=_shown_via(cv_text, k) if now.matched else (via if via != k.term else None),
            )
        )
    return AtsCompare(
        job_text=job_text,
        cv_text=cv_text,
        keywords=rows,
        coverage=ats_coverage(measured),
        potential_coverage=ats_coverage([k.model_copy(update={"matched": k.matched or k.in_master_cv}) for k in measured]),
        description_status=job.description_status,
        stale=any((a.matched, a.in_master_cv) != (b.matched, b.in_master_cv) for a, b in zip(keywords, measured, strict=True)),
    )


def _num(n: float) -> str:
    """Numbers as JavaScript prints them: 2.0 → "2", 1.3 → "1.3"."""
    return str(int(n)) if float(n).is_integer() else str(n)
