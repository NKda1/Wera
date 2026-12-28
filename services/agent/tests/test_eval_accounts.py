"""20 Dec (Phase 4, Task 1): an account's own decisions as eval labels, and the metrics over them.

An approval (either gate) is a positive; a reject coded `not_my_field` or `wrong_level` is a negative — the
reasons that say the job was wrong for the person. A reject for place, pay or having applied elsewhere says
nothing about fit, and a decision without its ad (before 0036) can't be scored again: both left out.
"""

from sqlalchemy import delete

from wera_agent.clock import iso, now_ms
from wera_agent.db.models import DecisionRow
from wera_agent.db.session import transaction
from wera_agent.eval_accounts import agreement, auc, labels


def decide(
    job_id: str,
    decision: str,
    *,
    gate: int = 1,
    code: str | None = None,
    ad: str | None = "An ad.",
    title: str = "Graduate Data Analyst",
    fit: float | None = 7.0,
) -> None:
    with transaction() as session:
        session.add(
            DecisionRow(
                job_id=job_id,
                gate=gate,
                decision=decision,
                decided_at=iso(now_ms()),
                reason_code=code,
                ad=ad,
                fit_total=fit,
                features={"title": title} if title else None,
            )
        )


def fresh(client):  # noqa: ARG001 — the database
    with transaction() as session:
        session.execute(delete(DecisionRow))


class TestLabels:
    def test_reason_codes_map_to_labels(self, client):
        fresh(client)
        decide("a", "approve")
        decide("b", "approve", gate=2)
        decide("c", "reject", code="not_my_field")
        decide("d", "reject", code="wrong_level")
        decide("e", "reject", code="wrong_location")
        decide("f", "reject", code="pay_too_low")
        decide("g", "reject", code="applied_elsewhere")
        with transaction() as session:
            got = {lab.job_id: lab.positive for lab in labels(session)}
        assert got == {"a": True, "b": True, "c": False, "d": False}

    def test_rows_without_an_ad_are_left_out(self, client):
        fresh(client)
        decide("a", "approve", ad=None)
        decide("b", "approve")
        with transaction() as session:
            assert [lab.job_id for lab in labels(session)] == ["b"]

    def test_one_label_per_job_the_latest_decision(self, client):
        fresh(client)
        decide("a", "approve")
        decide("a", "approve", gate=2)
        with transaction() as session:
            assert [(lab.job_id, lab.positive) for lab in labels(session)] == [("a", True)]

    def test_a_label_carries_its_role_family(self, client):
        fresh(client)
        decide("a", "approve", title="Junior FP&A Analyst")
        decide("b", "approve", title=None)
        with transaction() as session:
            got = {lab.job_id: lab.family for lab in labels(session)}
        assert got["a"] == "finance" and got["b"] == "other"


class TestMetrics:
    def test_auc_is_one_when_every_approval_outranks_every_reject(self):
        assert auc([9, 8, 7.5], [3, 2, 4, 1, 5]) == 1.0

    def test_auc_counts_ties_as_half(self):
        assert auc([5, 5, 5], [5, 5, 5, 5, 5]) == 0.5

    def test_auc_is_none_below_five_negatives(self):
        assert auc([9, 8], [3, 2, 1, 1]) is None
        assert auc([], [1, 2, 3, 4, 5]) is None

    def test_agreement_counts_positives_above_and_negatives_below_the_bar(self):
        rows = [(True, 7.0), (True, 5.0), (False, 4.0), (False, 8.0), (True, None)]
        assert agreement(rows, bar=6.5) == 0.5  # 2 of the 4 scored rows agree
        assert agreement([], bar=6.5) is None


# ---- Task 2: the run, the budget and the gate ----

import pytest  # noqa: E402

from wera_agent import eval_accounts  # noqa: E402
from wera_agent.eval_accounts import AccountsReport, gate, summarise  # noqa: E402


