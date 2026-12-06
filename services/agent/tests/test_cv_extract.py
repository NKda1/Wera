"""Reading a CV without a model (CV-03).

Two things are under test here, and the second matters more than the first.

The first is that a conventionally laid out CV comes out right: the roles, the dates, the
bullets, the skills. Those tests are ordinary.

The second is **declining**. This parser is allowed to be wrong in ways a person will notice
and correct — that is what the CV-03 review step is for — but it is not allowed to be
confidently wrong in ways they won't. A two-column PDF whose Experience section extracted as
interleaved nonsense must reach the model, not arrive as a CV with no jobs in it. The decline
tests are the ones to keep if the rest are ever rewritten.
"""

import pytest

from wera_agent.domain import cv_build, cv_extract

CLEAN = """\
Jordan Ellery
Computer science graduate interested in distributed systems
London, United Kingdom
jordan.ellery@example.com | +44 7700 900123
linkedin.com/in/jordan-ellery | github.com/jellery

Summary
Backend-leaning graduate with one internship and a side project in production.

Experience

Software Engineering Intern, Monzo Bank — London
Jun 2025 - Sep 2025
• Built an internal service for reconciling card settlements.
• Added integration tests to the payments pipeline.

Teaching Assistant, University of Leeds
Oct 2024 – May 2025
• Ran weekly lab sessions on algorithms for 30 first-year students.

Projects

Ferry — a real-time transit tracker
2024 - 2025
• Go backend with a Postgres read model.

Education

BSc Computer Science, University of Leeds
Sept 2022 — Jul 2025

Skills
Python, Go, TypeScript, PostgreSQL
Testing: pytest, Playwright

Languages
English (native)
German (B2)
"""


def read(text: str) -> cv_extract.Extraction:
    return cv_extract.extract(text)


def names(cv) -> list[str]:
    """A parsed CV's skill names (6 Dec: each skill is a name and its group now)."""
    return [s.name for s in cv.skills]


class TestACleanCv:
    """The case that has to need no model at all, because it is most of them."""

    def test_is_read_without_declining(self):
        assert read(CLEAN).decline is None

    def test_splits_title_from_employer(self):
        roles = read(CLEAN).cv.experience
        assert [(r.title, r.org) for r in roles] == [
            ("Software Engineering Intern", "Monzo Bank"),
            ("Teaching Assistant", "University of Leeds"),
        ]

    def test_keeps_the_location_off_the_employer(self):
        assert read(CLEAN).cv.experience[0].location == "London"

    def test_reads_dates_through_cv_build(self):
        cv = cv_build.to_master_cv(read(CLEAN).cv, version=1)
        assert (cv.experience[0].start, cv.experience[0].end) == ("2025-06", "2025-09")

    def test_keeps_bullets_separate_and_in_order(self):
        bullets = read(CLEAN).cv.experience[0].bullets
        assert len(bullets) == 2
        assert bullets[0].startswith("Built an internal service")

    def test_a_project_name_is_the_org_so_the_id_reads(self):
        # `cv_build` builds the id from `org`, and `prj-ferry` is the readable id a guard
        # violation has to show a person. A project is written "Name — what it is", which is
        # the opposite order to a job.
        cv = cv_build.to_master_cv(read(CLEAN).cv, version=1)
        assert cv.projects[0].id == "prj-ferry"

    def test_reads_education_with_its_dates(self):
        cv = cv_build.to_master_cv(read(CLEAN).cv, version=1)
        assert (cv.education[0].degree, cv.education[0].institution) == (
            "BSc Computer Science",
            "University of Leeds",
        )

    def test_flattens_skills_across_layouts(self):
        skills = names(read(CLEAN).cv)
        assert "Python" in skills and "Playwright" in skills

    def test_drops_a_skills_label_rather_than_storing_it(self):
        # "Testing: pytest, Playwright" — the label is the CV's own category, not a skill.
        assert "Testing" not in names(read(CLEAN).cv)

    def test_reads_spoken_languages_with_levels(self):
        assert [(x.name, x.level) for x in read(CLEAN).cv.languages] == [
            ("English", "native"),
            ("German", "B2"),
        ]

    def test_takes_the_headline_from_under_the_name(self):
        assert read(CLEAN).cv.headline == "Computer science graduate interested in distributed systems"

    def test_keeps_links(self):
        labels = {x.label for x in read(CLEAN).cv.links}
        assert labels == {"LinkedIn", "GitHub"}


class TestContactDetails:
    """CV-06/PRIV-01: an email, phone or street number is stored separately and never becomes
    part of the CV — including by accident, as a stray fragment of a name or a city."""

    def test_the_email_never_reaches_a_field(self):
        assert "jordan.ellery@example.com" not in read(CLEAN).cv.model_dump_json()

    def test_the_phone_number_never_reaches_a_field(self):
        assert "900123" not in read(CLEAN).cv.model_dump_json()

    def test_the_name_is_not_contaminated_by_the_contact_line(self):
        assert read(CLEAN).cv.name == "Jordan Ellery"


