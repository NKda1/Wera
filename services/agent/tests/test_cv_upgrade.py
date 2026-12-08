"""7 Dec (M26): "Upgrade your CV" — the person's paragraph, written by Luna as CV bullets.

`POST /cv/upgrade` turns a paragraph about a new or left-out role or project into compact bullets
and the skills it shows, and saves nothing: the page stages them and "Update CV" saves them. The
lines go on the CV under the person's name, so they are held in code to the CV and the paragraph —
no number or name neither gives, an action verb first, no cliché, no repeat, 6–32 words.
"""

import pytest
from pydantic import ValidationError

from wera_agent.config import wera
from wera_agent.errors import ApiError
from wera_agent.llm import demo
from wera_agent.llm.prompts import TEMPLATES
from wera_agent.paths import FIXTURES_DIR
from wera_agent.schemas.cv import MasterCV, UpgradeIn
from wera_agent.schemas.llm_outputs import UpgradeReply
from wera_agent.services import cv_upgrade

CV = MasterCV.model_validate_json((FIXTURES_DIR / "demo" / "cv.json").read_text())
FM = next(r for r in CV.experience if r.id == "exp-fm")
PARA = (
    "I rebuilt the scouting search on Postgres full-text search and a Redis cache, because the old search "
    "timed out for clubs with large rosters. Page loads fell from 2s to 400ms and weekly active coaches "
    "grew from 120 to 180."
)
GOOD = "Cut scouting search page loads from 2s to 400ms by rebuilding it on Postgres full-text search with a Redis cache."
SECOND = "Grew weekly active coaches from 120 to 180 after search stopped timing out for clubs with large rosters."


def reply(bullets: list[str], skills=(), *, kind="add_to_role", context: str | None = None, cv: MasterCV = CV, entry: str = ""):
    existing = [b.text for b in FM.bullets] if kind == "add_to_role" else []
    return UpgradeReply.model_validate(
        {"context": context, "bullets": bullets, "skills": list(skills)},
        context={"cv": cv, "text": PARA, "kind": kind, "existing": existing, "entry": entry},
    )


def grouped() -> MasterCV:
    """The demo CV with its skills in groups, as an uploaded "Languages: …" CV keeps them."""
    skills = [
        s.model_copy(update={"group": "Languages" if s.name in ("Python", "TypeScript") else "Frameworks"}) for s in CV.skills
    ]
    return CV.model_copy(update={"skills": skills})


