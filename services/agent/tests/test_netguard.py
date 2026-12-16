"""M41: WERA fetches the public internet and nothing else (SSRF).

`conftest` answers a public address for every name; the tests here that need a name to resolve
somewhere else set `netguard.resolver` themselves.
"""

from types import SimpleNamespace

import httpcore
import httpx
import pytest
import respx

from wera_agent import http, netguard
from wera_agent.errors import ApiError
from wera_agent.schemas.api import CV_TEXT_MAX, CvParseIn
from wera_agent.sources import browser, extract, hunt
from wera_agent.sources.robots import Robots

PUBLIC = "93.184.215.14"


def resolving(monkeypatch, answers: dict[str, list[str]]) -> None:
    monkeypatch.setattr(netguard, "resolver", lambda host, _port: answers.get(host, [PUBLIC]))


class TestAddresses:
    @pytest.mark.parametrize(
        "address",
        [
            "10.0.0.1",
            "172.16.5.4",
            "192.168.1.1",
            "127.0.0.1",
            "127.8.8.8",
            "0.0.0.0",
            "169.254.169.254",  # the metadata service
            "169.254.1.1",
            "100.64.0.1",  # CGNAT
            "100.100.100.200",
            "224.0.0.1",
            "239.255.255.250",
            "240.0.0.1",
            "255.255.255.255",
            "198.18.0.1",
            "::1",
            "::",
            "fd00:ec2::254",  # the metadata service over IPv6
            "fc00::1",
            "fd12:3456::1",  # unique local
            "fe80::1",
            "ff02::1",
            "::ffff:10.0.0.1",  # IPv4-mapped
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
            "2002:a00:1::1",  # 6to4 of 10.0.0.1
            "2001:db8::1",
        ],
    )
    def test_a_non_public_address_is_refused(self, address):
        assert netguard.refusal(address) is not None

    @pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "151.101.1.69", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
    def test_a_public_address_is_allowed(self, address):
        assert netguard.refusal(address) is None

    def test_the_metadata_service_is_named_as_such(self):
        assert "metadata" in netguard.refusal("169.254.169.254")
        assert "metadata" in netguard.refusal("fd00:ec2::254")


class TestUrls:
    @pytest.mark.parametrize(
        "url",
        [
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/",
            "http://[::1]/",
            "http://[fd00:ec2::254]/",
            "http://[::ffff:10.0.0.1]/",
            "http://localhost/",
            "http://api.localhost/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "https://example.com:8443/",
            "http://example.com:6379/",
            "https://example.com:0/",
        ],
    )
    def test_is_refused_before_anything_is_sent(self, url, outbound):
        with pytest.raises(ApiError) as caught:
            http.check(url)
        assert caught.value.code == "ADDRESS_NOT_ALLOWED"

    def test_a_name_that_resolves_to_a_private_address_is_refused(self, monkeypatch, outbound):
        resolving(monkeypatch, {"intranet.example.com": ["10.1.2.3"]})
        with pytest.raises(ApiError) as caught:
            http.check("https://intranet.example.com/jobs")
        assert caught.value.code == "ADDRESS_NOT_ALLOWED"
        assert "intranet.example.com" in caught.value.message

    def test_one_private_answer_among_public_ones_is_enough(self, monkeypatch, outbound):
        resolving(monkeypatch, {"rebind.example.com": [PUBLIC, "127.0.0.1"]})
        with pytest.raises(ApiError):
            http.check("https://rebind.example.com/")

    def test_a_public_name_on_the_usual_ports_is_allowed(self, outbound):
        http.check("https://example.com/jobs")
        http.check("http://example.com:80/jobs")
        http.check("https://example.com:443/jobs")

    def test_a_literal_private_address_is_refused_in_demo_mode_too(self):
        with pytest.raises(ApiError) as caught:
            http.check("http://169.254.169.254/")
        assert caught.value.code == "ADDRESS_NOT_ALLOWED"

    def test_demo_mode_never_looks_a_name_up(self, monkeypatch):
        monkeypatch.setattr(netguard, "resolver", lambda *_: pytest.fail("demo mode resolved a name"))
        with pytest.raises(ApiError) as caught:
            http.check("https://example.com/")
        assert caught.value.code == "DEMO_MODE"

    def test_a_name_with_no_address_is_left_to_fail_at_connect(self, monkeypatch, outbound):
        def none(host, _port):
            raise netguard.Unresolvable(host)

        monkeypatch.setattr(netguard, "resolver", none)
        http.check("https://no-such-host.example/")  # not a refusal: the request will fail as unreachable