class TestLayoutsItStillReads:
    """Variations that are common enough that falling back on them would waste the exercise."""

    def test_headings_in_capitals(self):
        assert read(CLEAN.replace("Experience", "EXPERIENCE")).decline is None

    def test_a_date_on_the_same_line_as_the_header(self):
        text = CLEAN.replace(
            "Software Engineering Intern, Monzo Bank — London\nJun 2025 - Sep 2025",
            "Software Engineering Intern, Monzo Bank — Jun 2025 - Sep 2025",
        )
        role = read(text).cv.experience[0]
        assert (role.title, role.org) == ("Software Engineering Intern", "Monzo Bank")

    def test_hyphen_bullets(self):
        assert len(read(CLEAN.replace("• ", "- ")).cv.experience[0].bullets) == 2

    def test_bullets_written_as_plain_lines(self):
        assert len(read(CLEAN.replace("• ", "")).cv.experience[0].bullets) == 2

    def test_a_following_header_is_not_swallowed_as_a_bullet(self):
        # The failure this guards: an unmarked line is ambiguous between "a bullet of the role
        # above" and "the title of the role below", and reading it the wrong way loses a whole
        # job. A date range arriving two lines later is what settles it.
        assert len(read(CLEAN.replace("• ", "")).cv.experience) == 2

    def test_education_with_no_dates_at_all(self):
        text = CLEAN.replace(
            "BSc Computer Science, University of Leeds\nSept 2022 — Jul 2025", "BSc Computer Science, University of Leeds"
        )
        cv = read(text).cv
        assert cv is not None, "a degree written without years is ordinary, not a reason for a model"
        assert cv.education[0].institution == "University of Leeds"

    def test_a_heading_with_a_year_in_it_is_an_entry_not_a_heading(self):
        # "Education 2021-2024" is a line in someone's CV, not a section break.
        assert cv_extract._heading("Education 2021-2024") is None


DENSE = """\
OLIVER TAYLOR
London, UK • +44 7700 900077 • oliver.taylor@email.com • linkedin.com/in/oliver-taylor
EDUCATION
University of Cambridge Oct 2023 - Jun 2026
BA (Hons) in Computer Science, Cambridge, UK
First Class Honours expected (Current average: 78%)
Relevant Modules: Advanced Algorithms, Optimising Compilers, Distributed Systems,
Machine Learning
TECHNICAL SKILLS
Languages: Python, Java, C++, TypeScript, Go
PROFESSIONAL EXPERIENCE
Software Engineering Intern - DeepMind Matrix Lab Jun 2025 - Sep 2025
• Refactored a high-throughput internal data pipeline using Go and gRPC, lowering overhead by
22%.
• Containerized legacy execution microservices with Docker.
PROJECTS
Type-Inferred Custom Programming Language Compiler - OCaml, LLVM Academic Project
• Designed a functional language compiler featuring a custom Hindley-Milner type inference
system.
High-Availability Distributed Key-Value Store - Python, Raft Consensus Personal Project
• Implemented the Raft consensus algorithm from scratch in Python.
HONOURS & AWARDS
• Trinity College Academic Scholarship, awarded for performance in the Tripos (2024)
"""


class TestADenseOnePageLayout:
    """The conventions a real graduate CV actually uses, each of which broke this once.

    Dates right-aligned onto the header line, the institution and the degree on separate lines,
    bullets wrapped by the PDF extractor, long project titles, and a section heading made of two
    words that appear nowhere as a phrase.
    """

    def test_it_is_read_without_a_model(self):
        assert read(DENSE).decline is None

    def test_an_all_caps_name_is_still_a_name(self):
        assert read(DENSE).cv.name == "OLIVER TAYLOR"

    def test_a_right_aligned_date_is_taken_off_the_header(self):
        role = read(DENSE).cv.experience[0]
        assert (role.title, role.org) == ("Software Engineering Intern", "DeepMind Matrix Lab")

    def test_a_degree_written_under_its_institution_is_one_entry(self):
        # "University of Cambridge <dates>" / "BA (Hons) in Computer Science" is two lines and
        # one qualification. Read as two entries it yields a degree called "University of
        # Cambridge", which is why an unsplittable education entry otherwise declines.
        education = read(DENSE).cv.education
        assert len(education) == 1
        assert education[0].institution == "University of Cambridge"
        assert education[0].degree.startswith("BA (Hons) in Computer Science")

    def test_a_note_under_a_degree_does_not_become_a_degree(self):
        # "Relevant Modules: Advanced Algorithms, Optimising Compilers, …" splits on its commas
        # convincingly enough to look like an entry, and "Systems" is a company word.
        assert [e.degree for e in read(DENSE).cv.education] == [read(DENSE).cv.education[0].degree]

    def test_a_wrapped_bullet_is_rejoined_rather_than_split_in_two(self):
        bullets = read(DENSE).cv.experience[0].bullets
        assert len(bullets) == 2
        assert bullets[0].endswith("lowering overhead by 22%.")

    def test_a_long_project_title_is_a_header_not_a_bullet(self):
        # 86 characters. A length cap tuned for job titles swallowed this into the project above.
        projects = read(DENSE).cv.projects
        assert len(projects) == 2
        assert projects[1].org == "High-Availability Distributed Key-Value Store"

    def test_a_heading_made_of_two_section_words_is_still_a_heading(self):
        # "HONOURS & AWARDS" matches no heading phrase, and missing it put an awards list into
        # Projects as three more projects.
        assert cv_extract._heading("HONOURS & AWARDS") == "interests"
        assert len(read(DENSE).cv.projects) == 2

    def test_a_labelled_skills_line_still_yields_the_skills(self):
        assert {"Python", "Java", "C++", "TypeScript", "Go"} <= set(names(read(DENSE).cv))