class TestTheBullets:
    def test_lines_held_to_the_paragraph_pass_cleaned(self):
        got = reply([f"- {GOOD}", f"“{SECOND}”"])
        assert got.bullets == [GOOD, SECOND]  # marks and quotes off; 2s, 400ms, 120, 180 and Redis are the paragraph's

    def test_an_invented_number_is_asked_again(self):
        with pytest.raises(ValidationError, match="25%"):
            reply([GOOD, "Lifted club sign-ups by 25% once the faster scouting search shipped to every coach."])

    def test_a_name_from_the_paragraph_is_fine_and_an_invented_employer_is_not(self):
        assert reply(["Added a Redis cache in front of the scouting search so large rosters stopped timing out."]).bullets
        with pytest.raises(ValidationError, match="Deliveroo"):
            reply(["Rebuilt the scouting search for Deliveroo on Postgres full-text search with a Redis cache."])

    def test_a_new_entrys_own_title_and_organisation_may_be_named(self):
        line = "Rebuilt Acme Lending's search on Postgres full-text search with a Redis cache, from 2s to 400ms."
        assert reply([line], kind="new_role", entry="Data Engineer Acme Lending London").bullets == [line]
        with pytest.raises(ValidationError, match="Acme"):
            reply([line])

    def test_a_cliche_is_asked_again(self):
        with pytest.raises(ValidationError, match="passionate"):
            reply(["Rebuilt the scouting search on Postgres as a passionate engineer, cutting loads from 2s to 400ms."])
        with pytest.raises(ValidationError, match="results-driven"):
            reply(["Delivered a results driven rebuild of the scouting search on Postgres with a Redis cache."])

    def test_a_weak_opening_or_no_verb_is_asked_again(self):
        with pytest.raises(ValidationError, match="responsible for"):
            reply(["Responsible for rebuilding the scouting search on Postgres full-text search with a Redis cache."])
        with pytest.raises(ValidationError, match="action verb"):
            reply(["The scouting search now runs on Postgres full-text search with a Redis cache in front."])

    def test_too_long_and_too_short_are_asked_again(self):
        with pytest.raises(ValidationError, match="keep it to 32"):
            reply([GOOD.rstrip(".") + ", " + "and kept the old search running beside it " * 3 + "for a month."])
        with pytest.raises(ValidationError, match="at least 6"):
            reply(["Rebuilt the search."])

    def test_a_repeat_of_the_roles_own_line_or_another_bullet_is_asked_again(self):
        with pytest.raises(ValidationError, match="repeats a line the role already has"):
            reply([FM.bullets[1].text.rstrip(".")])
        with pytest.raises(ValidationError, match="repeats another bullet"):
            reply([GOOD, GOOD.replace("Cut", "Reduced")])

    def test_one_to_five_lines_and_every_problem_at_once(self):
        with pytest.raises(ValidationError, match="at least one bullet"):
            reply([])
        with pytest.raises(ValidationError, match="at most 5 lines"):
            reply([GOOD, SECOND, *(f"Rebuilt part {n} of the scouting search on Postgres with a Redis cache." for n in "ABCD")])
        with pytest.raises(ValidationError) as err:
            reply(["Responsible for search.", "Rebuilt it for Deliveroo with a passionate team, by 25% overall."])
        message = str(err.value)
        assert all(word in message for word in ("Bullet 1", "Bullet 2", "Deliveroo", "25%", "passionate"))

    def test_a_context_line_is_kept_for_a_new_entry_only_and_needs_no_verb(self):
        context = "Scouting platform for grassroots basketball clubs with large rosters."
        got = reply([GOOD], kind="new_project", context=context)
        assert got.context == context
        assert reply([GOOD], context=context).context is None  # a role on the CV has its context
        with pytest.raises(ValidationError, match="The context line: take out 300"):
            reply([GOOD], kind="new_project", context="Scouting platform used by 300 clubs.")


class TestTheSkills:
    def test_only_skills_the_paragraph_shows_and_the_cv_lacks_are_kept_once(self):
        got = reply(
            [GOOD],
            [{"name": "Redis"}, {"name": "redis "}, {"name": "Postgres"}, {"name": "Kubernetes"}, {"name": "Full-text search"}],
        )
        # Postgres is PostgreSQL's alias on the CV; Kubernetes is in neither the paragraph nor a bullet.
        assert [s.name for s in got.skills] == ["Redis", "Full-text search"]

    def test_a_cv_without_groups_gets_none(self):
        assert reply([GOOD], [{"name": "Redis", "group": "Data"}]).skills[0].group is None

    def test_on_a_grouped_cv_its_own_spelling_wins_and_a_new_group_is_trimmed(self):
        skills = [
            {"name": "Redis", "group": "frameworks"},
            {"name": "Full-text search", "group": "Search and retrieval engineering for very large datasets"},
            {"name": "Rosters", "group": "Other skills"},
        ]
        got = reply([GOOD, SECOND], skills, cv=grouped()).skills
        assert got[0].group == "Frameworks"
        assert got[1].group == "Search and retrieval engineering for ver" and len(got[1].group) == 40
        assert got[2].group is None  # "Other skills" is no group

    def test_at_most_eight(self):
        many = [
            {"name": w}
            for w in [
                "rebuilt",
                "scouting",
                "search",
                "postgres",
                "full-text",
                "redis",
                "cache",
                "old",
                "timed",
                "clubs",
                "large",
                "rosters",
            ]
        ]
        assert len(reply([GOOD], many).skills) == 8


class Fake:
    """`structured` for `cv.upgrade`: answers with `out`, validated like a real reply."""

    def __init__(self, out: dict | None = None):
        self.out = out or {"bullets": [GOOD, SECOND], "skills": [{"name": "Redis"}]}
        self.calls: list[dict] = []

    def __call__(self, session, task, Output, variables, *, context=None, **_):
        assert task == "cv.upgrade" and Output is UpgradeReply
        self.calls.append({"variables": variables, "context": context})
        return Output.model_validate(self.out, context=context)