class TestThePin:
    """DNS rebinding: the socket opens to the address that was checked, whatever the name says
    a moment later. The backend resolves and checks on its own, so a check that passed doesn't
    carry over."""

    def test_the_socket_opens_to_the_checked_address_with_the_name_kept_for_tls(self, monkeypatch):
        resolving(monkeypatch, {"jobs.example.com": [PUBLIC]})
        opened = []

        class Inner:
            def connect_tcp(self, host, port, **_):
                opened.append((host, port))
                return SimpleNamespace()

        netguard.GuardedBackend(Inner()).connect_tcp("jobs.example.com", 443)
        assert opened == [(PUBLIC, 443)]

    def test_a_name_that_rebinds_to_a_private_address_is_refused_at_connect(self, monkeypatch):
        answers = iter([[PUBLIC], ["10.0.0.1"]])
        monkeypatch.setattr(netguard, "resolver", lambda *_: next(answers))
        netguard.check_host("rebind.example.com", 443)  # the check sees a public address…
        inner = SimpleNamespace(connect_tcp=lambda *a, **k: pytest.fail("connected to a rebound address"))
        with pytest.raises(netguard.Refused):  # …and the connect, a moment later, a private one
            netguard.GuardedBackend(inner).connect_tcp("rebind.example.com", 443)

    def test_a_name_with_no_address_is_a_connect_error(self, monkeypatch):
        def none(host, _port):
            raise netguard.Unresolvable(host)

        monkeypatch.setattr(netguard, "resolver", none)
        with pytest.raises(httpcore.ConnectError):
            netguard.GuardedBackend(SimpleNamespace()).connect_tcp("gone.example.com", 443)

    def test_the_shared_client_is_pinned(self):
        backend = http._client()._transport._pool._network_backend  # noqa: SLF001 — the pin is the point
        assert isinstance(backend, netguard.GuardedBackend)


class TestRedirects:
    @respx.mock
    def test_a_redirect_into_a_private_address_is_refused(self, outbound):
        respx.get("https://jobs.example.com/a").mock(
            return_value=httpx.Response(302, headers={"location": "http://10.0.0.1/admin"})
        )
        internal = respx.get("http://10.0.0.1/admin").mock(return_value=httpx.Response(200, text="secrets"))
        with pytest.raises(ApiError) as caught:
            http.fetch("https://jobs.example.com/a", max_bytes=1000)
        assert caught.value.code == "ADDRESS_NOT_ALLOWED"
        assert not internal.called
        with pytest.raises(ApiError):
            http.request("GET", "https://jobs.example.com/a", follow_redirects=True)
        assert not internal.called

    @respx.mock
    def test_a_redirect_into_a_name_that_resolves_privately_is_refused(self, monkeypatch, outbound):
        resolving(monkeypatch, {"internal.example.net": ["192.168.0.10"]})
        respx.get("https://jobs.example.com/a").mock(
            return_value=httpx.Response(301, headers={"location": "https://internal.example.net/"})
        )
        internal = respx.get("https://internal.example.net/").mock(return_value=httpx.Response(200))
        with pytest.raises(ApiError):
            http.fetch("https://jobs.example.com/a", max_bytes=1000)
        assert not internal.called

    @respx.mock
    def test_public_redirects_are_followed_and_recorded(self, outbound):
        respx.get("https://example.com/1").mock(return_value=httpx.Response(301, headers={"location": "/2"}))
        respx.get("https://example.com/2").mock(
            return_value=httpx.Response(302, headers={"location": "https://www.example.com/3"})
        )
        respx.get("https://www.example.com/3").mock(return_value=httpx.Response(200, text="the page"))
        page = http.fetch("https://example.com/1", max_bytes=1000)
        assert (page.url, page.status_code, page.text) == ("https://www.example.com/3", 200, "the page")
        assert page.history == ("https://example.com/1", "https://example.com/2")
        response = http.request("GET", "https://example.com/1", follow_redirects=True)
        assert str(response.url) == "https://www.example.com/3" and len(response.history) == 2

    @respx.mock
    def test_at_most_five_are_followed(self, outbound):
        for n in range(10):
            respx.get(f"https://example.com/{n}").mock(return_value=httpx.Response(302, headers={"location": f"/{n + 1}"}))
        with pytest.raises(httpx.TooManyRedirects):
            http.fetch("https://example.com/0", max_bytes=1000)
        assert respx.calls.call_count == http.MAX_REDIRECTS + 1

    @respx.mock
    def test_without_following_a_redirect_is_the_answer(self, outbound):
        respx.get("https://example.com/a").mock(return_value=httpx.Response(302, headers={"location": "http://10.0.0.1/"}))
        response = http.request("GET", "https://example.com/a")
        assert response.status_code == 302


