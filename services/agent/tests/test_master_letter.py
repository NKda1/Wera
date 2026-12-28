"""6 Dec: the master cover letter. The person's own letter is read in code down to its body, kept per
account, and every pack's letter is adapted from it — their voice kept, the company it was written
for taken out — or written the ordinary way when the adaptation fails its checks twice."""

from dataclasses import replace

import pytest
from sqlalchemy import create_engine, inspect

from wera_agent.config import wera
from wera_agent.db.models import MasterLetterRow
from wera_agent.db.session import ACCOUNT_OWNED, owned, transaction
from wera_agent.errors import ApiError
from wera_agent.llm import demo, gateway
from wera_agent.llm.prompts import TEMPLATES
from wera_agent.migrate import _config, upgrade
from wera_agent.nodes import letter_adapt, tailor
from wera_agent.schemas.cv import Bullet
from wera_agent.schemas.letter import MasterLetter
from wera_agent.schemas.llm_outputs import LetterAdaptOutput
from wera_agent.services import master_letter

from .test_accounts import as_account

JOB = "job-fernhill-mle"

# A whole letter as it comes out of a word processor: header, date, addresses, subject line,
# greeting, body, a closing line, sign-off, name and contact details.
LETTER = """Jordan Ellery
12 High Street
London N1 2AB
jordan.ellery@example.com | +44 7700 900123
linkedin.com/in/jordanellery

6 December 2026

Hiring Manager
Acme Analytics Ltd
1 King Street

Re: Platform Engineer

Dear Ms Rae,

When I first took apart a slow web page at school, I wasn't trying to fix it; I wanted to know why it was slow. That habit of asking why has stayed with me, and it's why I'm writing to Acme Analytics about the role on your platform team.

Most of what I'm proud of is unglamorous. I like finding the step everyone works around, and making it the step nobody notices any more. I'd rather ship a small thing that people use on Monday than a big thing they admire and ignore.

I work best close to the people who use what I build. I ask a lot of questions early, I write things down, and I say so when I'm stuck. At Acme I'd want to keep doing exactly that.

I'd welcome the chance to talk about how I could help, and what I'd still have to learn.

Kind regards,

Jordan Ellery
07700 900123
"""


def paragraphs(text: str = LETTER) -> list[Bullet]:
    return master_letter.parse(text)


@pytest.fixture
def inp(store):
    """The demo job's pack input with its tailored CV, as `step_letter` has it."""
    pack = store.pack_input(JOB)
    return replace(pack, doc=tailor.tailor(store.s, pack))


@pytest.fixture
def saved(store):
    return master_letter.save(store.s, paragraphs(), store.now)


def spy(monkeypatch, change=None):
    """Records each `letter.adapt` call's note, and lets a test change its reply."""
    real = demo.respond
    notes: list[str] = []

    def respond(task, variables, context, demo_input=None):
        out = real(task, variables, context, demo_input)
        if task == "letter.adapt":
            notes.append(variables["note"])
            if change:
                out = change(len(notes), out) or out
        return out

    monkeypatch.setattr(demo, "respond", respond)
    return notes


class TestReadingALetter:
    def test_only_the_body_is_kept(self):
        found = paragraphs()
        assert [p.id for p in found] == ["ml-01", "ml-02", "ml-03", "ml-04"]
        text = "\n".join(p.text for p in found)
        assert found[0].text.startswith("When I first took apart")
        assert found[-1].text.startswith("I'd welcome the chance")
        for gone in (
            "Dear",
            "Kind regards",
            "Jordan Ellery",
            "@",
            "7700",
            "linkedin",
            "December 2026",
            "High Street",
            "King Street",
            "Re:",
        ):
            assert gone not in text, gone
        assert all(p.tags == [] for p in found)

    def test_a_closing_thanks_is_the_sign_off_only_when_nothing_follows_it(self):
        body = LETTER.split("Dear Ms Rae,")[1].split("Kind regards,")[0]
        signed = f"Dear Hiring Team,\n{body}\nThank you for your consideration,\nJordan Ellery\n"
        assert not any("Thank you" in p.text for p in paragraphs(signed))
        kept = f"Dear Hiring Team,\n{body}\nThank you for your consideration.\n\nBest regards,\nJordan\n"
        assert paragraphs(kept)[-1].text == "Thank you for your consideration."

    def test_a_letter_with_no_greeting_loses_its_address_block(self):
        body = LETTER.split("Dear Ms Rae,")[1]
        found = paragraphs("Jordan Ellery\n12 High Street\nLondon\n\n" + body)
        assert found[0].text.startswith("When I first took apart")

    def test_a_greeting_run_into_the_first_line_keeps_the_line(self):
        found = paragraphs("Dear Ms Rae, " + LETTER.split("Dear Ms Rae,\n\n")[1])
        assert found[0].text.startswith("When I first took apart")

    def test_too_little_letter_is_refused_kindly(self):
        with pytest.raises(ApiError) as caught:
            paragraphs("Dear Sir,\n\nI would like the job. I am good at it.\n\nKind regards,\nJo")
        assert caught.value.code == master_letter.TOO_SHORT and "voice" in caught.value.message

    def test_a_very_long_letter_is_clipped_between_sentences(self):
        sentence = "I have spent years learning how to make slow systems quick and messy data trustworthy. "
        found = paragraphs("Dear Hiring Team,\n\n" + "\n\n".join(sentence * 12 for _ in range(10)))
        total = sum(len(p.text) for p in found)
        assert total <= master_letter.MAX_BODY_CHARS and len(found) <= master_letter.MAX_PARAGRAPHS
        assert all(p.text.endswith(".") for p in found)


