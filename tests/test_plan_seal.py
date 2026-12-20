"""The plan's life cycle: the template, applying a plan, and changes made outside aquifer."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from aquifer.bot.render import render_report
from aquifer.service import ServiceError
from aquifer.tasks import run_task
from aquifer.workspace import Workspace, plan_changed, seal_plan

from test_cli_workflow import PLAN, PRICES, run, seed
from test_service import service

TODAY = dt.date(2026, 12, 20)


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    home = tmp_path / "data"
    assert run(home, "init") == 0
    (home / "plan.toml").write_text(PLAN)
    (home / "prices.csv").write_text(PRICES)
    seed(home)
    return Workspace.locate(home)


def edit(ws: Workspace) -> None:
    ws.plan.write_text(ws.plan.read_text().replace("amount = 500.0", "amount = 900.0"))


def test_the_first_valid_plan_is_trusted_and_a_template_is_never_sealed(tmp_path: Path) -> None:
    home = tmp_path / "fresh"
    assert run(home, "init") == 0
    assert run(home, "status") == 2           # the template does not load
    assert not Workspace.locate(home).seal.exists()
    (home / "plan.toml").write_text(PLAN)
    assert not plan_changed(Workspace.locate(home))
    assert Workspace.locate(home).seal.exists()


def test_status_warns_until_the_change_is_accepted(ws: Workspace,
                                                    capsys: pytest.CaptureFixture[str]) -> None:
    assert not plan_changed(ws)
    edit(ws)
    assert run(ws.home, "status") == 0
    assert "plan.toml changed without `aquifer plan apply`" in capsys.readouterr().out
    assert run(ws.home, "plan", "accept") == 0
    assert run(ws.home, "status") == 0
    assert "changed without" not in capsys.readouterr().out


def test_plan_apply_seals_the_new_plan(ws: Workspace, tmp_path: Path) -> None:
    assert not plan_changed(ws)
    proposal = tmp_path / "proposal.toml"
    proposal.write_text(PLAN.replace("amount = 500.0", "amount = 700.0"))
    assert run(ws.home, "plan", "apply", str(proposal), "-y") == 0
    assert not plan_changed(ws)


def test_the_weekly_check_reports_it(ws: Workspace) -> None:
    seal_plan(ws)
    quiet = run_task("check", ws, TODAY, None)
    edit(ws)
    report = run_task("check", ws, TODAY, None)
    assert report.plan_changed and report.needs_attention
    assert not quiet.plan_changed
    assert "plan.toml ha cambiado" in render_report("es", report)
    assert "plan.toml ha cambiado" in render_report("es", run_task("recommend", ws, TODAY, None))


def test_the_agent_hears_it(ws: Workspace) -> None:
    seal_plan(ws)
    edit(ws)
    svc = service(ws.home)
    assert svc.status().summary.startswith("⚠️ plan.toml changed")
    check = svc.check(refresh_prices=False)
    assert check.needs_attention
    assert any("plan.toml changed" in reason for reason in check.reasons)


def test_a_proposal_can_replace_the_template(tmp_path: Path) -> None:
    """Right after `aquifer init` (or a Hermes install), the plan is a template."""
    home = tmp_path / "fresh"
    assert run(home, "init") == 0
    proposal = tmp_path / "mine.toml"
    proposal.write_text(PLAN)
    assert run(home, "plan", "check", str(proposal)) == 0
    assert run(home, "plan", "apply", str(proposal), "-y") == 0
    assert Workspace.locate(home).plan.read_text() == PLAN
    assert not plan_changed(Workspace.locate(home))


def test_the_agent_can_check_a_plan_over_the_template(tmp_path: Path) -> None:
    home = tmp_path / "fresh"
    assert run(home, "init") == 0
    review = service(home).check_plan(PLAN)
    assert review.valid and review.proposal_file
    assert "plan apply plan.proposed.toml -y" in review.summary


def test_with_the_template_reminders_stay_quiet_and_the_rest_explains(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """As right after a Hermes install: no operations, no plan yet."""
    home = tmp_path / "fresh"
    assert run(home, "init") == 0
    capsys.readouterr()
    for task in ("check", "recommend"):
        assert run(home, "notify", task, "--stdout", "--no-fetch", "--always") == 0
    assert run(home, "history") == 0
    assert capsys.readouterr().out == "No operations recorded.\n"
    with pytest.raises(ServiceError, match="still the empty template"):
        service(home).status()


def test_holdings_names_assets_by_alias(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert run(ws.home, "holdings") == 0
    out = capsys.readouterr().out
    assert "world" in out and "ZZ0000000016" not in out