class TestSizeLimits:
    @respx.mock
    def test_an_oversize_body_stops_at_the_cap_without_reading_the_rest(self, outbound):
        sent = []

        def chunks():
            for _ in range(1000):  # 64 MB if read to the end
                sent.append(1)
                yield b"x" * 65_536

        respx.get("https://example.com/huge").mock(return_value=httpx.Response(200, content=chunks()))
        page = http.fetch("https://example.com/huge", max_bytes=200_000)
        assert len(page.content) == 200_000 and page.truncated
        assert len(sent) < 10

    @respx.mock
    def test_extract_reads_no_more_than_its_cap(self, outbound, monkeypatch):
        monkeypatch.setattr(extract, "MAX_HTML_BYTES", 1000)
        respx.get("https://example.com/job").mock(return_value=httpx.Response(200, text="<html>" + "x" * 50_000))
        assert len(extract._get("https://example.com/job")) == 1000

    @respx.mock
    def test_hunt_reads_no_more_than_its_cap(self, outbound, monkeypatch):
        monkeypatch.setattr(hunt, "MAX_PAGE_BYTES", 1000)
        respx.get("https://example.com/jobs").mock(return_value=httpx.Response(200, text="<html>" + "x" * 50_000))
        assert len(hunt.fetch_page("https://example.com/jobs")) == 1000


class TestFetchers:
    @respx.mock
    def test_extract_reads_a_redirect_into_a_private_address_as_unreachable(self, outbound):
        respx.get("https://example.com/job/1").mock(return_value=httpx.Response(302, headers={"location": "http://127.0.0.1/"}))
        assert extract._get("https://example.com/job/1") is None

    @respx.mock
    def test_hunt_raises_for_a_refused_page_and_reads_nothing_through_a_refused_redirect(self, outbound):
        with pytest.raises(ApiError):
            hunt.fetch_page("http://169.254.169.254/")
        respx.get("https://example.com/jobs").mock(return_value=httpx.Response(302, headers={"location": "http://10.0.0.1/"}))
        assert hunt.fetch_page("https://example.com/jobs") is None

    @respx.mock
    def test_robots_goes_through_the_guard(self, monkeypatch, outbound):
        resolving(monkeypatch, {"intranet.example.com": ["10.0.0.7"]})
        with pytest.raises(ApiError):
            Robots().verdict("https://intranet.example.com/jobs")
        respx.get("https://jobs.example.com/robots.txt").mock(
            return_value=httpx.Response(302, headers={"location": "http://169.254.169.254/robots.txt"})
        )
        metadata = respx.get("http://169.254.169.254/robots.txt").mock(return_value=httpx.Response(200))
        assert Robots().verdict("https://jobs.example.com/jobs") == "unreadable"
        assert not metadata.called

    @respx.mock
    def test_robots_still_follows_a_redirect_within_the_site(self, outbound):
        respx.get("https://example.com/robots.txt").mock(
            return_value=httpx.Response(301, headers={"location": "https://www.example.com/robots.txt"})
        )
        respx.get("https://www.example.com/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /x\n")
        )
        assert Robots().verdict("https://example.com/x") == "disallowed"