def test_the_migration_makes_the_table_on_sqlite(tmp_path):
    from alembic import command

    url = f"sqlite:///{tmp_path / 'm.db'}"
    upgrade(url)
    engine = create_engine(url)
    try:
        columns = {c["name"] for c in inspect(engine).get_columns("master_letter")}
        assert columns == {"user_id", "data", "saved_at"}
        assert inspect(engine).get_pk_constraint("master_letter")["constrained_columns"] == ["user_id"]
        command.downgrade(_config(url), "0026")
        assert "master_letter" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_row_belongs_to_one_account():
    assert MasterLetterRow in ACCOUNT_OWNED


class TestTheApi:
    def test_none_until_saved_then_round_trips(self, api):
        # 20 Dec (Phase 2, Task 9): `null` with a 200, not a 404 — the letter is optional, and a 404 showed
        # as an error in the browser's console on every Master CV visit.
        assert api.ok("GET", "/letter/master") is None

        proposed = api.ok("POST", "/letter/master/parse", {"text": LETTER})
        assert [p["id"] for p in proposed["paragraphs"]] == ["ml-01", "ml-02", "ml-03", "ml-04"]
        assert proposed["savedAt"] == "" and proposed["version"] == 0
        assert api.ok("GET", "/letter/master") is None  # nothing saved

        # The person removes the third paragraph and edits the first; saved, numbered again.
        kept = [
            proposed["paragraphs"][0] | {"text": "Edited. " + proposed["paragraphs"][0]["text"]},
            *proposed["paragraphs"][1:2],
            proposed["paragraphs"][3],
        ]
        saved = api.ok("PUT", "/letter/master", {"paragraphs": kept})
        assert [p["id"] for p in saved["paragraphs"]] == ["ml-01", "ml-02", "ml-03"]
        assert saved["paragraphs"][0]["text"].startswith("Edited.") and saved["version"] == 1 and saved["savedAt"]
        assert api.ok("GET", "/letter/master") == saved

        again = api.ok("PUT", "/letter/master", {"paragraphs": proposed["paragraphs"]})
        assert again["version"] == 2 and len(again["paragraphs"]) == 4
        assert api.ok("POST", "/letter/master/parse", {"text": LETTER})["version"] == 2

        assert api.ok("DELETE", "/letter/master") is None
        assert api.ok("GET", "/letter/master") is None

    def test_contact_details_typed_into_a_paragraph_are_taken_out(self, api):
        found = api.ok("POST", "/letter/master/parse", {"text": LETTER})["paragraphs"]
        found[-1]["text"] += " Call me on +44 7700 900123 or write to jordan@example.com."
        saved = api.ok("PUT", "/letter/master", {"paragraphs": found})
        assert "7700" not in saved["paragraphs"][-1]["text"] and "@" not in saved["paragraphs"][-1]["text"]

    def test_too_little_letter_is_refused(self, api):
        status, body = api("PUT", "/letter/master", {"paragraphs": [{"id": "ml-01", "text": "Hire me.", "tags": []}]})
        assert status == 422 and body["error"]["code"] == master_letter.TOO_SHORT
        assert api.code("POST", "/letter/master/parse", {"text": "Dear Sir, hire me. Thanks"}) == master_letter.TOO_SHORT

    def test_each_account_sees_only_its_own(self, client):
        ana, ben = as_account(client, "ana"), as_account(client, "ben")
        body = {"paragraphs": [p.model_dump(mode="json") for p in paragraphs()]}
        assert ana("PUT", "/letter/master", body).status_code == 200
        assert ben("GET", "/letter/master").json() is None  # Ana's letter is not Ben's
        assert ben("DELETE", "/letter/master").status_code == 200
        assert ana("GET", "/letter/master").json()["version"] == 1
        assert as_account(client, None)("GET", "/letter/master").json() is None
        with transaction("ana") as session:
            assert owned(session, MasterLetterRow).data["paragraphs"][0]["id"] == "ml-01"


