"""UPSK-07 (21 Nov): which kind of role a job is, from its title.

A finance CV's Upskills listed C++ among its gaps, asked by quantitative roles — which sit between
finance and computer science. Each job now carries a role family, so a gap says who asks for it.
"""

import pytest

from wera_agent.domain.role_family import family_of, own_family


@pytest.mark.parametrize(
    ("title", "family"),
    [
        ("Quantitative Research Analyst - PIMCO", "quantitative"),
        ("Quant Developer", "quantitative"),
        ("Financial Engineer", "quantitative"),
        ("Etrading Product Analyst", "quantitative"),
        ("Investment Banking Analyst, M&A", "finance"),
        ("Equity Research Analyst", "finance"),
        ("Risk Analyst, Private Markets", "finance"),
        ("Financieel analist", "finance"),
        ("Data Scientist", "data"),
        ("AI Research Scientist", "data"),
        ("Graduate Software Engineer", "software"),
        ("Technology - Application Development, Summer Analyst", "software"),
        ("Trainee Solicitor", "legal"),
        ("Graduate Commercial Analyst", "consulting"),
        ("Listing Analyst intern", "other"),
    ],
)
def test_each_title_finds_its_family(title, family):
    assert family_of(title) == family


def test_the_persons_family_is_where_their_titles_fall():
    finance = ["Investment Banking Analyst", "Corporate Finance Analyst", "Equity Research Analyst", "Junior Financial Modeller"]
    assert own_family(finance) == "finance"
    assert own_family(["Graduate Software Engineer", "Backend Developer"]) == "software"
    assert own_family(["Data Scientist", "Backend Developer"]) is None  # an even split names no field


# ---- 19 Dec: suggesting the role families a CV fits (onboarding's "Roles you fit") ----

from wera_agent.domain.role_family import suggest  # noqa: E402
from wera_agent.schemas.cv import MasterCV  # noqa: E402


def a_cv(demo_cv: MasterCV, roles: list[str], projects: list[str] = (), degrees: list[str] = ()) -> MasterCV:
    """The demo CV with only these role, project and degree lines."""
    role, edu = demo_cv.experience[0], demo_cv.education[0]
    return demo_cv.model_copy(
        update={
            "experience": [role.model_copy(update={"id": f"r{i}", "title": t}) for i, t in enumerate(roles)],
            "projects": [role.model_copy(update={"id": f"p{i}", "title": t}) for i, t in enumerate(projects)],
            "education": [edu.model_copy(update={"id": f"e{i}", "degree": d}) for i, d in enumerate(degrees)],
        }
    )


def fits(cv: MasterCV) -> list[tuple[str, str, list[str]]]:
    return [(s.family, s.fit, s.evidence) for s in suggest(cv)]


class TestSuggest:
    def test_three_lines_make_a_strong_family_and_one_a_stretch(self, demo_cv):
        cv = a_cv(demo_cv, ["Software Engineer Intern", "Backend Developer"], degrees=["BSc Computer Science"])
        assert fits(cv) == [
            ("software", "strong", ["Software Engineer Intern", "Backend Developer", "BSc Computer Science"]),
            ("quantitative", "stretch", ["BSc Computer Science"]),
            ("data", "stretch", ["BSc Computer Science"]),
        ]

    def test_two_lines_make_a_good_family(self, demo_cv):
        cv = a_cv(demo_cv, [], projects=["Equity Research Analyst"], degrees=["BSc (Hons) Economics and Finance"])
        assert fits(cv) == [
            ("finance", "good", ["Equity Research Analyst", "BSc (Hons) Economics and Finance"]),
            ("quantitative", "stretch", ["BSc (Hons) Economics and Finance"]),
            ("data", "stretch", ["BSc (Hons) Economics and Finance"]),
            ("consulting", "stretch", ["BSc (Hons) Economics and Finance"]),
        ]

    def test_school_qualifications_suggest_no_graduate_family(self, demo_cv):
        # 20 Dec (beta): "A-Levels: Mathematics (A*) Economics (A) History (A)" suggested Quantitative, Data,
        # Software and Marketing roles to a finance graduate. School results describe the person, not the
        # graduate roles they fit.
        for school in ["A-Levels: Mathematics (A*) Economics (A) History (A)", "GCSEs: 9 subjects including Maths", "International Baccalaureate Diploma (38 points)", "BTEC Level 3 in Business", "High School Diploma"]:
            assert fits(a_cv(demo_cv, [], degrees=[school])) == [], school

    def test_one_role_alone_is_a_stretch(self, demo_cv):
        assert fits(a_cv(demo_cv, ["Staff Nurse"])) == [("health", "stretch", ["Staff Nurse"])]

    def test_lines_that_name_no_family_suggest_nothing(self, demo_cv):
        assert fits(a_cv(demo_cv, ["Shop Assistant"], degrees=["Diploma in Art"])) == []

    def test_the_same_title_twice_is_two_lines(self, demo_cv):
        cv = a_cv(demo_cv, ["Data Analyst", "Data Analyst"])
        assert fits(cv) == [("data", "good", ["Data Analyst", "Data Analyst"])]
