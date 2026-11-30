"""30 Nov: a new account imports its CV and builds its profile, from nothing (onboarding)."""

from wera_agent.db.session import transaction
from wera_agent.services.accounts import ensure_account
from wera_agent.services.store import Store
from wera_agent.tenancy import LOCAL


def test_a_new_account_imports_a_cv_then_saves_a_profile_with_its_countries(client):
    with transaction(LOCAL) as session:
        store = Store(session)
        cv = store.cv().model_copy(deep=True)
        profile = store._profile().model_copy(deep=True)

    with transaction("newbie") as session:
        ensure_account(session, "newbie")
    with transaction("newbie") as session:
        store = Store(session)
        assert store._cv_version_or_zero() == 0, "no CV yet"
        assert store._profile_or_none() is None, "no profile yet"
        version = store.put_cv(cv, replace=True, rescore=False)
        assert version == 1
        store.put_profile(profile.model_copy(update={"countries": ["GB"]}))

    with transaction("newbie") as session:
        store = Store(session)
        assert store.cv().version == 1
        assert store._profile().countries == ["GB"]


def test_a_second_profile_save_updates_the_same_row(client):
    with transaction(LOCAL) as session:
        profile = Store(session)._profile().model_copy(deep=True)
    with transaction("newbie") as session:
        ensure_account(session, "newbie")
    with transaction("newbie") as session:
        store = Store(session)
        store.put_profile(profile.model_copy(update={"countries": ["GB"]}))
        store.put_profile(profile.model_copy(update={"countries": ["GB", "IE"]}))
    with transaction("newbie") as session:
        assert Store(session)._profile().countries == ["GB", "IE"]
