"""4 Dec (M16): emails through Resend — the sender, the digest, the auth templates, and the hook a
scheduled search calls. No test sends anything: Resend is mocked with respx, and pytest-socket fails
a test whose request escapes the mock."""

import json
import logging

import httpx
import pytest
import respx

from wera_agent.clock import iso
from wera_agent.db import state
from wera_agent.db.models import JobRow, UserRow
from wera_agent.db.session import transaction
from wera_agent.email import auth_templates, digest, links
from wera_agent.schemas.cv_strength import CvStrength
from wera_agent.schemas.jobs import Job
from wera_agent.services import email, email_digest
from wera_agent.services.accounts import ensure_account
from wera_agent.services.store import get_kv
from wera_agent.settings import get_settings
from wera_agent.tenancy import LOCAL

# A stand-in, not a Resend key: no `re_` prefix, so secret scanners have nothing to match.
KEY = "fake-resend-key-for-tests"
TO = "jane.doe@example.com"


@pytest.fixture
def resend_env(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", KEY)
    monkeypatch.setenv("EMAIL_FROM", "WERA <jobs@mail.example.com>")
    monkeypatch.setenv("WERA_PUBLIC_URL", "https://wera.test")
    get_settings.cache_clear()


# ---- the sender ----


def test_mask_keeps_the_domain_and_hides_the_name():
    assert email.mask(TO) == "j***@example.com"
    assert email.mask("nobody") == "***"


@respx.mock
def test_send_makes_no_request_without_a_key(outbound, monkeypatch):
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    get_settings.cache_clear()
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    assert email.send(TO, "s", "<p>h</p>", "t") is False
    assert not route.called


@respx.mock
def test_send_makes_no_request_without_a_sender(outbound, resend_env, monkeypatch):
    monkeypatch.delenv("EMAIL_FROM", raising=False)
    get_settings.cache_clear()
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    assert email.send(TO, "s", "<p>h</p>", "t") is False
    assert not route.called


@respx.mock
def test_send_posts_to_resend_and_answers_true(outbound, resend_env):
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "em_1"}))
    assert email.send(TO, "Subject", "<p>hi</p>", "hi", idempotency_key="digest-run-1") is True
    sent = route.calls.last.request
    assert sent.headers["Authorization"] == f"Bearer {KEY}"
    assert sent.headers["Idempotency-Key"] == "digest-run-1"
    body = json.loads(sent.content)
    assert body == {"from": "WERA <jobs@mail.example.com>", "to": [TO], "subject": "Subject", "html": "<p>hi</p>", "text": "hi"}


@respx.mock
def test_send_answers_false_on_a_refusal_and_logs_masked(outbound, resend_env, caplog):
    respx.post(email.RESEND_URL).mock(return_value=httpx.Response(422, json={"message": "The from address is not verified"}))
    with caplog.at_level(logging.INFO, logger="wera_agent.services.email"):
        assert email.send(TO, "s", "<p>h</p>", "t") is False
    logged = caplog.text
    assert "j***@example.com" in logged and "not verified" in logged
    assert TO not in logged and KEY not in logged


