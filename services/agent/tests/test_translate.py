"""4 Dec (M13): job ads translated on demand into the person's language (EN/DE/FR/ES).

The ad's language is read in code (`normalise.detect_language`, a stopword ratio); the translation
is one `job.translate` call on a click, held to the ad (every number kept, a sane length) and kept
under the job's hash, so a second click is free. Scoring keeps reading the original.
"""

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from wera_agent.clock import iso, now_ms
from wera_agent.db.models import LlmCallRow
from wera_agent.db.session import transaction
from wera_agent.schemas.jobs import Job, JobSource, Location
from wera_agent.schemas.llm_outputs import JobTranslation, ad_numbers
from wera_agent.services.store import save_job
from wera_agent.sources.normalise import detect_language

GERMAN = (
    "## Über uns\n\nWir sind ein junges Team in Berlin und suchen einen Softwareentwickler (m/w/d) für "
    "unsere Plattform.\n\n## Deine Aufgaben\n\n- Du entwickelst neue Funktionen mit Python und Django\n"
    "- Du arbeitest eng mit dem Produktteam zusammen\n\n## Das bieten wir\n\n- 55.000 € bis 65.000 € im Jahr\n"
    "- 30 Tage Urlaub und ein Start ab 01.03.2027"
)
FRENCH = (
    "Nous recherchons un développeur Python pour notre équipe à Paris. Vous avez une expérience de 3 ans "
    "et vous aimez le travail en équipe. Le poste est en CDI, avec un salaire de 48 000 € par an."
)
SPANISH = (
    "Buscamos un desarrollador con experiencia en Python para nuestro equipo en Madrid. Ofrecemos un "
    "contrato indefinido y un salario de 30.000 € al año. Requisitos: 2 años de experiencia con Django."
)
ENGLISH = (
    "We are looking for a graduate engineer to join our team in London. You will build data pipelines "
    "with Python and work with the product team. The salary is £35,000 a year."
)


class TestDetection:
    @pytest.mark.parametrize(
        ("text", "code"),
        [
            (GERMAN, "de"),
            (FRENCH, "fr"),
            (SPANISH, "es"),
            (ENGLISH, "en"),
            ("Wij zoeken een ervaren ontwikkelaar voor ons team in Amsterdam. Je hebt ervaring met Python.", "nl"),
            ("Cerchiamo uno sviluppatore con esperienza per il nostro team di Milano. Offriamo un ruolo stimolante.", "it"),
            # Short ads still read.
            ("Softwareentwickler (m/w/d) für unser Team in Berlin. Du hast Erfahrung mit Python.", "de"),
            ("Buscamos un analista para nuestro equipo de Madrid.", "es"),
        ],
    )
    def test_each_language(self, text, code):
        assert detect_language(text) == code

    def test_unsure_is_english(self):
        assert detect_language(None) == "en"
        assert detect_language("") == "en"
        assert detect_language("Python, AWS, Kubernetes") == "en"
        assert detect_language("Senior Data Engineer (Spark/Airflow)") == "en"

    def test_an_english_ad_with_a_german_footer_stays_english(self):
        assert detect_language(ENGLISH + " " + ENGLISH + " Wir freuen uns auf deine Bewerbung.") == "en"

    def test_html_and_markdown_links_are_not_words(self):
        html = "<p><b>Wir suchen</b> einen Entwickler für unser Team.</p><p>Du hast Erfahrung mit <i>Python</i>.</p>"
        assert detect_language(html) == "de"
        linked = "We are hiring for our team, see [the post](https://example.de/die/der/und/das/mit/fur) for more."
        assert detect_language(linked) == "en"


class TestTheReplyIsHeldToTheAd:
    def ok(self, text: str, source: str) -> JobTranslation:
        return JobTranslation.model_validate({"text": text}, context={"source": source})

    def test_numbers_are_compared_by_their_digits(self):
        assert ad_numbers("55.000 €, 3,5 Jahre") == ad_numbers("€55,000, 3.5 years") == {"55000", "35"}

    def test_a_faithful_translation_passes(self):
        source = (
            "Wir bieten 55.000 € im Jahr und 30 Tage Urlaub. Start ab 01.03.2027 in unserem Team in Berlin, mit flexiblen Zeiten."
        )
        text = (
            "We offer €55,000 a year and 30 days' holiday. Starting from 01.03.2027 in our team in Berlin, with flexible hours."
        )
        assert self.ok(text, source).text == text

    def test_a_dropped_number_is_rejected(self):
        source = "Wir bieten 55.000 € im Jahr und 30 Tage Urlaub, dazu ein Team in Berlin und flexible Arbeitszeiten für alle."
        with pytest.raises(ValidationError, match="30"):
            self.ok("We offer €55,000 a year and generous holiday, a team in Berlin and flexible hours for everyone.", source)

    def test_a_cut_or_padded_translation_is_rejected(self):
        source = "Wir suchen einen Entwickler für unser Team in Berlin. " * 6
        with pytest.raises(ValidationError, match="length"):
            self.ok("We are looking for a developer.", source)
        with pytest.raises(ValidationError, match="length"):
            self.ok("We are looking for a developer for our team in Berlin. " * 20, source)

    def test_an_empty_reply_is_rejected(self):
        with pytest.raises(ValidationError):
            self.ok("   ", "Wir suchen einen Entwickler.")

    def test_without_a_source_only_emptiness_is_checked(self):
        assert JobTranslation.model_validate({"text": "Anything"}).text == "Anything"


