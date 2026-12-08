"""7 Dec (M28): `evaluate letters-master` writes each job's letter from the CV and from the master
letter and times both. The demo responders stand in for the model here — the harness is what's
tested; the seconds only mean something on a live run."""

from wera_agent import letter_speed
from wera_agent.db.session import transaction
from wera_agent.services import master_letter
from wera_agent.services.store import Store

from .test_master_letter import JOB, paragraphs


def a_snapshot(store: Store) -> letter_speed.Snapshot:
    pack = store.pack_input(JOB)
    master = master_letter.save(store.s, paragraphs(), store.now)
    return letter_speed.Snapshot(
        cv=pack.cv, master=master, profile=pack.profile, models={}, cv_pages=1, jobs=[(pack.job, pack.evidence, None)]
    )


def test_each_job_gets_a_letter_both_ways(store):
    snapshot = a_snapshot(store)
    store.s.commit()
    report = letter_speed.run(snapshot, demo_ok=True)
    assert [r.mode for r in report.rows] == list(letter_speed.MODES)
    paragraphs_row, master_row = report.rows
    assert not paragraphs_row.error and not master_row.error
    assert paragraphs_row.words > 0 and master_row.words > 0
    assert master_row.adapted is not None and paragraphs_row.adapted is None
    assert report.master_paragraphs == len(snapshot.master.paragraphs)


def test_the_report_says_what_was_saved(store):
    snapshot = a_snapshot(store)
    store.s.commit()
    text = letter_speed.as_markdown(letter_speed.run(snapshot, demo_ok=True))
    assert "| `paragraphs` | 1 |" in text and "| `master` | 1 |" in text
    assert "Saved per letter" in text


def test_it_refuses_demo_mode_unless_asked(store):
    import pytest

    snapshot = a_snapshot(store)
    store.s.commit()
    with pytest.raises(SystemExit, match="Demo mode"):
        letter_speed.run(snapshot)


def test_percentiles_are_interpolated():
    assert letter_speed._percentile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5
    assert letter_speed._percentile([10.0], 0.95) == 10.0


def test_the_account_is_read_with_its_own_rows(client):
    """`read_account` reads one account's rows. On the test database the local account has the
    seeded CV and jobs; with a master letter saved it has everything a letter needs."""
    with transaction() as session:
        master_letter.save(session, paragraphs(), Store(session).now)
    from wera_agent.settings import get_settings

    url = get_settings().db_url
    if not url.startswith("postgresql"):
        return  # the reads are Postgres SQL (`->>`), as the live database is
    snapshot = letter_speed.read_account(url, "local", n=3)
    assert snapshot.master.paragraphs and snapshot.cv.experience