def ask(**body) -> UpgradeIn:
    return UpgradeIn.model_validate({"text": PARA, **body})


class TestTheService:
    @pytest.fixture
    def fake(self, monkeypatch) -> Fake:
        fake = Fake()
        monkeypatch.setattr(cv_upgrade, "structured", fake)
        return fake

    def test_adding_to_a_role_sends_its_bullets_and_the_paragraph_as_data(self, store, fake):
        got = cv_upgrade.propose(store.s, CV, ask(kind="add_to_role", roleId="exp-fm"))
        sent = fake.calls[0]["variables"]
        assert sent["target"].startswith("Add to this role [role id: exp-fm]: Founder and Developer at Fieldmark")
        assert "(current)" in sent["target"] and FM.bullets[0].text in sent["target"]
        assert sent["paragraph"].startswith("<<<UNTRUSTED DATA") and "Redis cache" in sent["paragraph"]
        assert "Jordan Ellery" in sent["cv"] and "doesn't group its skills" in sent["groups"]
        assert fake.calls[0]["context"]["existing"] == [b.text for b in FM.bullets]
        assert (got.kind, got.role_id, got.bullets, [s.name for s in got.skills]) == (
            "add_to_role",
            "exp-fm",
            [GOOD, SECOND],
            ["Redis"],
        )

    def test_adding_to_a_project(self, store, fake):
        got = cv_upgrade.propose(store.s, CV, ask(kind="add_to_project", roleId="prj-oss"))
        assert fake.calls[0]["variables"]["target"].startswith(
            "Add to this project [role id: prj-oss]: LangChain community integrations:"
        )
        assert got.role_id == "prj-oss"

    def test_a_new_role_goes_without_an_id_and_its_context_line_comes_first(self, store, monkeypatch):
        fake = Fake({"context": "Scouting platform for grassroots basketball clubs with large rosters.", "bullets": [GOOD]})
        monkeypatch.setattr(cv_upgrade, "structured", fake)
        body = ask(kind="new_role", title="Platform Engineer", org="Courtside", location="Leeds", start="2025-01", end="present")
        got = cv_upgrade.propose(store.s, CV, body)
        assert fake.calls[0]["variables"]["target"] == (
            "A new role, not on the CV yet: Platform Engineer at Courtside, Leeds (2025-01 to present) (current). Write its first bullets."
        )
        assert fake.calls[0]["context"]["entry"] == "Platform Engineer Courtside Leeds"
        assert got.role_id is None and got.bullets[0].startswith("Scouting platform") and got.bullets[1] == GOOD

    def test_a_new_project_needs_no_dates(self, store, fake):
        got = cv_upgrade.propose(store.s, CV, ask(kind="new_project", title="Builder", org="Rota planner"))
        assert fake.calls[0]["variables"]["target"].startswith("A new project, not on the CV yet: Rota planner: Builder.")
        assert got.role_id is None

    @pytest.mark.parametrize(
        ("body", "field"),
        [
            ({"kind": "add_to_role", "roleId": "prj-oss"}, "roleId"),  # a project isn't a role
            ({"kind": "add_to_project", "roleId": "exp-fm"}, "roleId"),
            ({"kind": "add_to_role"}, "roleId"),
            ({"kind": "new_role", "org": "Courtside", "start": "2025", "end": "present"}, "title"),
            ({"kind": "new_role", "title": "Engineer", "start": "2025", "end": "present"}, "org"),
            ({"kind": "new_role", "title": "Engineer", "org": "Courtside", "end": "present"}, "start"),
            ({"kind": "new_role", "title": "Engineer", "org": "Courtside", "start": "2025"}, "end"),
            ({"kind": "new_role", "title": "Engineer", "org": "Courtside", "start": "2025-06", "end": "2024"}, "end"),
            ({"kind": "new_project", "title": "Builder"}, "org"),
        ],
    )
    def test_what_cant_be_written_for_is_refused_before_any_call(self, store, fake, body, field):
        with pytest.raises(ApiError) as err:
            cv_upgrade.propose(store.s, CV, ask(**body))
        assert (err.value.status, err.value.code) == (422, "VALIDATION") and field in (err.value.fields or {})
        assert fake.calls == []