def scored(
    n_pos: int, n_neg: int, *, fit_pos: float = 8.0, fit_neg: float = 3.0, family: str = "finance", account: str = "acc-1"
):
    return [eval_accounts.Scored(account=account, family=family, positive=True, fit=fit_pos, match=0.8) for _ in range(n_pos)] + [
        eval_accounts.Scored(account=account, family=family, positive=False, fit=fit_neg, match=0.2) for _ in range(n_neg)
    ]


class TestTheReport:
    def test_below_15_usable_reports_not_enough_data(self):
        report = summarise(scored(10, 2), model="m", bar=4.0, cost_usd=0.0)
        (account,) = report.accounts
        assert account.status == "not enough data" and account.usable == 12
        assert account.auc_fit is None  # under 5 negatives: never a misleading 1.0

    def test_enough_data_reports_agreement_and_auc(self):
        report = summarise(scored(15, 5), model="m", bar=4.0, cost_usd=0.0)
        (account,) = report.accounts
        assert account.status == "ok" and account.agreement == 1.0 and account.auc_fit == 1.0 and account.auc_match == 1.0

    def test_report_contains_no_cv_or_job_text(self):
        text = eval_accounts.as_markdown(summarise(scored(15, 5), model="m", bar=4.0, cost_usd=0.0))
        assert "An ad." not in text and "Graduate" not in text
        assert "acc-1" in text and "finance" in text


class TestTheGate:
    def report(self, agreement_pos: float) -> AccountsReport:
        # 20 rows in finance: `agreement_pos` of the positives score over the bar.
        good = round(20 * agreement_pos)
        rows = scored(good, 0) + scored(20 - good, 0, fit_pos=2.0) + scored(0, 5)
        return summarise(rows, model="m", bar=4.0, cost_usd=0.0)

    def test_gate_passes_an_unchanged_model(self):
        base = self.report(0.9)
        assert gate(base, base, golden_base=0.7, golden_new=0.7).passed

    def test_gate_fails_when_a_family_drops_more_than_5_points(self):
        result = gate(self.report(0.9), self.report(0.8), golden_base=0.7, golden_new=0.7)
        assert not result.passed and any("finance" in r for r in result.reasons)

    def test_gate_fails_when_golden_agreement_falls(self):
        base = self.report(0.9)
        result = gate(base, base, golden_base=0.7, golden_new=0.65)
        assert not result.passed and any("golden" in r.lower() for r in result.reasons)


class TestTheRun:
    def test_live_database_is_read_only(self, client):  # noqa: ARG002 — the database
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError

        from wera_agent.db.session import transaction

        with transaction() as session, eval_accounts.read_only(session), pytest.raises(DBAPIError):
            session.execute(text("insert into kv (user_id, key, value) values ('x', 'y', '1')"))

    def test_budget_stops_scoring_at_max_usd(self):
        spent = []

        def score(label):
            spent.append(label.job_id)
            return 7.0, 0.5, 0.40  # fit, match, cost of this call

        labels = [
            eval_accounts.Labelled(
                account="a", job_id=f"j{i}", family="finance", title="T", positive=True, ad="x", fit_total=None
            )
            for i in range(10)
        ]
        rows, cost, stopped = eval_accounts.score_all(labels, score=score, max_usd=1.0)
        assert stopped and len(spent) == 3 and cost == pytest.approx(1.2)
        assert len(rows) == 3


class TestARealRun:
    def test_decisions_without_a_title_each_score(self, client):
        """20 Dec, live: untitled decisions (before 0013's snapshot) all became "Role at Employer" and
        collided on one dedupe key in the scratch database."""
        fresh(client)
        decide("a", "approve", title=None, ad="Build reports in Excel. " * 20)
        decide("b", "approve", title=None, ad="Model the numbers in SQL. " * 20)
        report = eval_accounts.run(["local"], max_usd=1.0)
        (account,) = report.accounts
        assert account.usable == 2