class TestWhenItDeclines:
    """The important half. Each of these would otherwise produce a confident, wrong CV."""

    def test_a_two_column_scramble_reaches_the_model(self):
        # What a PDF extractor does to two columns: the Experience heading survives, its
        # content does not. Handing this back with no jobs in it is the worst outcome.
        scrambled = """\
Jordan Ellery
London, United Kingdom

Experience
Monzo Bank Python Go London Leeds
settlements reconciliation algorithms labs

Education
BSc Computer Science
"""
        assert "no datable entries" in read(scrambled).decline

    def test_a_cv_with_no_headings_reaches_the_model(self):
        assert read("Jordan Ellery\nI worked at Monzo from 2024 to 2025 doing backend work.").decline

    def test_a_cv_with_no_name_reaches_the_model(self):
        assert "no name" in read(CLEAN.replace("Jordan Ellery\n", "")).decline

    def test_an_empty_document_reaches_the_model(self):
        assert read("").decline is not None

    def test_a_declined_extraction_carries_no_cv(self):
        # The caller branches on `cv is not None`, so a decline that also returned a partial CV
        # would silently skip the fallback.
        assert read("").cv is None


class TestAmbiguity:
    """A guess is recorded as a guess. It is not a decline: the person confirms the proposal
    either way (CV-03), and one uncertain header is a poor reason to pay for the whole CV."""

    def test_an_unreadable_header_is_flagged(self):
        text = CLEAN.replace("Software Engineering Intern, Monzo Bank — London", "Vortex, Pinnacle")
        assert read(text).ambiguous

    def test_a_readable_header_is_not_flagged(self):
        assert read(CLEAN).ambiguous == []

    def test_flagging_does_not_prevent_a_result(self):
        text = CLEAN.replace("Software Engineering Intern, Monzo Bank — London", "Vortex, Pinnacle")
        assert read(text).cv is not None


class TestTheParsePath:
    """`store.parse_cv_text` has to actually use this — the saving is the point."""

    def test_a_clean_cv_costs_no_llm_call(self, store, monkeypatch):
        """The point of the whole module. An ordinary CV reaches no model at all."""
        from wera_agent.services import store as store_module

        def refuse(*a, **kw):
            raise AssertionError("an ordinary CV should not reach a model")

        monkeypatch.setattr(store_module, "structured", refuse)
        cv = store.parse_cv_text(CLEAN).cv
        assert cv.person.name == "Jordan Ellery"
        assert [r.org for r in cv.experience] == ["Monzo Bank", "University of Leeds"]

    def test_the_ids_still_come_from_cv_build(self, store):
        cv = store.parse_cv_text(CLEAN).cv
        ids = [b.id for r in cv.experience for b in r.bullets]
        assert len(ids) == len(set(ids))
        assert all(b.id.startswith(r.id) for r in cv.experience for b in r.bullets)

    def test_a_cv_it_cannot_read_is_handed_to_the_model(self, store, monkeypatch):
        """The fallback is the whole safety net: if declining stopped routing to `cv.parse`,
        every CV this parser can't read would fail instead of costing one call."""
        from wera_agent.services import store as store_module

        asked: list[str] = []
        real = store_module.structured

        def spy(session, task, Output, variables, **kw):
            asked.append(task)
            return real(session, task, Output, variables, **kw)

        monkeypatch.setattr(store_module, "structured", spy)
        prose = (
            "Jordan Ellery\n"
            "I worked at Monzo Bank from 2024 to 2025 on backend services, mostly Python and Go, "
            "after graduating from the University of Leeds with a degree in computer science. "
            "Before that I was a teaching assistant running algorithms labs for first-year students.\n"
        )
        from wera_agent.errors import ApiError

        # The demo responder can't read flowing prose either, so this still fails — but it
        # fails *after* reaching `cv.parse`, which is the routing this test is about.
        with pytest.raises(ApiError):
            store.parse_cv_text(prose)
        assert asked == ["cv.parse"]

    def test_a_document_with_no_text_is_still_refused(self, store):
        from wera_agent.errors import ApiError

        with pytest.raises(ApiError):
            store.parse_cv_text("   ")


# A UK law graduate's CV, as its text comes out of the PDF. Its roles sit under "LEGAL EXPERIENCE",
# a heading with a word of its own in front, which was read as a continuation of Education: the
# three jobs became degrees, and the skills went missing with them.
LAW_CV = """\
ELEANOR VANCE
London, United Kingdom | +44 (0) 7700 900412 | eleanor.vance@example.co.uk | linkedin.com/in/eleanor-vancelaw
PERSONAL STATEMENT
Detail-oriented UK Law Graduate (LLB First Class Honours) currently completing an LLM in Corporate & Commercial Law while preparing to sit the Solicitors Qualifying Examination (SQE1). Brings one year of hands-on corporate law firm experience supporting M&A transactions, due diligence exercises, and commercial contract reviews.
EDUCATION & PROFESSIONAL QUALIFICATIONS
LLM in Corporate & Commercial Law — University College London (UCL), London Sept 2025 – Present
Current Grade Average: Distinction (74%). Key modules: Mergers & Acquisitions, International Commercial Arbitration, Corporate Finance, and Governance & Compliance.
LLB (Hons) Law (Qualifying Law Degree) — University of Bristol, Bristol Sept 2021 – June 2024
Achieved First Class Honours (72%). Awarded the Faculty Prize for Commercial Law (78%) and Distinction in Company Law (75%).
LEGAL EXPERIENCE
Corporate Paralegal / Legal Assistant — Ashford & Mercer LLP (City Corporate Practice), London July 2024 – Aug 2025
• Assisted fee-earners across 12 mid-market M&A and private equity transactions valued between £5m and £45m.
• Drafted and proofread ancillary transaction documents, including board minutes and shareholder resolutions.
Pro Bono Student Legal Advisor — University of Bristol Law Clinic, Bristol Oct 2023 – May 2024
• Conducted initial client interviews for local start-ups and social enterprises.
Summer Vacation Scheme Student — Vanguard Commercial Law LLP, Birmingham June 2023 (2 Weeks)
• Completed seat rotations in Corporate Finance and Commercial Dispute Resolution.
POSITIONS OF RESPONSIBILITY & EXTRA-CURRICULAR
Commercial Awareness Officer — University of Bristol Law Society Sept 2022 – June 2023
• Organised weekly commercial briefings and hosted panel workshops with City solicitors.
KEY SKILLS & COMPETENCIES
Legal & Technical: Corporate Due Diligence, Document Drafting & Proofreading, Companies House Filings, Completion Management.
Software & Languages: Microsoft Office Suite (Advanced Word Track Changes, Excel, PowerPoint), iManage DMS; English (Native), French (Conversational).
"""


