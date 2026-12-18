"""Phase 3: price sources and the safe update, offline (canned answers, no network)."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aquifer import cli
from aquifer.contracts import AssetSpec, Plan, PriceQuote
from aquifer.io import load_prices, save_prices
from aquifer.sources import SourceError, default_sources, update_prices
from aquifer.sources import ft, justetf, yahoo

FUND, ETF, OTHER = "ZZ0000000016", "ZZ0000000040", "ZZ0000000024"
TODAY = dt.date(2026, 12, 18)


# ----------------------------------------------------------------------- canned pages


def ft_page(rows: list[tuple[str, str]], currency: str = "EUR") -> str:
    """An FT historical page: ``rows`` of (long date, close), newest first."""
    body = "".join(
        f'<tr><td class="mod-ui-table__cell--text"><span class="mod-ui-hide-small-below">{d}'
        f'</span><span class="mod-ui-hide-medium-above">short</span></td>'
        f"<td>{c}</td><td>{c}</td><td>{c}</td><td>{c}</td><td>0</td></tr>"
        for d, c in rows
    )
    config = json.dumps({"symbol": "X", "currency": currency}).replace('"', "&quot;")
    return (f'<div data-mod-config="{config}"></div><table><thead><tr><th>Date</th><th>Open'
            f"</th></tr></thead><tbody>{body}</tbody></table>")


FT_FUND = ft_page([("Thursday, December 17, 2026", "62.95"),
                   ("Wednesday, December 16, 2026", "61.38")])
FT_ETF = ft_page([("Friday, December 18, 2026", "1,130.16")])
FT_SEARCH = json.dumps({"data": {"security": [
    {"symbol": "IWDA:LSE:USD", "assetClass": "ETFs"},
    {"symbol": "IWDA:AEX:EUR", "assetClass": "ETFs"},
    {"symbol": "EUNL:GER:EUR", "assetClass": "ETFs"},
]}})
JUSTETF = json.dumps({"latestQuote": {"raw": 130.12, "localized": "130.12"},
                      "latestQuoteDate": "2026-12-18"})


def yahoo_answer(price: float, currency: str = "EUR", when: int = 1797_580_800) -> str:
    return json.dumps({"chart": {"result": [{"meta": {
        "currency": currency, "regularMarketPrice": price, "regularMarketTime": when}}],
        "error": None}})


class FakeWeb:
    """A getter that answers by URL substring and records every request."""

    def __init__(self, answers: dict[str, str | Exception]) -> None:
        self.answers = answers
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        for key, answer in self.answers.items():
            if key in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer.encode()
        raise SourceError(f"HTTP 404 from {url}")


def spec(isin: str = FUND, kind: str = "fund", **extra: Any) -> AssetSpec:
    return AssetSpec.model_validate({"isin": isin, "kind": kind, "target_weight": 0.5, **extra})


def plan(*assets: dict[str, Any]) -> Plan:
    rows = list(assets) or [
        {"isin": FUND, "name": "Fund", "kind": "fund", "target_weight": 0.5},
        {"isin": ETF, "name": "ETF", "kind": "etf", "target_weight": 0.5},
    ]
    return Plan.model_validate({"schema_version": 1, "assets": rows})


def stored(isin: str, price: float, date: str = "2026-12-15") -> PriceQuote:
    return PriceQuote.model_validate({"isin": isin, "date": date, "price": price,
                                      "source": "manual"})


# ------------------------------------------------------------------------- the plan


def test_plan_accepts_and_checks_price_sources() -> None:
    assert spec(price_source="ft", price_symbol="ZZ0000000016:EUR").price_source == "ft"
    with pytest.raises(ValidationError, match="needs a price_symbol"):
        spec(ETF, "etf", price_source="yahoo")
    with pytest.raises(ValidationError, match="justETF only has ETFs"):
        spec(price_source="justetf")
    with pytest.raises(ValidationError, match="needs a price_source"):
        spec(price_symbol="X")
    with pytest.raises(ValidationError):
        spec(price_source="bloomberg")


def test_default_sources() -> None:
    assert default_sources(spec()) == ("ft",)
    assert default_sources(spec(ETF, "etf")) == ("justetf", "ft")
    assert default_sources(spec(ETF, "etf", price_source="yahoo", price_symbol="X.DE")) == (
        "yahoo",)


# ---------------------------------------------------------------------------- parsers


def test_ft_history_is_parsed_newest_first() -> None:
    assert ft.parse_history(FT_FUND) == [(dt.date(2026, 12, 17), 62.95),
                                         (dt.date(2026, 12, 16), 61.38)]
    assert ft.parse_history(FT_ETF) == [(dt.date(2026, 12, 18), 1130.16)]


@pytest.mark.parametrize("page", ["<html>no table</html>", ft_page([("Someday", "1.0")])])
def test_ft_unreadable_pages_fail_loudly(page: str) -> None:
    with pytest.raises(SourceError, match="FT"):
        ft.parse_history(page)


def test_ft_picks_a_eur_listing_xetra_first() -> None:
    assert ft.pick_listing(ft.parse_search(FT_SEARCH)) == "EUNL:GER:EUR"
    assert ft.pick_listing([("A:XXX:EUR", "ETFs"), ("B:AEX:EUR", "ETFs")]) == "B:AEX:EUR"
    assert ft.pick_listing([("A:XXX:EUR", "ETFs")]) == "A:XXX:EUR"
    with pytest.raises(SourceError, match="no EUR listing"):
        ft.pick_listing([("IWDA:LSE:USD", "ETFs")])
    with pytest.raises(SourceError, match="does not know this ISIN"):
        ft.pick_listing([])
    with pytest.raises(SourceError, match="unreadable search"):
        ft.parse_search("{}")


def test_ft_fund_uses_isin_and_eur() -> None:
    web = FakeWeb({"historical?s=ZZ0000000016:EUR": FT_FUND})
    q = ft.latest(spec(), web)
    assert (q.date, q.price, q.source) == (dt.date(2026, 12, 17), 62.95, "ft:ZZ0000000016:EUR")
    assert web.urls == ["https://markets.ft.com/data/funds/tearsheet/historical?s=ZZ0000000016:EUR"]


def test_ft_etf_searches_its_listing() -> None:
    web = FakeWeb({"searchsecurities?query=ZZ0000000040": FT_SEARCH,
                   "etfs/tearsheet/historical?s=EUNL:GER:EUR": FT_ETF})
    assert ft.latest(spec(ETF, "etf"), web).source == "ft:EUNL:GER:EUR"


def test_ft_refuses_another_currency_and_honours_the_symbol() -> None:
    web = FakeWeb({"historical?s=X:USD": ft_page([("Friday, December 18, 2026", "1")], "USD")})
    with pytest.raises(SourceError, match="USD, not EUR"):
        ft.latest(spec(price_source="ft", price_symbol="X:USD"), web)


def test_justetf_quote() -> None:
    assert justetf.parse_quote(JUSTETF) == (dt.date(2026, 12, 18), 130.12, "")
    web = FakeWeb({"etfs/ZZ0000000040/quote": JUSTETF})
    assert justetf.latest(spec(ETF, "etf"), web).source == "justetf"
    with pytest.raises(SourceError, match="justETF"):
        justetf.parse_quote('{"latestQuote": {}}')
    with pytest.raises(SourceError, match="unreadable answer"):
        justetf.parse_quote("<html>")


def test_justetf_records_the_venue_and_explains_an_unknown_isin() -> None:
    venue = json.dumps({**json.loads(JUSTETF), "quoteTradingVenue": "XETRA"})
    assert justetf.latest(spec(ETF, "etf"), FakeWeb({"quote": venue})).source == "justetf:XETRA"
    empty = json.dumps({"latestQuote": None, "latestQuoteDate": None})
    with pytest.raises(SourceError, match="no quote for this ISIN"):
        justetf.latest(spec(ETF, "etf"), FakeWeb({"quote": empty}))


def search(*rows: tuple[str, str]) -> str:
    return json.dumps({"data": {"security": [
        {"symbol": s, "assetClass": c} for s, c in rows]}})


@pytest.mark.parametrize(("listings", "hint"), [
    ((("ZZ0000000016:USD", "Funds"),), "only has ZZ0000000016:USD: use the EUR share class"),
    ((("ABC:GER:EUR", "ETFs"),), 'lists it as an ETF: set kind = "etf"'),
    ((), "does not know this ISIN"),
])
def test_ft_explains_why_a_fund_has_no_eur_price(listings: tuple[tuple[str, str], ...],
                                                 hint: str) -> None:
    web = FakeWeb({"historical": "<html>no table</html>", "searchsecurities": search(*listings)})
    with pytest.raises(SourceError, match="no price for ZZ0000000016:EUR") as err:
        ft.latest(spec(), web)
    assert hint in str(err.value)


def test_ft_diagnosis_survives_a_failed_search_and_a_given_symbol_is_not_diagnosed() -> None:
    web = FakeWeb({"historical": "<html>no table</html>"})
    with pytest.raises(SourceError, match="search did not answer"):
        ft.latest(spec(), web)
    with pytest.raises(SourceError, match="no price table"):
        ft.latest(spec(price_source="ft", price_symbol="X:EUR"), web)
    assert not any("search" in url for url in web.urls[2:])


def test_yahoo_chart() -> None:
    date, price, currency = yahoo.parse_chart(yahoo_answer(80.5))
    assert (price, currency) == (80.5, "EUR") and date.year == 2026
    with pytest.raises(SourceError, match="Yahoo"):
        yahoo.parse_chart(json.dumps({"chart": {"result": None, "error": {"code": "Not Found"}}}))
    asset = spec(ETF, "etf", price_source="yahoo", price_symbol="EUNL.DE")
    assert yahoo.latest(asset, FakeWeb({"chart/EUNL.DE": yahoo_answer(80.5)})).price == 80.5
    with pytest.raises(SourceError, match="USD, not EUR"):
        yahoo.latest(asset, FakeWeb({"chart/EUNL.DE": yahoo_answer(80.5, "USD")}))


# ------------------------------------------------------------------------ the update


def both(fund: str | Exception = FT_FUND, etf: str | Exception = JUSTETF) -> FakeWeb:
    return FakeWeb({"funds/tearsheet": fund, "justetf.com": etf})


def test_first_fetch_fills_an_empty_file() -> None:
    result = update_prices(plan(), (), both(), TODAY)
    assert [c.status for c in result.changes] == ["updated", "updated"]
    assert [q.isin for q in result.quotes] == [FUND, ETF]


def test_same_quote_is_unchanged_and_an_older_one_is_kept() -> None:
    old = [stored(FUND, 62.95, "2026-12-17"), stored(ETF, 131.0, "2026-12-19")]
    result = update_prices(plan(), old, both(), dt.date(2026, 12, 20))
    fund, etf = result.changes
    assert fund.status == "unchanged"
    assert etf.status == "kept" and "older than the stored" in etf.detail
    assert result.quotes[1] == old[1]


def test_a_future_date_is_refused() -> None:
    result = update_prices(plan(), [stored(ETF, 130.0)], both(), dt.date(2026, 12, 17))
    etf = result.changes[1]
    assert etf.status == "failed" and "after today" in etf.detail
    assert result.quotes[1].price == 130.0


def test_a_large_jump_keeps_the_stored_price_unless_accepted() -> None:
    old = [stored(FUND, 50.0)]
    held = update_prices(plan(), old, both(), TODAY)
    assert held.changes[0].status == "kept" and "+25.9%" in held.changes[0].detail
    assert held.quotes[0] == old[0] and held.kept
    taken = update_prices(plan(), old, both(), TODAY, accept_jumps=True)
    assert taken.changes[0].status == "updated" and taken.quotes[0].price == 62.95
    wide = update_prices(plan(), old, both(), TODAY, max_jump=0.3)
    assert wide.changes[0].status == "updated"
    with pytest.raises(ValueError, match="max_jump"):
        update_prices(plan(), old, both(), TODAY, max_jump=0.0)


def test_an_etf_falls_back_to_ft_when_justetf_fails() -> None:
    web = FakeWeb({"justetf.com": SourceError("HTTP 503"), "searchsecurities": FT_SEARCH,
                   "etfs/tearsheet": FT_ETF, "funds/tearsheet": FT_FUND})
    etf = update_prices(plan(), (), web, TODAY).changes[1]
    assert etf.status == "updated" and etf.new is not None and etf.new.source.startswith("ft:")


def test_a_failed_asset_keeps_its_old_price_and_reports_every_source() -> None:
    old = [stored(ETF, 130.0)]
    result = update_prices(plan(), old, both(etf=SourceError("HTTP 503")), TODAY)
    etf = result.changes[1]
    assert etf.status == "failed" and "justetf: HTTP 503" in etf.detail and "ft:" in etf.detail
    assert result.failed == (etf,) and old[0] in result.quotes


def test_rows_of_assets_outside_the_plan_are_kept_and_duplicates_collapse() -> None:
    old = [stored(OTHER, 9.0), stored(FUND, 60.0, "2026-12-10"), stored(FUND, 61.0, "2026-12-14")]
    result = update_prices(plan(), old, both(), TODAY)
    assert result.changes[0].old == old[2]
    assert [q.isin for q in result.quotes] == [FUND, ETF, OTHER]


# -------------------------------------------------------------------------- the file


def test_prices_are_saved_atomically_with_a_backup(tmp_path: Path) -> None:
    path = tmp_path / "prices.csv"
    quotes = [stored(FUND, 62.95), stored(ETF, 130.12)]
    assert save_prices(quotes, path) is None
    assert load_prices(path) == tuple(quotes)
    first = path.read_text()
    backup = save_prices(quotes[:1], path)
    assert backup == tmp_path / "prices.csv.bak" and backup.read_text() == first
    assert load_prices(path) == (quotes[0],)
    assert not (tmp_path / "prices.csv.tmp").exists()


def run_fetch(monkeypatch: pytest.MonkeyPatch, web: Callable[[str], bytes], *argv: str) -> int:
    monkeypatch.setattr(cli, "http_get", web)
    monkeypatch.setattr(cli, "FETCH_PAUSE", 0.0)
    return cli.main(["fetch", *argv])


def write_plan(tmp_path: Path) -> Path:
    path = tmp_path / "plan.toml"
    path.write_text(
        'schema_version = 1\n'
        f'[[assets]]\nisin = "{FUND}"\nname = "Fund"\nkind = "fund"\ntarget_weight = 0.5\n'
        f'[[assets]]\nisin = "{ETF}"\nname = "ETF"\nkind = "etf"\ntarget_weight = 0.5\n'
    )
    return path


def test_cli_fetch_writes_then_reports_nothing_new(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plan_path, prices = write_plan(tmp_path), tmp_path / "prices.csv"
    assert run_fetch(monkeypatch, both(), "--plan", str(plan_path), "--prices", str(prices)) == 0
    assert "Written" in capsys.readouterr().out and len(load_prices(prices)) == 2
    assert run_fetch(monkeypatch, both(), "--plan", str(plan_path), "--prices", str(prices)) == 0
    assert "Nothing new" in capsys.readouterr().out
    assert not (tmp_path / "prices.csv.bak").exists()


def test_cli_fetch_dry_run_and_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plan_path, prices = write_plan(tmp_path), tmp_path / "prices.csv"
    args = ("--plan", str(plan_path), "--prices", str(prices))
    assert run_fetch(monkeypatch, both(), *args, "--dry-run") == 0
    assert "Dry run" in capsys.readouterr().out and not prices.exists()
    code = run_fetch(monkeypatch, both(etf=SourceError("HTTP 503")), *args)
    out = capsys.readouterr().out
    assert code == 1 and "failed" in out and "HTTP 503" in out
    assert [q.isin for q in load_prices(prices)] == [FUND]
