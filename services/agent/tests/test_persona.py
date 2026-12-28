"""PRF-07 (1 Dec): the Job Type QA. What a person says they want is kept per account, checked
against what WERA knows, and leans the profile it proposes from their CV."""

import typing

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect

from wera_agent.config import industries
from wera_agent.db.models import JobPreferencesRow, ProfileRow
from wera_agent.db.session import ACCOUNT_OWNED, owned, transaction
from wera_agent.domain.role_family import LABELS
from wera_agent.llm import prompts
from wera_agent.migrate import _config, upgrade
from wera_agent.schemas.persona import MAX_DEAL_BREAKERS, JobPreferences, RoleFamily
from wera_agent.services import persona
from wera_agent.services.store import Store

from .test_accounts import as_account, give_a_cv_and_profile

ANSWERS = {
    "families": ["finance", "legal"],
    "employmentTypes": ["graduate", "permanent"],
    "seniority": ["graduate", "entry"],
    "remote": "no_remote",
    "industries": ["financial-services", "legal"],
    "dealBreakers": ["Sales", "Commission only"],
    "countries": ["GB", "IE"],
    "relocate": True,
}


def refused(data: dict) -> str:
    with pytest.raises(ValidationError) as caught:
        JobPreferences.model_validate(data)
    return str(caught.value)


class TestTheAnswers:
    def test_every_question_can_be_skipped(self):
        empty = JobPreferences.model_validate({})
        assert empty.families == [] and empty.remote is None and empty.relocate is None
        assert empty.countries == [] and empty.deal_breakers == [] and empty.industries == []

    def test_a_full_set_of_answers_reads_and_is_tidied(self):
        prefs = JobPreferences.model_validate(
            {
                **ANSWERS,
                "industries": ["Legal", "legal ", "technology"],
                "dealBreakers": ["Sales", " sales ", "Commission  only"],
                "countries": ["gb", "GB", "ie"],
            }
        )
        assert prefs.industries == ["legal", "technology"]
        assert prefs.deal_breakers == ["Sales", "Commission only"]
        assert prefs.countries == ["GB", "IE"]

    def test_an_industry_not_in_industries_yaml_is_refused(self):
        assert "astrology" not in industries()
        assert "Not an industry WERA knows: astrology" in refused({"industries": ["legal", "astrology"]})

    def test_an_old_answer_in_nace_letters_reads_as_the_new_industries(self):
        """4 Dec (M15): answers saved before the list changed held NACE letters."""
        prefs = JobPreferences.model_validate({"industries": ["J", "k", "T", "Z"]})
        # J and K through the mapping table; T maps to nothing and Z is no section: both dropped.
        assert prefs.industries == ["technology", "telecoms", "media-publishing", "financial-services", "insurance"]

    def test_an_old_single_family_reads_as_a_list(self):
        """4 Dec (M15): an answer saved with one `family` loads as `families`."""
        assert JobPreferences.model_validate({"family": "legal"}).families == ["legal"]
        assert JobPreferences.model_validate({"family": None}).families == []
        assert JobPreferences.model_validate({"family": "law", "families": ["legal"]}).families == ["legal"]
        assert JobPreferences.model_validate({"families": ["legal", "finance", "legal"]}).families == ["legal", "finance"]
        assert "family" not in JobPreferences.model_validate({"family": "legal"}).model_dump(by_alias=True)

    def test_there_is_no_salary_question(self):
        # Removed 1 Dec: an old form that still sends one has it dropped, not stored.
        prefs = JobPreferences.model_validate(
            {"family": "legal", "salaryFloor": {"amount": 1, "currency": "GBP", "period": "year"}}
        )
        assert "salaryFloor" not in prefs.model_dump() and not hasattr(prefs, "salary_floor")

    def test_deal_breakers_are_short_and_few(self):
        assert f"at most {MAX_DEAL_BREAKERS}" in refused({"dealBreakers": [f"word{i}" for i in range(MAX_DEAL_BREAKERS + 1)]})
        assert "60 characters" in refused({"dealBreakers": ["x" * 61]})
        assert "can't be empty" in refused({"dealBreakers": [""]})

    def test_countries_have_the_profiles_limit(self):
        assert "at most 8 countries" in refused({"countries": ["GB", "IE", "FR", "DE", "NL", "BE", "ES", "IT", "PT"]})

    def test_only_known_choices_are_taken(self):
        refused({"families": ["astronaut"]})
        refused({"family": "astronaut"})
        refused({"employmentTypes": ["freelance"]})
        refused({"seniority": ["director"]})
        refused({"remote": "sometimes"})

    def test_the_families_are_the_role_families(self):
        """The web app gets the families as a type; they must be the ones Upskills uses (UPSK-07)."""
        assert set(typing.get_args(RoleFamily.__value__)) == set(LABELS)