class TestHeadingsWithAWordOfTheirOwn:
    def test_a_heading_with_a_word_in_front_is_still_a_heading(self):
        assert cv_extract._heading("LEGAL EXPERIENCE") == "experience"
        assert cv_extract._heading("KEY SKILLS & COMPETENCIES") == "skills"
        assert cv_extract._heading("POSITIONS OF RESPONSIBILITY & EXTRA-CURRICULAR") == "interests"

    def test_a_long_line_that_mentions_experience_is_not_a_heading(self):
        assert cv_extract._heading("Gained a great deal of practical hands on experience") is None

    def test_a_single_month_is_the_date_of_a_short_placement(self):
        text = CLEAN.replace(
            "Teaching Assistant, University of Leeds\nOct 2024 – May 2025",
            "Summer Vacation Scheme Student — Vanguard Commercial Law LLP, Birmingham June 2023 (2 Weeks)",
        )
        roles = read(text).cv.experience
        placement = next(role for role in roles if role.org.startswith("Vanguard"))
        assert (placement.title, placement.start, placement.end) == ("Summer Vacation Scheme Student", "June 2023", "June 2023")

    def test_a_bare_year_at_the_end_of_a_sentence_is_not_a_date(self):
        assert cv_extract.SINGLE_DATE.search("Built the reporting pipeline that shipped in 2024") is None


class TestTheLawGraduateCv:
    def test_all_three_roles_are_read_as_jobs_and_not_as_degrees(self):
        result = read(LAW_CV)
        assert result.decline is None
        assert [role.org for role in result.cv.experience] == [
            "Ashford & Mercer LLP (City Corporate Practice)",
            "University of Bristol Law Clinic",
            "Vanguard Commercial Law LLP",
        ]
        assert [entry.institution for entry in result.cv.education] == [
            "University College London (UCL)",
            "University of Bristol",
        ]

    def test_the_skills_under_their_heading_are_kept(self):
        assert {"Corporate Due Diligence", "Completion Management"} <= set(names(read(LAW_CV).cv))
        assert "Document Drafting & Proofreading" in names(read(LAW_CV).cv)  # 32 characters, under the 40 ceiling


# ---- skills, 1 Dec ----------------------------------------------------------------------------
#
# The local account's master CV v10, v11 and v12 were imported with no skills at all, and v13 with
# its skills cut up inside brackets. All four were read here, without a model. These pin the fixes.

# The same law CV, but as its text really comes out of the two-page PDF: wrapped where the page
# wrapped it, with the page footer on each page. This is the text v12 and v13 were read from.
LAW_CV_AS_EXTRACTED = """\
ELEANOR VANCE
London, United Kingdom | +44 (0) 7700 900412 | eleanor.vance@example.co.uk | linkedin.com/in/eleanor-vancelaw
PERSONAL STATEMENT
Detail-oriented UK Law Graduate (LLB First Class Honours) currently completing an LLM in Corporate &
Commercial Law while preparing to sit the Solicitors Qualifying Examination (SQE1).
EDUCATION & PROFESSIONAL QUALIFICATIONS
LLM in Corporate & Commercial Law — University College London (UCL), LondonSept 2025 – Present
Current Grade Average: Distinction (74%). Key modules: Mergers & Acquisitions, International
Commercial Arbitration, Corporate Finance, and Governance & Compliance.
LLB (Hons) Law (Qualifying Law Degree) — University of Bristol, Bristol Sept 2021 – June 2024
Achieved First Class Honours (72%). Awarded the Faculty Prize for Commercial Law (78%) and
Distinction in Company Law (75%).
LEGAL EXPERIENCE
Corporate Paralegal / Legal Assistant — Ashford & Mercer LLP (City Corporate
Practice), London
July 2024 – Aug 2025
Assisted fee-earners across 12 mid-market M&A and private equity transactions valued between £5m
and £45m, managing virtual data rooms (HighQ) and compiling comprehensive due diligence reports.
Pro Bono Student Legal Advisor — University of Bristol Law Clinic, Bristol Oct 2023 – May 2024
Conducted initial client interviews for local start-ups and social enterprises seeking guidance on
commercial leases, intellectual property protection, and incorporation structures.
References available upon request Page 1 of 2
Summer Vacation Scheme Student — Vanguard Commercial Law LLP,
Birmingham
June 2023 (2 Weeks)
Completed seat rotations in Corporate Finance and Commercial Dispute Resolution, drafting a case
chronology and reviewing commercial supply agreements for unfair contract terms.
POSITIONS OF RESPONSIBILITY & EXTRA-CURRICULAR
Commercial Awareness Officer — University of Bristol Law Society Sept 2022 – June 2023
Organised weekly commercial briefings and hosted panel workshops with City solicitors to help 150+
students develop practical commercial acumen for training contract applications.
KEY SKILLS & COMPETENCIES
Legal & Technical: Corporate Due Diligence, Document Drafting & Proofreading, Companies House
Filings, Completion Management, Legal Research (Lexis+, Westlaw UK,
Practical Law), Virtual Data Rooms (HighQ, Intralinks).
Software & Languages: Microsoft Office Suite (Advanced Word Track Changes, Excel, PowerPoint),
iManage DMS; English (Native), French (Conversational).
References available upon request Page 2 of 2
"""

