"""Findings grouped by repository, worst first."""

from __future__ import annotations

from observability import security

from .conftest import finding


def test_an_upstream_wait_is_not_to_act_on_and_a_waiver_is_never_open() -> None:
    [repo] = security.build(
        [
            finding(Fixable=False),
            finding(Severity="high", CveId="", RuleId="secret", Fixable=False),
            finding(Tool="checkov", State="accepted", Severity="waived", Summary=""),
        ]
    )
    assert (len(repo.actionable), len(repo.waiting), len(repo.waivers)) == (1, 1, 1)
    assert repo.worst == "high"


def test_clean_unscanned_and_waiting_repos_read_apart_and_sort_after_the_bad_ones() -> None:
    repos = security.build(
        [
            finding(Repo="a-clean", Tool="none", Severity=""),
            finding(Repo="b-unscanned", Tool="off", RuleId="code scanning", Severity=""),
            finding(Repo="b-unscanned", Tool="off", RuleId="Dependabot", Severity=""),
            finding(Repo="c-waiting", Fixable=False),
            finding(Repo="d-bad", Severity="low"),
        ]
    )
    assert [(r.repo, r.worst) for r in repos] == [
        ("d-bad", "low"),
        ("b-unscanned", "not scanned"),
        ("c-waiting", "waiting upstream"),
        ("a-clean", "clean"),
    ]


def test_only_a_github_address_becomes_a_link() -> None:
    [repo] = security.build([finding(AlertUrl="javascript:alert(1)")])
    assert repo.open[0].link is None


def test_a_repo_with_one_source_off_is_partly_scanned_and_never_clean() -> None:
    off = finding(Tool="off", RuleId="code scanning", Severity="")
    [repo] = security.build([off])
    assert (repo.worst, repo.off, repo.open) == ("partly scanned", ["code scanning"], [])
    [waiting] = security.build([off, finding(Fixable=False)])
    assert waiting.worst == "partly scanned"
