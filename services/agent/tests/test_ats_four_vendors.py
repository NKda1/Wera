"""Phase 5 / A2: Workable, SmartRecruiters, Teamtailor and BambooHR, read from the real boards saved as fixtures."""

import copy
import json
from pathlib import Path

from wera_agent.config import Company
from wera_agent.sources import ats_feeds

FIXTURES = Path(__file__).parent / "fixtures" / "feeds"


def fixture(name: str):
    text = (FIXTURES / name).read_text()
    return text if name.endswith(".xml") else json.loads(text)


class FakeResponse:
    def __init__(self, text: str = "", json_body=None):
        self.text = text
        self._json = json_body
        self.status_code = 200  # what a real response carries: the feed layer reads it before parsing

    def raise_for_status(self):
        return None

    def json(self):
        return self._json


def company(vendor: str, token: str) -> Company:
    return Company(name=token.title(), vendor=vendor, token=token)


class TestWorkable:
    def test_each_job_is_keyed_by_its_shortcode_with_its_description(self):
        body = fixture("workable_widget_tetrascience_sample.json")
        jobs = ats_feeds._workable(company("workable", "tetrascience"), body)
        assert [job.ats.job_id for job in jobs] == [job_["shortcode"] for job_ in body["jobs"]]
        assert all(job.ats.vendor == "workable" and job.description for job in jobs)
        assert all(job.apply_url.startswith("https://apply.workable.com/") for job in jobs)

    def test_the_careers_page_is_the_board(self):
        assert ats_feeds.careers_url(type("A", (), {"vendor": "workable", "board_token": "tetrascience"})()) == "https://apply.workable.com/tetrascience/"


class TestSmartRecruiters:
    def test_postings_take_their_description_from_the_detail(self):
        listing = fixture("smartrecruiters_aramark_sample.json")
        detail = fixture("smartrecruiters_aramark_detail_sample.json")
        body = {**listing, "details": {str(listing["content"][0]["id"]): detail}}
        jobs = ats_feeds._smartrecruiters(company("smartrecruiters", "aramark"), body)
        assert len(jobs) == len(listing["content"])
        assert jobs[0].description, "the first posting's description comes from its detail"
        assert jobs[0].apply_url.startswith("https://jobs.smartrecruiters.com/")

    def test_a_posting_without_its_detail_keeps_its_place_with_no_description(self):
        listing = fixture("smartrecruiters_aramark_sample.json")
        jobs = ats_feeds._smartrecruiters(company("smartrecruiters", "aramark"), {**listing, "details": {}})
        assert len(jobs) == len(listing["content"]) and all(job.description == "" for job in jobs)


class TestBambooHR:
    def test_openings_take_their_description_from_the_detail(self):
        listing = fixture("bamboohr_ywcasj_sample.json")
        detail = fixture("bamboohr_ywcasj_detail_sample.json")
        body = {**listing, "details": {str(listing["result"][0]["id"]): detail}}
        jobs = ats_feeds._bamboohr(company("bamboohr", "ywcasj"), body)
        assert len(jobs) == len(listing["result"])
        assert jobs[0].description
        assert jobs[0].apply_url == f"https://ywcasj.bamboohr.com/careers/{listing['result'][0]['id']}"


class TestTeamtailor:
    def test_each_item_is_keyed_by_its_guid_with_its_link_and_description(self):
        text = fixture("teamtailor_neat_sample.xml")
        jobs = ats_feeds._teamtailor(company("teamtailor", "neat"), text)
        assert len(jobs) == 2
        assert all(job.ats.vendor == "teamtailor" and job.ats.job_id for job in jobs)
        assert all(job.apply_url.startswith("https://") and job.description for job in jobs)
        assert all(job.posted_at and "T" in job.posted_at for job in jobs), "the RSS date is turned into ISO"

    def test_the_office_is_read_from_the_nested_location(self):
        # 3 Dec: the shape of Stowe Family Law's live feed. Reading `tt:locations`' own text gave
        # "Not stated" for every job, and the location filters hid them all.
        text = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><title>Stowe</title>
  <item><title>Family Law Associate</title><guid>a1</guid><link>https://example.com/jobs/1</link>
    <remoteStatus>hybrid</remoteStatus>
    <tt:locations>
      <tt:location><tt:name/><tt:address/><tt:city/><tt:country/></tt:location>
      <tt:location><tt:name/><tt:address>Regus - London</tt:address><tt:zip>N14 6BN</tt:zip>
        <tt:city>London</tt:city><tt:country>United Kingdom</tt:country></tt:location>
    </tt:locations></item>
  <item><title>Remote Paralegal</title><guid>a2</guid><link>https://example.com/jobs/2</link>
    <remoteStatus>fully remote</remoteStatus></item>
</channel></rss>"""
        first, second = ats_feeds._teamtailor(company("teamtailor", "stowefamilylaw"), text)
        assert (first.location.city, first.location.country) == ("London", "United Kingdom")
        assert first.remote == "hybrid"
        assert second.location.raw == "Not stated" and second.remote == "remote"


class TestTheDetailStep:
    def test_smartrecruiters_fetches_at_most_the_detail_limit(self, monkeypatch):
        listing = fixture("smartrecruiters_aramark_sample.json")
        many = copy.deepcopy(listing)
        base = many["content"][0]
        many["content"] = [{**base, "id": str(100000 + n)} for n in range(30)]
        detail = fixture("smartrecruiters_aramark_detail_sample.json")
        calls: list[str] = []

        def fake(method, url, **_kwargs):
            calls.append(url)
            return FakeResponse(json_body=many if "/postings?" in url else detail)

        monkeypatch.setattr(ats_feeds, "request", fake)
        jobs, reason = ats_feeds.fetch_company(company("smartrecruiters", "aramark"))
        assert reason is None
        detail_calls = [url for url in calls if "/postings/" in url and "?" not in url]
        assert len(detail_calls) == ats_feeds.DETAIL_LIMIT
        assert len(jobs) == 30

    def test_bamboohr_detail_is_fetched_per_opening_and_read_back(self, monkeypatch):
        listing = fixture("bamboohr_ywcasj_sample.json")
        detail = fixture("bamboohr_ywcasj_detail_sample.json")

        def fake(method, url, **_kwargs):
            return FakeResponse(json_body=detail if "/detail" in url else listing)

        monkeypatch.setattr(ats_feeds, "request", fake)
        jobs, reason = ats_feeds.fetch_company(company("bamboohr", "ywcasj"))
        assert reason is None and len(jobs) == len(listing["result"])
        assert jobs[0].description