def seed(job_id: str, description: str | None, *, language: str = "en") -> None:
    """A job saved with the language the old marker-word check gave it ("en"), in its own transaction."""
    at = iso(now_ms())
    job = Job.model_validate(
        {
            "id": job_id, "dedupe_key": f"url:https://tr.example/{job_id}", "title": "Softwareentwickler (m/w/d)",
            "company": "Trans GmbH", "location": Location(city="Berlin", raw="Berlin"), "remote": None,
            "description_md": description, "description_status": "full" if description else "missing",
            "apply_url": f"https://tr.example/{job_id}",
            "sources": [JobSource(channel="board_search", detail="tr.example", seen_at=at)], "language": language,
            "first_seen": at, "last_seen": at, "status": "new",
        }
    )  # fmt: skip
    with transaction() as session:
        save_job(session, job, questions=[])


def calls(task: str) -> int:
    with transaction() as session:
        return session.scalar(select(func.count()).select_from(LlmCallRow).where(LlmCallRow.task == task)) or 0


class TestTheRoute:
    def test_translated_once_then_kept(self, api):
        seed("job-tr-de", GERMAN)
        first = api.ok("POST", "/jobs/job-tr-de/translate?to=en")
        assert first["from"] == "de" and first["to"] == "en" and first["cached"] is False
        # The demo: the ad's own paragraphs, each tagged with the language asked for.
        assert first["text"].startswith("[EN] ## Über uns") and "55.000 €" in first["text"]
        assert calls("job.translate") == 1
        second = api.ok("POST", "/jobs/job-tr-de/translate?to=en")
        assert second == {**first, "cached": True}
        assert calls("job.translate") == 1  # no new llm_calls row

    def test_the_persons_language_is_the_default(self, api):
        seed("job-tr-fr", FRENCH)
        api.ok("PUT", "/settings", {"language": "es"})
        assert api.ok("GET", "/settings")["language"] == "es"
        got = api.ok("POST", "/jobs/job-tr-fr/translate")
        assert (got["from"], got["to"]) == ("fr", "es") and got["text"].startswith("[ES] ")

    def test_an_ad_already_in_that_language_is_refused(self, api):
        seed("job-tr-en", ENGLISH)
        status, body = api("POST", "/jobs/job-tr-en/translate?to=en")
        assert status == 409 and body["error"]["code"] == "SAME_LANGUAGE"
        assert calls("job.translate") == 0

    def test_no_description_is_refused(self, api):
        seed("job-tr-none", None)
        status, body = api("POST", "/jobs/job-tr-none/translate?to=de")
        assert status == 422 and body["error"]["code"] == "NO_DESCRIPTION"

    def test_an_unknown_language_is_refused(self, api):
        seed("job-tr-it", GERMAN)
        assert api("POST", "/jobs/job-tr-it/translate?to=it")[0] == 422

    def test_the_old_language_is_read_again(self, api):
        """A row saved as "en" by the old marker-word check reads as German now, and the translate
        route keeps the answer on the row."""
        from wera_agent.db.models import JobRow
        from wera_agent.db.session import owned
        from wera_agent.services.store import Store

        seed("job-tr-old", GERMAN)
        with transaction() as session:
            row = owned(session, JobRow, "job-tr-old")
            row.data = {**row.data, "language": "en"}
        with transaction() as session:
            assert Store(session)._job(owned(session, JobRow, "job-tr-old")).language == "de"
        assert api.ok("POST", "/jobs/job-tr-old/translate?to=en")["from"] == "de"
        with transaction() as session:
            assert owned(session, JobRow, "job-tr-old").data["language"] == "de"

    def test_a_changed_post_is_translated_afresh(self, api):
        seed("job-tr-new", GERMAN)
        api.ok("POST", "/jobs/job-tr-new/translate?to=en")
        seed("job-tr-new", GERMAN + "\n\n- Hunde sind im Büro willkommen")
        got = api.ok("POST", "/jobs/job-tr-new/translate?to=en")
        assert got["cached"] is False and "Hunde" in got["text"] and calls("job.translate") == 2
        with transaction() as session:
            from wera_agent.db.models import KvRow

            keys = session.scalars(select(KvRow.key).where(KvRow.key.like("translation:job-tr-new:en:%"))).all()
        assert len(keys) == 1  # the old post's translation is gone