# A reconstruction of v10's shape (the original file is gone; the details are invented): a
# graduate CV whose Key Skills are "Label: sentence" rows. Under the 16 Nov parser "Key Skills" was
# no heading at all, so the rows became notes on the degree above and vanished with them; under
# the 29 Nov parser the heading was found but every row was too long to be a skill. Zero both ways.
GRAD_CV = """\
Abena Mensah
Law Graduate (LLB) | Current postgraduate student at The University of Law
London | 07700 900321 | abena.mensah@example.com
EDUCATION
[LLB (Hons) Law] – University of East Anglia 2022 – 2025
Legal Clinic Volunteer – UEA Law Clinic [October 2023]
KEY SKILLS
• Customer service: Confident handling queues and resolving order issues in busy venues.
• Teamwork: Worked across rotating agency teams, adapting to new systems every week.
• Cash handling: Processed card and cash transactions accurately during peak periods.
WORK EXPERIENCE
Festival & Bar Staff (Agency) – HAP Solutions Group 2024 – Present
• Delivered drink service in high-volume festival bar operations, managing queues during peak periods.
Warehouse Operative – Amazon, Norwich 2023 – 2024
• Sorted and processed high volumes of parcels in line with daily targets.
Sales Assistant – JD Sports Brent Cross, London 2021 – 2022
• Assisted customers with purchases and product queries; operated tills and processed sales accurately.
"""


def skills_of(section: str) -> list[str]:
    """The skills `_read_skills` takes from a Skills section's text."""
    return [s.name for s in cv_extract._read_skills(section.splitlines())[0]]


class TestTheZeroSkillImports:
    """v10–v12: a CV that lists skills must never come back with none."""

    def test_label_sentence_rows_yield_their_labels(self):
        result = read(GRAD_CV)
        assert result.decline is None
        assert names(result.cv) == ["Customer service", "Teamwork", "Cash handling"]

    def test_the_law_cv_as_extracted_keeps_its_skills(self):
        skills = names(read(LAW_CV_AS_EXTRACTED).cv)
        assert {"Corporate Due Diligence", "Completion Management", "iManage DMS"} <= set(skills)

    def test_a_page_footer_is_not_the_references_heading(self):
        # "References available upon request Page 1 of 2" opened a References section, and the job
        # on page 2 fell into it and was dropped.
        orgs = [role.org for role in read(LAW_CV_AS_EXTRACTED).cv.experience]
        assert "Vanguard Commercial Law LLP" in orgs

    def test_skills_it_cannot_read_go_to_the_model_rather_than_to_nothing(self):
        text = CLEAN.replace(
            "Python, Go, TypeScript, PostgreSQL\nTesting: pytest, Playwright",
            "Strong analytical and communication skills developed over several years of customer-facing work.",
        )
        result = read(text)
        assert result.cv is None
        assert "skills" in result.decline

    def test_a_cv_with_no_skills_anywhere_is_still_read(self):
        # The decline is for skills that were listed and lost, not for a CV that lists none.
        text = CLEAN.replace("Skills\nPython, Go, TypeScript, PostgreSQL\nTesting: pytest, Playwright\n", "")
        result = read(text)
        assert result.decline is None
        assert names(result.cv) == []

    def test_a_skills_row_under_another_section_is_found_when_nothing_else_is(self):
        # A skills heading this module doesn't know leaves its rows in the section above.
        text = CLEAN.replace("Skills\nPython, Go, TypeScript, PostgreSQL\nTesting: pytest, Playwright\n", "").replace(
            "• Ran weekly lab sessions on algorithms for 30 first-year students.",
            "• Ran weekly lab sessions on algorithms for 30 first-year students.\nTechnical Skills: Python, Go",
        )
        assert names(read(text).cv) == ["Python", "Go"]

    def test_the_parse_path_saves_them(self, store, monkeypatch):
        from wera_agent.services import store as store_module

        def refuse(*a, **kw):
            raise AssertionError("this CV should be read without a model")

        monkeypatch.setattr(store_module, "structured", refuse)
        cv = store.parse_cv_text(GRAD_CV).cv
        assert [s.name for s in cv.skills] == ["Customer service", "Teamwork", "Cash handling"]


