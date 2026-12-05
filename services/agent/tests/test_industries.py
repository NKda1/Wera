"""M15 (4 Dec): industries people name, guiding search and ranking.

The Job Type QA offers ~30 industries (it showed the 21 NACE sections, with no Technology or Legal).
An answer saved as letters still loads; companies keep their NACE tag and match through the one
mapping table. A job in the person's industries moves up a little, with a reason — its score is
never touched and nothing is hidden for its industry.
"""

from types import SimpleNamespace

from wera_agent import config
from wera_agent.db.models import CompanyRow
from wera_agent.schemas.jobs import Ats
from wera_agent.schemas.persona import JobPreferences
from wera_agent.services import companies, persona
from wera_agent.services.store import Store

from .test_store_batching import statements


def a_job(title="Analyst", company="Acme", description="", ats=None, job_id="j1"):
    return SimpleNamespace(id=job_id, title=title, company=company, description_md=description, ats=ats)


def tag(store: Store, name: str, code: str, vendor="greenhouse", token=None) -> None:
    store.s.add(
        CompanyRow(vendor=vendor, token=token or name.lower().replace(" ", "-"), name=name, source="manual", industry_code=code)
    )
    store.s.flush()


def choose(store: Store, *industries: str) -> None:
    persona.save(store.s, JobPreferences.model_validate({"industries": list(industries)}), store.now)


class TestTheList:
    def test_there_are_about_thirty_with_technology_and_legal(self):
        offered = config.industries()
        assert 28 <= len(offered) <= 32
        assert offered["technology"] == "Technology & software" and offered["legal"] == "Legal"
        assert all(config.industry_words()[i] for i in offered)  # every industry can be matched

    def test_every_nace_section_maps_only_to_known_industries(self):
        mapping = config.nace_industries()
        assert set(mapping) == set("ABCDEFGHIJKLMNOPQRSTU")
        assert config.nace_sections()["A"] == "Agriculture, forestry and fishing"  # the comma survives
        assert mapping["J"][0] == "technology" and "legal" in mapping["M"] and mapping["T"] == []
        assert all(i in config.industries() for ids in mapping.values() for i in ids)

    def test_the_options_are_the_ids_and_labels(self, api):
        options = api.ok("GET", "/persona/options")
        assert [(i["code"], i["label"]) for i in options["industries"]] == list(config.industries().items())

    def test_an_unknown_id_is_refused_and_a_letter_is_mapped(self, api):
        status, body = api("PUT", "/persona", {"industries": ["legal", "astrology"]})
        assert status == 422 and "industries" in body["error"]["fields"]
        saved = api.ok("PUT", "/persona", {"industries": ["K", "legal"]})
        assert saved["industries"] == ["financial-services", "insurance", "legal"]


class TestMatchingText:
    def test_a_word_in_the_title_or_company_name_counts(self):
        assert persona.text_industries(a_job(title="Trainee Solicitor"), ["legal"]) == ["legal"]
        assert persona.text_industries(a_job(company="Northern Bank"), ["financial-services"]) == ["financial-services"]
        assert persona.text_industries(a_job(title="Data Analyst"), ["legal", "technology"]) == []

    def test_one_word_in_the_description_is_not_enough_but_two_are(self):
        one = a_job(description="You will review litigation files.")
        two = a_job(description="A leading law firm. You will review litigation files.")
        assert persona.text_industries(one, ["legal"]) == []
        assert persona.text_industries(two, ["legal"]) == ["legal"]

    def test_a_plural_and_the_same_word_twice(self):
        # "solicitors" is "solicitor"; saying it twice is still one word.
        assert persona.text_industries(a_job(description="Solicitors and a solicitor."), ["legal"]) == []
        assert persona.text_industries(a_job(description="Solicitors in our chambers."), ["legal"]) == ["legal"]

    def test_benefits_boilerplate_is_not_an_industry(self):
        ad = "25 days plus bank holidays, private medical insurance, healthcare cash plan and life insurance."
        assert persona.text_industries(a_job(description=ad), ["financial-services", "healthcare", "insurance"]) == []

    def test_only_the_chosen_industries_are_looked_for(self):
        assert persona.text_industries(a_job(title="Trainee Solicitor"), ["technology"]) == []

    def test_the_rank_is_small_and_says_why(self):
        moved = persona.industry_rank(a_job(title="Paralegal"), ["technology", "legal"])
        assert moved is not None and moved.adjustment == persona.INDUSTRY_BOOST == 0.3
        assert moved.reason == "In your industries: Legal"
        assert persona.industry_rank(a_job(title="Paralegal"), []) is None
        assert persona.industry_rank(a_job(title="Data Analyst"), ["legal"]) is None
        # A company tag alone is enough, labelled in the person's own order.
        both = persona.industry_rank(a_job(title="Paralegal"), ["technology", "legal"], ["technology"])
        assert both is not None and both.reason == "In your industries: Technology & software, Legal"