class FakeRoute:
    def __init__(self, url: str, resource_type: str = "document", method: str = "GET"):
        self.request = SimpleNamespace(url=url, resource_type=resource_type, method=method)
        self.done: tuple | None = None

    def abort(self, *args):
        self.done = ("abort", *args)

    def continue_(self):
        self.done = ("continue",)

    def fulfill(self, **kwargs):
        self.done = ("fulfill", kwargs)


class TestBrowser:
    """Every request a rendered page makes goes through the route handler, not only the first."""

    @pytest.mark.parametrize("resource_type", ["document", "xhr", "fetch", "script", "image"])
    def test_a_request_to_a_refused_address_is_aborted(self, resource_type, outbound):
        route = FakeRoute("http://169.254.169.254/latest/meta-data/", resource_type)
        browser._route(route)
        assert route.done[0] == "abort"

    def test_a_script_on_a_public_host_is_let_through(self, outbound):
        route = FakeRoute("https://cdn.example.com/app.js", "script")
        browser._route(route)
        assert route.done == ("continue",)

    def test_a_heavy_asset_is_still_skipped(self, outbound):
        route = FakeRoute("https://cdn.example.com/hero.png", "image")
        browser._route(route)
        assert route.done[0] == "abort"

    @respx.mock
    def test_a_document_is_read_by_wera_and_handed_to_chromium(self, outbound):
        respx.get("https://example.com/frame").mock(
            return_value=httpx.Response(200, text="<p>job</p>", headers={"content-type": "text/html"})
        )
        route = FakeRoute("https://example.com/frame")
        browser._route(route)
        kind, sent = route.done
        assert kind == "fulfill" and sent["status"] == 200 and sent["body"] == b"<p>job</p>"
        assert "location" not in sent["headers"]

    @respx.mock
    def test_a_document_that_redirects_into_a_private_address_is_aborted(self, outbound):
        respx.get("https://example.com/frame").mock(return_value=httpx.Response(302, headers={"location": "http://10.0.0.1/"}))
        route = FakeRoute("https://example.com/frame")
        browser._route(route)
        assert route.done[0] == "abort"

    def test_a_document_already_read_is_not_read_again(self, outbound):
        page = http.Fetched(
            url="https://example.com/job", status_code=200, headers=httpx.Headers(), content=b"<p>job</p>", encoding=None
        )
        route = FakeRoute("https://example.com/job")
        browser._route(route, {"https://example.com/job": page})
        assert route.done[0] == "fulfill"

    def test_a_refused_page_never_starts_a_browser(self, outbound, monkeypatch):
        lazy = browser._LazyBrowser()
        monkeypatch.setattr(lazy, "_ensure", lambda: pytest.fail("a browser was started"))
        assert lazy.fetch_html("http://10.0.0.1/") is None

    @respx.mock
    def test_a_page_that_redirects_into_a_private_address_never_starts_a_browser(self, outbound, monkeypatch):
        respx.get("https://example.com/job").mock(return_value=httpx.Response(302, headers={"location": "http://[::1]/"}))
        lazy = browser._LazyBrowser()
        monkeypatch.setattr(lazy, "_ensure", lambda: pytest.fail("a browser was started"))
        assert lazy.fetch_html("https://example.com/job") is None


class TestCvText:
    def test_is_capped_at_200k_characters(self):
        CvParseIn(text="x" * CV_TEXT_MAX)
        with pytest.raises(ValueError):
            CvParseIn(text="x" * (CV_TEXT_MAX + 1))

    def test_the_route_refuses_more(self, api):
        status, body = api("POST", "/cv/parse", {"text": "x" * (CV_TEXT_MAX + 1)})
        assert status == 422