class TestSkillsHeadingVariants:
    @pytest.mark.parametrize(
        "heading",
        [
            "Skills & Interests",
            "Skills, Activities & Interests",
            "Interests & Skills",
            "Technical Skills",
            "Key Skills",
            "Core Competencies",
            "IT Skills",
            "Software",
            "KEY SKILLS & COMPETENCIES",
            "Languages and Skills",
        ],
    )
    def test_each_names_the_skills_section(self, heading):
        assert cv_extract._heading(heading) == "skills"
        text = CLEAN.replace("Skills\nPython, Go", f"{heading}\nPython, Go")
        assert {"Python", "Go"} <= set(names(read(text).cv))

    def test_additional_information_is_a_section(self):
        assert cv_extract._heading("Additional Information") == "additional"

    def test_a_job_title_starting_with_software_is_not_a_heading(self):
        assert cv_extract._heading("Software Engineer") is None
        assert cv_extract._heading("IT Support Technician") is None

    def test_experience_and_skills_is_still_experience(self):
        assert cv_extract._heading("Experience & Skills") == "experience"

    def test_interests_rows_under_a_mixed_heading_are_not_skills(self):
        text = CLEAN.replace(
            "Skills\nPython, Go, TypeScript, PostgreSQL\nTesting: pytest, Playwright",
            "Skills, Activities & Interests\nSkills: Python, Go\nInterests: Running, Chess",
        )
        assert names(read(text).cv) == ["Python", "Go"]

    def test_labelled_rows_under_additional_information(self):
        text = CLEAN.replace(
            "Skills\nPython, Go, TypeScript, PostgreSQL\nTesting: pytest, Playwright",
            "Additional Information\n"
            "IT: Microsoft Word, Excel, PowerPoint\n"
            "Skills: Customer service, Cash handling\n"
            "Languages: English (Native), Twi (Conversational)\n"
            "Interests: Netball, gospel choir\n"
            "Full UK driving licence held since 2021.",
        ).replace("Languages\nEnglish (native)\nGerman (B2)\n", "")
        cv = read(text).cv
        assert names(cv) == ["Microsoft Word", "Excel", "PowerPoint", "Customer service", "Cash handling"]
        assert [(x.name, x.level) for x in cv.languages] == [("English", "Native"), ("Twi", "Conversational")]


class TestBracketAwareSplitting:
    def test_a_bracketed_list_stays_with_its_skill(self):
        # v13 had "Legal Research (Lexis+", "Westlaw UK" and "Practical Law)".
        assert skills_of("Legal Research (Lexis+, Westlaw UK, Practical Law), Excel") == [
            "Legal Research (Lexis+, Westlaw UK, Practical Law)",
            "Excel",
        ]

    def test_square_and_curly_brackets_too(self):
        assert skills_of("Cloud [AWS, GCP], Config {YAML, TOML}") == ["Cloud [AWS, GCP]", "Config {YAML, TOML}"]

    def test_a_bracket_wrapped_onto_the_next_line_is_rejoined(self):
        assert skills_of("Legal & Technical: Legal Research (Lexis+, Westlaw UK,\nPractical Law), Drafting.") == [
            "Legal Research (Lexis+, Westlaw UK, Practical Law)",
            "Drafting",
        ]

    def test_a_labelled_row_wrapped_mid_skill_is_rejoined(self):
        # v13 had "Companies House" and "Filings" as two skills.
        assert skills_of("Legal: Corporate Due Diligence, Companies House\nFilings, Completion Management.") == [
            "Corporate Due Diligence",
            "Companies House Filings",
            "Completion Management",
        ]

    def test_a_one_per_line_list_is_not_joined(self):
        assert skills_of("Python\nGo\nSQL") == ["Python", "Go", "SQL"]

    def test_the_length_limit_ignores_the_bracketed_detail(self):
        # 71 characters in all; "Microsoft Office Suite" is the skill and it is short.
        assert skills_of("Microsoft Office Suite (Advanced Word Track Changes, Excel, PowerPoint)") == [
            "Microsoft Office Suite (Advanced Word Track Changes, Excel, PowerPoint)"
        ]

    def test_a_sentence_is_still_not_a_skill(self):
        assert skills_of("Experienced in leading cross-functional teams across three continents") == []

    @pytest.mark.parametrize("term", ["C/C++", "CI/CD", "TCP/IP", "A/B testing", "UI/UX", "PL/SQL"])
    def test_a_slash_between_short_tokens_is_part_of_the_name(self, term):
        assert skills_of(f"Python, {term}, Docker") == ["Python", term, "Docker"]

    def test_a_slash_between_words_still_separates(self):
        assert skills_of("HTML/CSS, Word / Excel") == ["HTML", "CSS", "Word", "Excel"]


class TestSpokenLanguagesInSkills:
    def test_languages_with_a_level_move_out_of_skills(self):
        # v13 listed "English (Native)" and "French (Conversational)" as skills.
        cv = read(LAW_CV_AS_EXTRACTED).cv
        assert not any("English" in s or "French" in s for s in names(cv))
        assert [(x.name, x.level) for x in cv.languages] == [("English", "Native"), ("French", "Conversational")]

    def test_programming_languages_under_a_languages_label_stay_skills(self):
        found, spoken = cv_extract._read_skills(["Languages: Python, Go"])
        skills = [s.name for s in found]
        assert (skills, spoken) == (["Python", "Go"], [])

    def test_a_mixed_languages_row_is_split_by_item(self):
        found, spoken = cv_extract._read_skills(["Languages: Python, French, Spanish (B2)"])
        skills = [s.name for s in found]
        assert skills == ["Python"]
        assert [(x.name, x.level) for x in spoken] == [("French", ""), ("Spanish", "B2")]

    def test_a_skill_with_a_level_is_not_a_language(self):
        found, spoken = cv_extract._read_skills(["Excel (Advanced), Python (Proficient)"])
        skills = [s.name for s in found]
        assert (skills, spoken) == (["Excel (Advanced)", "Python (Proficient)"], [])

    def test_a_language_off_the_list_is_known_by_its_level(self):
        found, spoken = cv_extract._read_skills(["Customer Service, Luganda (Native)"])
        skills = [s.name for s in found]
        assert skills == ["Customer Service"]
        assert [(x.name, x.level) for x in spoken] == [("Luganda", "Native")]

    def test_a_languages_section_of_programming_languages_is_skills(self):
        text = CLEAN.replace("Languages\nEnglish (native)\nGerman (B2)", "Languages\nPython, Java, Rust")
        cv = read(text).cv
        assert {"Java", "Rust"} <= set(names(cv))
        assert cv.languages == []

    def test_a_languages_section_on_one_line_is_split(self):
        text = CLEAN.replace("English (native)\nGerman (B2)", "English (Native), Yoruba (Fluent)")
        assert [(x.name, x.level) for x in read(text).cv.languages] == [("English", "Native"), ("Yoruba", "Fluent")]


