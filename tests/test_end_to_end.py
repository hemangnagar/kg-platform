from kg.pack import load_pack
from kg.pipeline import pilot, run_all
from kg.store import Store


def _quiet(*a, **k):
    pass


def test_childcare_finds_every_planted_problem(state):
    pk = load_pack("childcare")
    res = run_all(pk, log=_quiet)
    failed = [g for g in res["golden"] if not g["passed"]]
    assert not failed, failed
    store = Store.for_pack("childcare")
    over = {n for r in store.findings("over_capacity") for n in r["payload"]["nodes"]}
    assert {"Provider:P007", "Provider:P013", "Provider:P029"} <= over


def test_enron_fixture_offline(enron_fixture, no_network):
    pk = load_pack("enron")
    res = run_all(pk, provider="offline", log=_quiet)
    failed = [g for g in res["golden"] if not g["passed"]]
    assert not failed, failed
    # the duplicate inbox copy is merged into the sender's copy
    assert res["ingest"]["documents"] == 104


def test_made_up_quote_is_rejected(enron_fixture):
    pk = load_pack("enron")
    run_all(pk, provider="offline", log=_quiet)
    store = Store.for_pack("enron")
    rows = store.db.execute("select reason from rejected").fetchall()
    assert any("quote" in r[0] for r in rows)


def test_pilot_dry_run_spends_nothing(enron_fixture, no_network):
    pk = load_pack("enron")
    res = pilot(pk, confirm_spend=False, log=_quiet)
    assert res["estimate"]["cost_usd"] > 0
    assert "dry run" in res["extract"]["skipped"]
    assert Store.for_pack("enron").total_spend() == 0


def test_spend_cap_blocks_before_any_call(enron_fixture, no_network, monkeypatch):
    import pytest

    from kg.providers import BudgetExceeded

    pk = load_pack("enron")
    monkeypatch.setattr(pk.meta.cost, "spend_cap_usd", 0.0001)
    with pytest.raises(BudgetExceeded):
        pilot(pk, confirm_spend=True, log=_quiet)