def test_the_migration_makes_the_table_on_sqlite(tmp_path):
    from alembic import command

    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    engine = create_engine(url)
    try:
        columns = {c["name"]: c for c in inspect(engine).get_columns("job_preferences")}
        assert set(columns) == {"user_id", "data", "updated_at"}
        assert inspect(engine).get_pk_constraint("job_preferences")["constrained_columns"] == ["user_id"]
        command.downgrade(_config(url), "0022")
        assert "job_preferences" not in inspect(engine).get_table_names()
        command.upgrade(_config(url), "head")
        assert "job_preferences" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_row_belongs_to_one_account():
    assert JobPreferencesRow in ACCOUNT_OWNED


class TestTheApi:
    def test_not_answered_until_saved_then_round_trips(self, api):
        status, body = api("GET", "/persona")
        assert (status, body["error"]["code"]) == (404, "NOT_ANSWERED")

        saved = api.ok("PUT", "/persona", ANSWERS)
        assert saved["answeredAt"] and saved["families"] == ["finance", "legal"]
        assert api.ok("GET", "/persona") == saved

        # A second save replaces the first, whole.
        again = api.ok("PUT", "/persona", {"families": ["data"]})
        assert again["families"] == ["data"] and again["countries"] == [] and again["remote"] is None

    def test_a_bad_answer_is_refused_with_its_field(self, api):
        status, body = api("PUT", "/persona", {"industries": ["astrology"]})
        assert status == 422 and body["error"]["code"] == "VALIDATION"
        assert api.code("GET", "/persona") == "NOT_ANSWERED"

    def test_a_country_wera_does_not_search_cannot_be_added(self, api):
        status, body = api("PUT", "/persona", {"countries": ["AU"]})
        assert status == 422 and "countries" in body["error"]["fields"]

    def test_answered_at_is_set_by_the_agent(self, api):
        saved = api.ok("PUT", "/persona", {"answeredAt": "1999-01-01T00:00:00.000Z"})
        assert saved["answeredAt"] != "1999-01-01T00:00:00.000Z"

    def test_the_options_are_the_families_and_the_industries(self, api):
        options = api.ok("GET", "/persona/options")
        assert [f["key"] for f in options["families"]] == list(LABELS)
        assert {i["code"]: i["label"] for i in options["industries"]} == industries()

    def test_role_family_suggestions_need_a_cv(self, client):
        """19 Dec: "Roles you fit" reads the saved CV; an account without one is told so."""
        res = as_account(client, "nocv")("GET", "/persona/suggestions")
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "NOT_SEEDED"

    def test_role_family_suggestions_come_from_the_cv(self, api):
        suggestions = api.ok("GET", "/persona/suggestions")
        assert suggestions, "the demo CV names at least one family"
        assert set(suggestions[0]) == {"family", "label", "fit", "evidence"}
        assert suggestions[0]["fit"] in {"strong", "good", "stretch"}
        assert suggestions[0]["label"] == LABELS[suggestions[0]["family"]]

    def test_each_account_sees_only_its_own(self, client):
        ana, ben = as_account(client, "ana"), as_account(client, "ben")
        assert ana("PUT", "/persona", {"families": ["legal"]}).status_code == 200
        assert ben("GET", "/persona").status_code == 404
        assert ben("PUT", "/persona", {"families": ["health"]}).status_code == 200
        assert ana("GET", "/persona").json()["families"] == ["legal"]
        assert ben("GET", "/persona").json()["families"] == ["health"]
        assert as_account(client, None)("GET", "/persona").status_code == 404
        with transaction("ana") as session:
            assert owned(session, JobPreferencesRow).data["families"] == ["legal"]


