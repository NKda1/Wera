"""Phase 5 / A2: Recruitee and Personio read from the real boards saved as fixtures (A1)."""

import json
from pathlib import Path

from wera_agent.config import Company
from wera_agent.sources import ats_feeds

FIXTURES = Path(__file__).parent / "fixtures" / "feeds"


class FakeResponse:
    def __init__(self, text: str, json_body=None):
        self.text = text
        self._json = json_body
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._json


def company(vendor: str, token: str) -> Company:
    return Company(name=token.title(), vendor=vendor, token=token)


class TestRecruitee:
    def test_every_offer_becomes_a_job_with_its_own_apply_link(self):
        body = json.loads((FIXTURES / "recruitee_bunq_sample.json").read_text())
        jobs = ats_feeds._recruitee(company("recruitee", "bunq"), body)
        assert [job.ats.job_id for job in jobs] == [str(offer["id"]) for offer in body["offers"]]
        assert all(job.ats.vendor == "recruitee" and job.ats.board_token == "bunq" for job in jobs)
        assert all(job.apply_url.startswith("https://") for job in jobs)
        assert all(job.title for job in jobs)

    def test_the_board_url_and_careers_page_are_built_from_the_slug(self):
        assert ats_feeds.URLS["recruitee"].format(token="bunq") == "https://bunq.recruitee.com/api/offers/"
        assert ats_feeds.careers_url(type("A", (), {"vendor": "recruitee", "board_token": "bunq"})()) == "https://bunq.recruitee.com/"


class TestPersonio:
    def test_every_position_becomes_a_job_with_a_link_built_from_its_id(self):
        text = (FIXTURES / "personio_sample.xml").read_text()
        jobs = ats_feeds._personio(company("personio", "personio"), text)
        assert len(jobs) >= 1
        assert all(job.apply_url == f"https://personio.jobs.personio.de/job/{job.ats.job_id}" for job in jobs)
        assert all(job.ats.vendor == "personio" for job in jobs)
        assert all(job.title for job in jobs)

    def test_personio_is_read_as_text_not_json(self, monkeypatch):
        text = (FIXTURES / "personio_sample.xml").read_text()
        monkeypatch.setattr(ats_feeds, "request", lambda *a, **k: FakeResponse(text, json_body=None))
        jobs, reason = ats_feeds.fetch_company(company("personio", "personio"))
        assert reason is None and len(jobs) >= 1

    def test_recruitee_is_still_read_as_json(self, monkeypatch):
        body = json.loads((FIXTURES / "recruitee_bunq_sample.json").read_text())
        monkeypatch.setattr(ats_feeds, "request", lambda *a, **k: FakeResponse("", json_body=body))
        jobs, reason = ats_feeds.fetch_company(company("recruitee", "bunq"))
        assert reason is None and len(jobs) == 2