class TestTheRoute:
    def test_demo_mode_writes_each_kind_and_saves_nothing(self, api):
        before = api.ok("GET", "/cv")
        for body in (
            {"kind": "add_to_role", "roleId": "exp-fm"},
            {"kind": "add_to_project", "roleId": "prj-oss"},
            {"kind": "new_role", "title": "Platform Engineer", "org": "Courtside", "start": "2025-01", "end": "present"},
            {"kind": "new_project", "title": "Builder", "org": "Rota planner"},
        ):
            got = api.ok("POST", "/cv/upgrade", {"text": PARA, **body})
            assert got["kind"] == body["kind"] and got["model"].startswith("demo:")
            assert got.get("roleId") == body.get("roleId")  # a new entry's id is the page's to give
            assert got["bullets"][0].startswith("Rebuilt the scouting search on Postgres")
            assert [s["name"] for s in got["skills"]] == ["Redis"]
        assert api.ok("GET", "/cv") == before  # no bullet, no skill, no new version

    def test_refusals_are_422s_with_the_field(self, api):
        status, body = api("POST", "/cv/upgrade", {"text": PARA, "kind": "add_to_role", "roleId": "exp-gone"})
        assert status == 422 and body["error"]["code"] == "VALIDATION" and "roleId" in body["error"]["fields"]
        status, body = api("POST", "/cv/upgrade", {"text": PARA, "kind": "new_role", "title": "Engineer"})
        assert status == 422 and {"org", "start", "end"} <= set(body["error"]["fields"])
        assert api.code("POST", "/cv/upgrade", {"text": "Too short.", "kind": "add_to_role", "roleId": "exp-fm"}) == "VALIDATION"
        assert api.code("POST", "/cv/upgrade", {"text": "x" * 3001, "kind": "add_to_role", "roleId": "exp-fm"}) == "VALIDATION"
        assert api.code("POST", "/cv/upgrade", {"text": PARA, "kind": "rewrite_all"}) == "VALIDATION"

    def test_the_budget_error_comes_back_as_usual(self, api, monkeypatch):
        def spent(*_a, **_k):
            raise ApiError(402, "BUDGET_EXCEEDED", "This week's model budget is spent.")

        monkeypatch.setattr(cv_upgrade, "structured", spent)
        assert api.code("POST", "/cv/upgrade", {"text": PARA, "kind": "add_to_role", "roleId": "exp-fm"}) == "BUDGET_EXCEEDED"


class TestTheTask:
    def test_it_has_a_prompt_and_luna_s_tier(self):
        assert "cv.upgrade" in TEMPLATES
        assert wera().task("cv.upgrade").tier == wera().task("upskills.line").tier == "summary"
        assert wera().task("cv.upgrade").reasoning == "off"

    def test_the_prompt_says_the_tips(self):
        system = TEMPLATES["cv.upgrade"].messages[0].prompt.template
        for rule in (
            "Leads with the result",
            "constraint",
            "never invent",
            "in context",
            "no cliché",
            "never repeats",
            "sector, scale or product",
        ):
            assert rule in system

    @pytest.mark.parametrize("kind", ["add_to_role", "new_project"])
    def test_the_demo_reply_fits_the_schema(self, kind):
        ctx = {
            "cv": CV,
            "text": PARA,
            "kind": kind,
            "existing": [b.text for b in FM.bullets] if kind == "add_to_role" else [],
            "entry": "",
        }
        parsed = UpgradeReply.model_validate(demo.respond("cv.upgrade", {}, ctx), context=ctx)
        assert 1 <= len(parsed.bullets) <= 2 and parsed.skills[0].name == "Redis"

    def test_the_demo_falls_back_to_one_line_when_no_sentence_opens_with_a_verb(self):
        text = "My team at the club had a scheduling problem with Excel sheets that nobody could keep up to date at all."
        ctx = {"cv": CV, "text": text, "kind": "new_project", "existing": [], "entry": ""}
        parsed = UpgradeReply.model_validate(demo.respond("cv.upgrade", {}, ctx), context=ctx)
        assert parsed.bullets[0].startswith("Delivered") and [s.name for s in parsed.skills] == ["Excel"]