class TestNamesLeftOver:
    def test_the_old_company_is_a_name_and_the_sentence_start_is_not(self):
        names = letter_adapt.names_in(
            "When I joined Acme Analytics, I learned a lot. At Acme's office I met the Graduate Analyst team."
        )
        assert names == ["Acme Analytics", "Acme", "Graduate Analyst"]

    def test_a_leftover_is_one_the_new_job_and_the_cv_never_mention(self, inp):
        master = MasterLetter(paragraphs=paragraphs(), version=1, saved_at="")
        known = letter_adapt.known_text(inp)
        assert letter_adapt.leftover_names("I'd want to join Acme's platform team.", master, known) == ["Acme"]
        assert letter_adapt.leftover_names(f"I'd want to join {inp.job.company}.", master, known) == []


class TestTheAdaptedLetter:
    def test_is_written_from_the_master_letter(self, store, inp, saved):
        letter, stats = tailor.write_letter(store.s, inp, inp.doc)
        assert letter.from_master and stats.mode == "master" and stats.calls == 1
        assert letter.guard.pass_ and not letter.guard.repaired
        cited = {i for p in letter.paragraphs for i in p.source_ids}
        assert {"ml-01", "ml-02"} <= cited
        assert cited & set(tailor.cv_line_index(inp.cv))  # and a CV line
        text = " ".join(p.text for p in letter.paragraphs)
        assert "Acme" not in text and "slow web page" in text
        assert inp.job.company in text
        # The greeting and sign-off are WERA's, as for every letter.
        assert letter.greeting.startswith("Dear ") and letter.signoff.startswith("Best regards,")
        assert 3 <= len(letter.paragraphs) <= 5 and letter.paragraphs[0].section == "opening_hook"

    def test_a_leftover_name_is_written_again_told_why(self, store, inp, saved, monkeypatch):
        def change(n, out):
            if n == 1:
                first = out["paragraphs"][0]
                out["paragraphs"][0] = {**first, "text": first["text"] + " Acme taught me that."}
            return out

        notes = spy(monkeypatch, change)
        letter, stats = tailor.write_letter(store.s, inp, inp.doc)
        assert len(notes) == 2 and 'leftover from the letter it was written for: "Acme"' in notes[1]
        assert letter.from_master and letter.guard.repaired and stats.regenerated == 1
        assert "Acme" not in " ".join(p.text for p in letter.paragraphs)

    def test_failing_twice_falls_back_to_the_ordinary_letter(self, store, inp, saved, monkeypatch):
        def change(_n, out):
            first = out["paragraphs"][0]
            out["paragraphs"][0] = {**first, "text": first["text"] + " Acme taught me that."}
            return out

        notes = spy(monkeypatch, change)
        letter, stats = tailor.write_letter(store.s, inp, inp.doc)
        assert len(notes) == 2
        assert not letter.from_master and stats.mode == "paragraphs"
        assert [p.section for p in letter.paragraphs] == list(tailor.SECTIONS)

    def test_an_explicit_mode_skips_it(self, store, inp, saved):
        letter, stats = tailor.write_letter(store.s, inp, inp.doc, mode="paragraphs")
        assert not letter.from_master and stats.mode == "paragraphs"

    def test_no_master_letter_is_the_letter_as_before(self, store, inp):
        letter, stats = tailor.write_letter(store.s, inp, inp.doc)
        assert not letter.from_master and stats.mode == "paragraphs"