class TestCompanyTags:
    def test_a_nace_tag_from_before_matches_through_the_mapping(self, store):
        tag(store, "Harbour Code", "J")
        tag(store, "Board Only", "M", vendor="lever", token="board-only")
        jobs = [
            a_job(company="harbour code", job_id="by-name"),  # any case
            a_job(company="Another Name", ats=Ats(vendor="lever", board_token="board-only", job_id="1"), job_id="by-board"),
            a_job(company="Nobody", job_id="untagged"),
        ]
        found = companies.industries_of_jobs(store.s, jobs)
        assert found["by-name"] == ["technology", "telecoms", "media-publishing"]
        assert found["by-board"] == ["consulting", "legal", "accounting-audit"]
        assert "untagged" not in found

    def test_one_query_however_many_jobs(self, store):
        tag(store, "Harbour Code", "J")
        jobs = [a_job(company=f"Company {i}", job_id=str(i)) for i in range(40)]
        with statements() as sent:
            companies.industries_of_jobs(store.s, jobs)
        assert sum(1 for sql, _ in sent if "FROM companies" in sql) == 1


class TestTheOrder:
    def _equal_scores(self, monkeypatch, ids: set[str], total: float = 7.0) -> None:
        real = Store.scored

        def scored(self, job, weights=None):
            out = real(self, job, weights) if weights is not None else real(self, job)
            if out.id in ids:
                out.fit.total = total
            return out

        monkeypatch.setattr(Store, "scored", scored)

    def test_an_in_industry_job_goes_above_an_equal_score_one(self, store, monkeypatch):
        plain = store.list_jobs("new")
        assert len(plain) >= 2
        first, second = plain[0], plain[1]
        self._equal_scores(monkeypatch, {first.id, second.id})
        tied = [j.id for j in store.list_jobs("new") if j.id in {first.id, second.id}]
        lower = store.get_job(tied[1])  # newest-first among the tie, so this one sits second
        tag(store, lower.company, "M")
        choose(store, "legal")
        ranked = store.list_jobs("new")
        order = [j.id for j in ranked if j.id in {first.id, second.id}]
        assert order == [tied[1], tied[0]]
        moved = next(j for j in ranked if j.id == tied[1])
        assert moved.industry is not None and moved.industry.reason == "In your industries: Legal"
        assert moved.fit.total == 7.0  # the score is never touched

    def test_the_score_is_never_touched_and_nothing_is_hidden(self, store):
        plain = {j.id: j for j in store.list_jobs("new", possibly_closed=None)}
        for name in {j.company for j in plain.values()}:
            tag(store, name, "M")
        choose(store, "legal")
        ranked = store.list_jobs("new", possibly_closed=None)
        assert {j.id for j in ranked} == set(plain)
        assert all(j.industry is not None for j in ranked)
        assert all(j.fit.total == plain[j.id].fit.total for j in ranked)
        keys = [j.fit.total + (j.learned.adjustment if j.learned else 0) + j.industry.adjustment for j in ranked]
        assert keys == sorted(keys, reverse=True)

    def test_a_job_in_none_of_them_is_not_moved_down(self, store):
        plain = [j.id for j in store.list_jobs("new")]
        choose(store, "defence-security")  # nothing in the demo shortlist reads as defence
        ranked = store.list_jobs("new")
        assert [j.id for j in ranked] == plain
        assert all(j.industry is None for j in ranked)

    def test_no_industries_means_no_company_query(self, store):
        store.list_jobs("new")
        with statements() as sent:
            store.list_jobs("new")
        assert not any("FROM companies" in sql for sql, _ in sent)

    def test_the_companies_are_read_once_for_the_whole_list(self, store):
        choose(store, "legal", "technology")
        store.list_jobs("new")
        store.s.flush()
        with statements() as sent:
            listed = store.list_jobs("new", possibly_closed=None)
        assert len(listed) >= 5
        assert sum(1 for sql, _ in sent if "FROM companies" in sql) == 1