# ---- the user's own CV, 6 Dec -----------------------------------------------------------------
#
# Read into a damaged master CV: the Kenya role filed as a bullet of the ITU job (seasons were no
# date), the EuroScout project's bracketed comma lost and a wrapped bullet read as a project of its
# own, ".NET" stored as "NET", the skill categories thrown away, and every year padded to a month.
# The text is as unpdf extracts it: one line per PDF line.

NYGEL_CV = """\
Nygel Mbithi
London, UK (now Geneva) · nygelkitheka@gmail.com · +44 7754 612636 · github.com/NKda1 · linkedin.com/in/nygel-mbithi
SUMMARY
AI and software engineer and Computer Science graduate (BSc Hons, Brunel University London,
2026) building agentic AI systems and backend services in Python, TypeScript and C#. Currently at
the International Telecommunication Union in Geneva, shipping AI tooling used by 100+ member
states, and the builder and owner of a production web platform with 100+ active users.
EXPERIENCE
AI Intern, International Telecommunication Union (ITU), Geneva 2025 to Present
• Built a meeting transcription pipeline that turns intergovernmental sessions of up to 4 hours into
timestamped, speaker-attributed transcripts in under 15 minutes, by combining FFmpeg and
Whisper in Python with ITU's in-house BigBlueButton meeting platform; used by 100+ ITU member
states to support global ICT standards work.
• Developed an automated key-term extraction agent for ITU-T Recommendations, cutting the
manual effort of finding and extracting terms, by building it in C# and .NET within one of ITU's
flagship AI projects alongside senior engineers.
Intern, Permanent Mission of Kenya to the UN, Geneva Summer 2025
• Organised bilateral ICT policy meetings and supported Kenya's envoy at the AI and WSIS+20
summits, and liaised with the ITU to secure Kenya's representation in multilateral negotiations.
Contractor, Communications & Power Industries (CPI) Feb 2025
• Configured and deployed server racks, networking and audiovisual infrastructure for mission-critical
installations under strict deadlines.
Governance Analyst (Virtual Internship), Goldman Sachs, Remote Aug 2024
• Audited enterprise password security with Hashcat and wrote policy recommendations to
strengthen it.
SKILLS
Languages: Python, TypeScript, JavaScript, SQL, C#
Frameworks: FastAPI, Node.js, .NET, React, Next.js
AI & agents: LangChain, Pydantic, Whisper, Ollama, Claude Code, Codex
Infrastructure: Docker, Kubernetes, CI/CD, Git, GitHub, Postman, unit testing
Data: PostgreSQL, SQLite, Redis
PROJECTS
EuroScout Pro, full-stack scouting platform (live, private repo)
• Built and run a recruitment platform connecting American football players and coaches with clubs
across Europe, live in production with 100+ active users, owning architecture, backend, frontend
and deployment in TypeScript and PostgreSQL.
• Designed the database schema, fixed post-launch data-migration bugs (type conversion,
constraints), and integrated Stripe payments, Postmark transactional email and Hudl film.
Wera Flow, agentic job-search assistant
• Built a multi-agent system that runs 5 agents across a 5-step pipeline, using HTTPX queries and a
Python ATS-matching engine to find roles that fit a user's CV.
EDUCATION
BSc (Hons) Computer Science, Brunel University London 2022 to 2026
"""


@pytest.fixture(scope="module")
def nygel():
    result = read(NYGEL_CV)
    assert result.decline is None, result.decline
    return cv_build.to_master_cv(result.cv, version=1)