class TestTheProposal:
    def test_the_answers_win_over_the_proposal(self, store):
        before = store.get_profile()
        persona.save(store.s, JobPreferences.model_validate(ANSWERS), store.now)
        result = store.generate_profile()
        proposed = result.proposed
        assert proposed.seniority == ["graduate", "entry"]
        assert proposed.remote == "no_remote"
        assert proposed.countries == ["GB", "IE"]
        # Deal-breakers join what the model proposed, once each whatever the case.
        assert proposed.exclude[-2:] == ["Sales", "Commission only"]
        assert len({t.casefold() for t in proposed.exclude}) == len(proposed.exclude)
        # The person's own settings the QA doesn't ask about are still carried.
        assert (proposed.sites, proposed.recency, proposed.channels) == (before.sites, before.recency, before.channels)
        # And what moved where and remote is in the diff, so a regenerate never changes it silently.
        assert result.diff["remote"].model_dump() == {"from": before.remote, "to": "no_remote"}
        assert "countries" in result.diff
        assert store.get_profile() == before  # still nothing saved (PRF-04)

    def test_a_deal_breaker_already_excluded_is_not_added_twice(self, store):
        persona.save(store.s, JobPreferences.model_validate({"dealBreakers": ["senior", "Unpaid"]}), store.now)
        exclude = store.generate_profile().proposed.exclude
        assert [t.casefold() for t in exclude].count("senior") == 1
        assert "Unpaid" in exclude

    def test_a_level_they_ask_for_is_not_excluded(self, store):
        """The demo model excludes "Senior" and "Lead"; someone asking for senior roles keeps them."""
        persona.save(store.s, JobPreferences.model_validate({"seniority": ["senior", "lead"]}), store.now)
        proposed = store.generate_profile().proposed
        assert proposed.seniority == ["senior", "lead"]
        assert not {"senior", "lead", "staff"} & {t.casefold() for t in proposed.exclude}

    def test_without_answers_the_proposal_is_as_before(self, store):
        before = store.get_profile()
        proposed = store.generate_profile().proposed
        assert (proposed.remote, proposed.countries) == (before.remote, before.countries)

    def test_the_model_is_told_the_families_level_and_industries(self, store, monkeypatch):
        from wera_agent.services import store as store_module

        seen: dict = {}
        real = store_module.structured

        def spy(session, task, output, variables, **kwargs):
            seen.update(variables)
            return real(session, task, output, variables, **kwargs)

        monkeypatch.setattr(store_module, "structured", spy)
        persona.save(store.s, JobPreferences.model_validate(ANSWERS), store.now)
        store.generate_profile()
        assert "Role families: Finance & banking roles, Legal roles" in seen["persona"]
        assert "graduate" in seen["persona"]
        # 4 Dec (M15): the industries go in too, by label, so the titles lean that way.
        assert "Industries: Financial services & banking, Legal" in seen["persona"]
        assert "32000" not in seen["persona"] and "GBP" not in seen["persona"]
        assert "IE" not in seen["persona"] and "Commission" not in seen["persona"]
        # The template takes it, and falls back to "none" for a caller that sends none.
        rendered = prompts.template("profile.generate").format_messages(**seen)[-1].content
        assert "Finance & banking roles" in rendered

    def test_a_new_account_gets_a_proposal_before_it_has_a_profile(self, client):
        """Onboarding (30 Nov) built the profile with `generate_profile`, which needed one already."""
        give_a_cv_and_profile("newbie")
        with transaction("newbie") as session:
            session.delete(owned(session, ProfileRow))
        with transaction("newbie") as session:
            store = Store(session)
            persona.save(session, JobPreferences.model_validate({"countries": ["GB"], "remote": "remote_only"}), store.now)
        with transaction("newbie") as session:
            store = Store(session)
            assert store._profile_or_none() is None
            result = store.generate_profile()
            proposed = result.proposed
            assert proposed.titles and proposed.countries == ["GB"] and proposed.remote == "remote_only"
            assert proposed.channels.board_search and not proposed.channels.inbox
            # It saves as it stands: onboarding's next step.
            store.put_profile(proposed)
        with transaction("newbie") as session:
            assert Store(session)._profile().countries == ["GB"]