class TestTheGuard:
    """Their own letter is backing, like a CV line: what it says passes cited to it, and a number
    still needs a cited paragraph or line that states it."""

    def check(self, store, inp, master, texts):
        gcv = letter_adapt.guard_cv(inp.cv, master)
        paras = [tailor.Paragraph(text=t, source_ids=ids) for t, ids in texts]
        return letter_adapt.violations(store.s, inp, master, gcv, paras, [])

    def test_a_number_from_their_letter_passes_cited_to_it(self, store, inp):
        texts = [p.text for p in paragraphs()]
        texts[1] += " I cut a build from 40 minutes to 6."
        master = MasterLetter(
            paragraphs=[Bullet(id=f"ml-{i:02d}", text=t, tags=[]) for i, t in enumerate(texts, 1)], version=1, saved_at=""
        )
        ok = self.check(store, inp, master, [("I cut a build from 40 minutes to 6.", ["ml-02"]), ("Thanks.", [])])
        assert not [v for v in ok if v.rule in ("numbers", "sources")]
        bad = self.check(store, inp, master, [("I cut a build from 40 minutes to 6.", ["ml-01"]), ("Thanks.", [])])
        assert {v.rule for v in bad} >= {"numbers"}

    def test_a_template_phrase_of_their_own_is_their_voice(self, store, inp):
        texts = [p.text for p in paragraphs()]
        texts[0] += " I am passionate about tidy systems."
        master = MasterLetter(
            paragraphs=[Bullet(id=f"ml-{i:02d}", text=t, tags=[]) for i, t in enumerate(texts, 1)], version=1, saved_at=""
        )
        found = self.check(store, inp, master, [("I am passionate about tidy systems.", ["ml-01"]), ("Thanks.", [])])
        assert not [v for v in found if v.rule == "filler"]
        plain = MasterLetter(paragraphs=paragraphs(), version=1, saved_at="")
        found = self.check(store, inp, plain, [("I am passionate about tidy systems.", ["ml-01"]), ("Thanks.", [])])
        assert [v.rule for v in found if v.rule == "filler"] == ["filler"]

    def test_a_real_reply_citing_ml_paragraphs_passes(self, store, inp, saved, monkeypatch):
        """A model's reply, not the demo's: its `ml-*` and CV citations survive `Cites` and the guard."""
        line_id, line = next(iter(tailor.cv_line_index(inp.cv).items()))
        reply = {
            "paragraphs": [
                {
                    "text": f"{saved.paragraphs[0].text.split(' That habit')[0]} It's why the {inp.job.title} role at {inp.job.company} caught my eye.",
                    "sourceIds": ["ml-01"],
                },
                {"text": line["text"], "sourceIds": [line_id]},
                {"text": saved.paragraphs[1].text, "sourceIds": ["ml-02", "ml-99"]},
                {"text": saved.paragraphs[3].text, "sourceIds": ["ml-04"]},
            ]
        }
        real = demo.respond
        monkeypatch.setattr(demo, "respond", lambda task, v, c, d=None: reply if task == "letter.adapt" else real(task, v, c, d))
        letter = letter_adapt.adapt(store.s, inp, saved)
        assert letter is not None and letter.from_master
        assert letter.paragraphs[2].source_ids == ["ml-02"]  # the unknown id dropped by `Cites`


class TestTheTask:
    def test_it_is_registered_like_every_task(self):
        assert "letter.adapt" in TEMPLATES
        assert wera().task("letter.adapt").tier == wera().task("letter.write").tier
        for task in TEMPLATES:
            wera().task(task)  # every prompt has its tier

    def test_the_demo_reply_fits_the_schema(self, inp):
        master = MasterLetter(paragraphs=paragraphs(), version=1, saved_at="")
        gcv = letter_adapt.guard_cv(inp.cv, master)
        out = demo.respond("letter.adapt", {}, {"cv": gcv, "master": master}, inp)
        parsed = LetterAdaptOutput.model_validate(out, context={"cv": gcv})
        assert 3 <= len(parsed.paragraphs) <= 5

    def test_the_prompt_carries_their_letter_with_its_ids(self, store, inp, saved, monkeypatch):
        seen: dict = {}
        real = gateway.structured

        def capture(session, task, Output, variables, **kw):
            if task == "letter.adapt":
                seen.update(variables)
            return real(session, task, Output, variables, **kw)

        monkeypatch.setattr(letter_adapt, "structured", capture)
        letter_adapt.adapt(store.s, inp, saved)
        assert "[ml-01] When I first took apart" in seen["master"]
        assert "Dear" not in seen["master"] and "@" not in seen["master"]