class TestNygelsCv:
    def test_four_jobs_with_their_titles_employers_and_places(self, nygel):
        assert [(r.title, r.org, r.location) for r in nygel.experience] == [
            ("AI Intern", "International Telecommunication Union (ITU)", "Geneva"),
            ("Intern", "Permanent Mission of Kenya to the UN", "Geneva"),
            ("Contractor", "Communications & Power Industries (CPI)", None),
            ("Governance Analyst (Virtual Internship)", "Goldman Sachs", "Remote"),
        ]

    def test_a_year_stays_a_year_and_a_season_is_its_year(self, nygel):
        assert [(r.start, r.end) for r in nygel.experience] == [
            ("2025", "present"),
            ("2025", "2025"),
            ("2025-02", "2025-02"),
            ("2024-08", "2024-08"),
        ]
        assert (nygel.education[0].start, nygel.education[0].end) == ("2022", "2026")

    def test_each_job_keeps_its_own_whole_bullets(self, nygel):
        itu, kenya, cpi, gs = nygel.experience
        assert len(itu.bullets) == 2
        assert itu.bullets[0].text.endswith("used by 100+ ITU member states to support global ICT standards work.")
        assert "by combining FFmpeg and Whisper in Python" in itu.bullets[0].text
        assert itu.bullets[1].text.endswith("flagship AI projects alongside senior engineers.")
        assert [b.text for b in kenya.bullets] == [
            "Organised bilateral ICT policy meetings and supported Kenya's envoy at the AI and WSIS+20 summits, "
            "and liaised with the ITU to secure Kenya's representation in multilateral negotiations."
        ]
        assert cpi.bullets[0].text.endswith("installations under strict deadlines.")
        assert gs.bullets[0].text.endswith("policy recommendations to strengthen it.")

    def test_two_undated_projects_with_their_whole_bullets(self, nygel):
        assert [(p.org, p.title, p.start, p.end) for p in nygel.projects] == [
            ("EuroScout Pro", "full-stack scouting platform (live, private repo)", "", ""),
            ("Wera Flow", "agentic job-search assistant", "", ""),
        ]
        euro, wera = nygel.projects
        assert [b.text for b in euro.bullets] == [
            "Built and run a recruitment platform connecting American football players and coaches with clubs "
            "across Europe, live in production with 100+ active users, owning architecture, backend, frontend "
            "and deployment in TypeScript and PostgreSQL.",
            "Designed the database schema, fixed post-launch data-migration bugs (type conversion, constraints), "
            "and integrated Stripe payments, Postmark transactional email and Hudl film.",
        ]
        assert len(wera.bullets) == 1 and wera.bullets[0].text.endswith("find roles that fit a user's CV.")

    def test_skills_keep_their_groups_and_dot_net_its_dot(self, nygel):
        groups = {s.group for s in nygel.skills}
        assert groups == {"Languages", "Frameworks", "AI & agents", "Infrastructure", "Data"}
        assert [s.name for s in nygel.skills if s.group == "Frameworks"] == ["FastAPI", "Node.js", ".NET", "React", "Next.js"]
        assert [s.name for s in nygel.skills if s.group == "Data"] == ["PostgreSQL", "SQLite", "Redis"]
        assert "NET" not in {s.name for s in nygel.skills}
        assert nygel.languages == []

    def test_the_summary_and_the_education_are_whole(self, nygel):
        assert nygel.summary.text.startswith("AI and software engineer and Computer Science graduate (BSc Hons, Brunel")
        assert "London, 2026) building agentic AI systems" in nygel.summary.text
        assert nygel.summary.text.endswith("with 100+ active users.")
        assert [(e.degree, e.institution) for e in nygel.education] == [
            ("BSc (Hons) Computer Science", "Brunel University London")
        ]

    def test_the_person_and_no_contact_detail_in_the_cv(self, nygel):
        assert (nygel.person.name, nygel.person.location) == ("Nygel Mbithi", "London, UK (now Geneva)")
        blob = nygel.model_dump_json()
        assert "nygelkitheka@gmail.com" not in blob and "612636" not in blob

    def test_the_contact_details_are_read_from_the_header(self):
        assert cv_extract.contacts(NYGEL_CV) == ("nygelkitheka@gmail.com", "+44 7754 612636", "London, UK (now Geneva)")

    def test_the_parse_path_proposes_them_beside_the_cv_without_a_model(self, store, monkeypatch):
        from wera_agent.services import store as store_module

        def refuse(*a, **kw):
            raise AssertionError("this CV should not reach a model")

        monkeypatch.setattr(store_module, "structured", refuse)
        proposal = store.parse_cv_text(NYGEL_CV)
        assert len(proposal.cv.experience) == 4 and len(proposal.cv.projects) == 2
        assert proposal.contact.model_dump() == {
            "email": "nygelkitheka@gmail.com",
            "phone": "+44 7754 612636",
            "location": "London, UK (now Geneva)",
        }

    def test_it_saves_as_the_next_version(self, api):
        before = api.ok("GET", "/cv")["version"]
        body = api.ok("POST", "/cv/parse", {"text": NYGEL_CV})
        assert body["contact"]["email"] == "nygelkitheka@gmail.com"
        saved = api.ok("PUT", "/cv", body["cv"])
        assert saved["version"] == before + 1
        cv = api.ok("GET", "/cv")
        assert cv["experience"][1]["start"] == "2025" and cv["projects"][0]["end"] == ""
        assert {s["group"] for s in cv["skills"]} == {"Languages", "Frameworks", "AI & agents", "Infrastructure", "Data"}


class TestWrappedLines:
    def test_a_lower_case_line_under_an_unfinished_bullet_continues_it(self):
        assert cv_extract._wraps("Built a platform connecting players with clubs", "across Europe, live")

    def test_a_bullet_cut_on_a_joining_word_continues_onto_a_capital(self):
        assert cv_extract._wraps("by combining FFmpeg and", "Whisper in Python with ITU's platform")

    def test_a_finished_bullet_is_not_continued(self):
        assert not cv_extract._wraps("Shipped it.", "across Europe")
        assert not cv_extract._wraps("Shipped it (in production)", "and more")

    def test_a_capitalised_header_after_an_unfinished_bullet_is_still_a_header(self):
        assert not cv_extract._wraps("Built the scouting platform", "Wera Flow, agentic job-search assistant")
        assert not cv_extract._wraps("Built the scouting platform", "iOS Developer, Apple")

    def test_a_season_is_a_single_date(self):
        assert cv_extract.SINGLE_DATE.search("Intern, Mission, Geneva Summer of 2025").group("date") == "Summer of 2025"

    def test_a_dot_name_keeps_its_dot(self):
        assert [cv_extract._tidy(x) for x in (".NET", " .env.", "Python.", "...")] == [".NET", ".env", "Python", ""]