@respx.mock
def test_send_answers_false_when_resend_cant_be_reached(outbound, resend_env):
    respx.post(email.RESEND_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    assert email.send(TO, "s", "<p>h</p>", "t") is False


@respx.mock
def test_demo_mode_sends_nothing_even_with_a_key(resend_env):
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    assert email.send(TO, "s", "<p>h</p>", "t") is False
    assert not route.called


# ---- the digest ----

JOBS = [
    digest.DigestJob(title="Data Analyst <Graduate>", company="Acme & Co", place="London, hybrid", fit=8.4),
    digest.DigestJob(title="Junior Analyst", company="Beta", place="Remote · 12 places", fit=7.1),
]


def test_digest_lists_the_jobs_with_their_links_and_a_way_out():
    strength = CvStrength(version="v", cv_version=2, window_days=30, jobs=10, score=6.8, strong_at=6.5, previous_score=6.4)
    subject, html, text = digest.render("Jane", JOBS, strength, "https://wera.test/", total_new=7)
    assert subject == "7 new jobs for you on WERA"
    # Escaped: a title is text, never markup.
    assert "Data Analyst &lt;Graduate&gt;" in html and "Acme &amp; Co" in html
    assert "8.4" in html and "7.1" in html and "London, hybrid" in html
    assert 'href="https://wera.test/jobs"' in html
    assert 'href="https://wera.test/settings"' in html and "Turn these emails off" in html
    assert "See all 7 new jobs" in html
    assert "https://wera.test/email/logo.png" in html
    assert "6.8 out of 10, up 0.4" in html
    assert "Hi Jane," in text and "Data Analyst <Graduate> (8.4 fit)" in text
    assert "https://wera.test/jobs" in text and "https://wera.test/settings" in text


def test_digest_shows_at_most_five_and_reads_right_for_one():
    many = [digest.DigestJob(title=f"Role {i}", company="C", place="P", fit=7.0) for i in range(8)]
    _, html, _ = digest.render(None, many, None, "https://wera.test")
    assert "Role 4" in html and "Role 5" not in html
    assert "Here are the best 5." in html and "CV strength" not in html
    subject, html, _ = digest.render(None, many[:1], None, "https://wera.test")
    assert subject == "1 new job for you on WERA" and "See the new job" in html


# ---- the auth templates ----


def test_the_committed_auth_templates_are_what_the_generator_renders():
    for one in auth_templates.EMAILS:
        path = auth_templates.TEMPLATES_DIR / one.file
        assert path.read_text(encoding="utf-8") == auth_templates.render(one), (
            f"{one.file} is out of date: run `python -m wera_agent.email.auth_templates`"
        )


def test_each_auth_template_links_to_the_confirm_route_with_a_token_hash():
    for one in auth_templates.EMAILS:
        html = auth_templates.render(one)
        link = one.url.replace("&", "&amp;")
        assert html.count(link) == 3, one.file  # the button, and the pasted link: its href and its text
        assert "{{ .SiteURL }}/email/logo.png" in html
        assert "If it wasn&#x27;t you, ignore this email." in html
    change = next(e for e in auth_templates.EMAILS if e.config_key == "email_change")
    assert "{{ .NewEmail }}" in auth_templates.render(change)


def test_supabase_config_names_every_template():
    config = (auth_templates.ROOT / "supabase" / "config.toml").read_text()
    for one in auth_templates.EMAILS:
        assert f"[auth.email.template.{one.config_key}]" in config
        assert f'content_path = "./supabase/templates/{one.file}"' in config
        assert f'subject = "{one.subject}"' in config


# ---- the hook a scheduled search calls ----

RUN = "run-digest-1"


def _setup(store, *, digest_on=True, address: str | None = TO, tag=True) -> list[str]:
    """The seeded account with the digest switched on, a sign-in email, and its new jobs found by RUN."""
    s = store.s
    data = state.settings_data(s)
    state.save_settings_data(s, {**data, "emailDigest": digest_on})
    ensure_account(s, LOCAL, email=address)
    tagged = []
    if tag:
        for row in s.query(JobRow).filter(JobRow.status == "new").all():
            row.data = {**row.data, "foundBy": {"runId": RUN, "channel": "board_search", "at": iso(store.now)}}
            tagged.append(row.id)
    s.flush()
    return tagged


@pytest.fixture
def live(monkeypatch, resend_env):
    """Demo mode off after the demo seed, so the send isn't refused by the shared client."""
    monkeypatch.setenv("WERA_DEMO_MODE", "false")
    get_settings.cache_clear()


def test_the_seeded_run_has_jobs_good_enough_to_send(store):
    _setup(store)
    best = email_digest.best_new_jobs(store.s, RUN, store.now)
    assert best, "the demo shortlist should have a job at 6.5 or above"
    assert all(j.fit.total >= email_digest.FIT_AT and not j.fit.rough_only for j in best)
    assert [j.fit.total for j in best] == sorted((j.fit.total for j in best), reverse=True)


@respx.mock
def test_the_hook_sends_once_per_run(store, live):
    _setup(store)
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "em_1"}))
    assert email_digest.after_scheduled_search(store.s, LOCAL, RUN, store.now) is True
    assert route.call_count == 1
    sent = route.calls.last.request
    assert sent.headers["Idempotency-Key"] == f"digest-{RUN}"
    body = json.loads(sent.content)
    assert body["to"] == [TO] and "new job" in body["subject"]
    assert "https://wera.test/jobs" in body["html"] and "https://wera.test/settings" in body["html"]
    # 5 Dec: the signed off switch, in the footer and as the inbox's one-click Unsubscribe.
    off_page, one_click = links.off_urls("https://wera.test", LOCAL)
    assert off_page.replace("&", "&amp;") in body["html"] and off_page in body["text"]
    assert body["headers"] == {"List-Unsubscribe": f"<{one_click}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    assert get_kv(store.s, email_digest.sent_key(RUN))
    # The same run again: nothing.
    assert email_digest.after_scheduled_search(store.s, LOCAL, RUN, store.now) is False
    assert route.call_count == 1


@respx.mock
def test_the_hook_does_nothing_with_the_email_off(store, live):
    _setup(store, digest_on=False)
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    assert email_digest.after_scheduled_search(store.s, LOCAL, RUN, store.now) is False
    assert not route.called


@respx.mock
def test_the_hook_does_nothing_without_an_address(store, live):
    _setup(store, address=None)
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    assert email_digest.after_scheduled_search(store.s, LOCAL, RUN, store.now) is False
    assert not route.called


@respx.mock
def test_the_hook_does_nothing_when_the_run_found_nothing_new(store, live):
    _setup(store, tag=False)
    route = respx.post(email.RESEND_URL).mock(return_value=httpx.Response(200, json={"id": "x"}))
    assert email_digest.after_scheduled_search(store.s, LOCAL, "run-other", store.now) is False
    assert not route.called


@respx.mock
def test_a_failed_send_leaves_the_run_unsent_so_it_can_go_later(store, live):
    _setup(store)
    respx.post(email.RESEND_URL).mock(return_value=httpx.Response(500, json={"message": "down"}))
    assert email_digest.after_scheduled_search(store.s, LOCAL, RUN, store.now) is False
    assert not get_kv(store.s, email_digest.sent_key(RUN))


def test_the_hook_refuses_another_accounts_session(store):
    assert email_digest.after_scheduled_search(store.s, "someone-else", RUN, store.now) is False


def test_place_label_is_short():
    base = {
        "id": "j",
        "dedupeKey": "k",
        "title": "t",
        "company": "c",
        "descriptionMd": None,
        "descriptionStatus": "missing",
        "sources": [],
        "language": "en",
        "firstSeen": iso(0),
        "lastSeen": iso(0),
        "status": "new",
    }
    city = Job.model_validate({**base, "location": {"city": "London", "raw": "London, UK"}, "remote": "hybrid"})
    assert email_digest.place_label(city) == "London, hybrid"
    wide = Job.model_validate(
        {**base, "location": {"raw": "Remote (Albania, Andorra, Austria, Belgium, Bulgaria)"}, "remote": "remote"}
    )
    assert email_digest.place_label(wide) == "Remote · 5 places"


def test_sent_key_fits_the_kv_column():
    assert email_digest.sent_key("run-1") == "digest_sent:run-1"
    assert len(email_digest.sent_key("x" * 200)) <= 64


# ---- 5 Dec: what each email's button does ----


def test_every_auth_email_lands_through_confirm_on_its_own_page():
    landing = {one.file: one.url.split("&next=")[1] for one in auth_templates.EMAILS}
    assert landing == {
        "confirm-signup.html": "/onboarding",
        "reset-password.html": "/reset-password",
        "magic-link.html": "/jobs",
        "email-change.html": "/settings%3Fnotice%3Demail-changed",
        "invite.html": "/reset-password%3Finvited%3D1",  # no password yet: set one, then onboarding
    }
    for one in auth_templates.EMAILS:
        assert one.url.startswith("{{ .SiteURL }}/auth/confirm?token_hash={{ .TokenHash }}&type=")


@pytest.fixture
def link_key(monkeypatch):
    monkeypatch.setenv("EMAIL_LINK_SECRET", "test-link-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_an_off_link_is_signed_for_its_own_account_only(link_key):
    token = links.token("ana")
    assert token and links.verify("ana", token)
    assert not links.verify("ben", token)
    assert not links.verify("ana", "")
    assert not links.verify("ana", token[:-1] + ("0" if token[-1] != "0" else "1"))


def test_the_link_key_falls_back_to_the_resend_key_not_the_agent_token(monkeypatch):
    monkeypatch.delenv("EMAIL_LINK_SECRET", raising=False)
    monkeypatch.setenv("RESEND_API_KEY", KEY)
    get_settings.cache_clear()
    first = links.token("ana")
    monkeypatch.setenv("AGENT_TOKEN", "a-new-token-after-a-restart")
    get_settings.cache_clear()
    try:
        assert first and links.token("ana") == first  # a restart keeps the links already sent working
    finally:
        get_settings.cache_clear()


def test_no_off_link_without_a_key_to_sign_it(monkeypatch):
    monkeypatch.delenv("EMAIL_LINK_SECRET", raising=False)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        assert links.token("ana") is None and links.off_urls("https://wera.test", "ana") is None
        assert not links.verify("ana", "anything")
    finally:
        get_settings.cache_clear()


def test_the_footer_falls_back_to_settings_without_an_off_link():
    job = digest.DigestJob(title="Analyst", company="Acme", place="London", fit=8.1)
    _, html, text = digest.render("Jane", [job], None, "https://wera.test")
    assert "https://wera.test/settings" in html and "Turn them off in Settings: https://wera.test/settings" in text
    _, html, text = digest.render("Jane", [job], None, "https://wera.test", off_url="https://wera.test/email/off?a=x&t=y")
    assert "https://wera.test/email/off?a=x&amp;t=y" in html and "Turn them off: https://wera.test/email/off?a=x&t=y" in text


def _digest_on(on: bool) -> None:
    with transaction(LOCAL) as session:
        data = state.settings_data(session)
        state.save_settings_data(session, {**data, "emailDigest": on})


def _digest_is_on() -> bool:
    with transaction(LOCAL) as session:
        return bool(state.settings_data(session).get("emailDigest"))


def test_the_off_link_turns_the_email_off(client, link_key):
    _digest_on(True)
    answer = client.post("/email/unsubscribe", json={"token": links.token(LOCAL)})
    assert answer.status_code == 204
    assert _digest_is_on() is False
    # Again: still fine, still off.
    assert client.post("/email/unsubscribe", json={"token": links.token(LOCAL)}).status_code == 204


def test_a_forged_off_link_changes_nothing(client, link_key):
    _digest_on(True)
    answer = client.post("/email/unsubscribe", json={"token": links.token("someone-else")})
    assert answer.status_code == 403 and answer.json()["error"]["code"] == "BAD_EMAIL_LINK"
    assert _digest_is_on() is True


def test_an_off_link_never_creates_an_account(client, link_key):
    answer = client.post("/email/unsubscribe", json={"token": "0" * 32}, headers={"x-wera-user": "ghost"})
    assert answer.status_code == 403
    answer = client.post("/email/unsubscribe", json={"token": links.token("ghost2")}, headers={"x-wera-user": "ghost2"})
    assert answer.status_code == 204
    with transaction(LOCAL) as session:
        assert session.get(UserRow, "ghost") is None and session.get(UserRow, "ghost2") is None


def test_a_confirmed_email_change_reaches_the_account(store):
    ensure_account(store.s, "ana", email="old@example.com")
    row = ensure_account(store.s, "ana", email="new@example.com")
    assert row.email == "new@example.com"  # the digest goes to the address the person signs in with
    assert ensure_account(store.s, "ana").email == "new@example.com"  # a request without one keeps it
