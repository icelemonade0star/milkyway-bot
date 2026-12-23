import json
from subprocess import TimeoutExpired
from unittest.mock import Mock

import pytest

from scripts import ci_reuse


@pytest.fixture
def proof(monkeypatch, tmp_path):
    """실제 PR 단계 이름을 기록한 뒤 동일한 병합 결과를 push 이벤트로 검증한다."""
    event = tmp_path / "event.json"
    output = tmp_path / "output"
    monkeypatch.setenv("METADATA_ONLY", "false")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setattr(ci_reuse, "git", Mock(side_effect=["base head", "tree"]))
    repo = {"full_name": "owner/bot"}
    pr = {
        "number": 7, "merged_at": "2026-01-01", "merge_commit_sha": "merge",
        "base": {"repo": repo, "sha": "base", "ref": "dev"},
        "head": {"repo": repo, "sha": "head", "ref": "feature/example"},
    }
    event.write_text(json.dumps({"number": 7, "pull_request": pr}))
    ci_reuse.main()
    step = output.read_text().strip().removeprefix("test_step=")
    output.write_text("")
    push = {"repository": repo, "before": "base", "after": "merge", "ref": "refs/heads/dev", "forced": False}
    event.write_text(json.dumps(push))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    run = {
        "event": "pull_request", "head_sha": "head", "head_repository": repo,
        "head_branch": "feature/example", "conclusion": "success", "id": 8, "run_attempt": 1,
    }
    jobs = [
        {"name": "ci-required", "conclusion": "success"},
        {"name": "test", "conclusion": "success", "steps": [{"name": step, "conclusion": "success"}]},
        {"name": "dependencies", "conclusion": "success"},
        {"name": "security", "conclusion": "success"},
    ]
    get = Mock(side_effect=[[pr], {"workflow_runs": [run]}, {"jobs": jobs}])
    monkeypatch.setattr(ci_reuse, "github", get)
    return push, pr, run, jobs, get, output


@pytest.mark.parametrize("parents", [["base"], ["base", "head"]])
def test_reuses_squash_or_merge_only_after_full_success(proof, parents):
    push, _, _, _, get, _ = proof
    assert ci_reuse.verified_run(push, parents, "tree", get) == 8


@pytest.mark.parametrize("change", ["tree", "base", "head", "fork", "main", "force", "other_pr", "other_merge"])
def test_changed_merge_is_not_reused(proof, change):
    push, pr, _, _, get, _ = proof
    parents = ["base", "head"]
    tree = "tree"
    if change == "tree":
        tree = "changed"
    elif change == "base":
        parents[0] = push["before"] = "updated"
    elif change == "head":
        parents[1] = "different"
    elif change == "fork":
        pr["head"]["repo"] = {"full_name": "fork/bot"}
    elif change == "main":
        push["ref"] = "refs/heads/main"
    elif change == "force":
        push["forced"] = True
    elif change == "other_pr":
        pr["number"] = 9
    elif change == "other_merge":
        pr["merge_commit_sha"] = "different"
    assert ci_reuse.verified_run(push, parents, tree, get) is None


@pytest.mark.parametrize("result", ["failure", None, "skipped", "cancelled"])
def test_unsuccessful_or_skipped_checks_never_count_as_proof(proof, result):
    push, pr, run, jobs, _, _ = proof
    for item in [run, *jobs, jobs[1]["steps"][0]]:
        get = Mock(side_effect=[[pr], {"workflow_runs": [run]}, {"jobs": jobs}])
        item["conclusion"] = result
        assert ci_reuse.verified_run(push, ["base"], "tree", get) is None
        item["conclusion"] = "success"


def test_metadata_run_does_not_replace_code_checks(proof):
    push, pr, run, jobs, get, _ = proof
    get.side_effect = [
        [pr], {"workflow_runs": [dict(run, id=9), run]},
        {"jobs": [jobs[0], {"name": "test", "conclusion": "skipped"},
                  {"name": "dependencies", "conclusion": "skipped"}]}, {"jobs": jobs},
    ]
    assert ci_reuse.verified_run(push, ["base"], "tree", get) == 8


@pytest.mark.parametrize("error", [TimeoutExpired("gh", 8), KeyError("jobs")])
def test_missing_evidence_runs_full_suite(proof, monkeypatch, error):
    _, _, _, _, get, output = proof
    get.side_effect = error
    monkeypatch.setattr(ci_reuse, "git", Mock(side_effect=["base", "tree"]))
    ci_reuse.main()
    assert output.read_text() == ""


@pytest.mark.parametrize("result", ["success", "failure", None])
def test_edit_rechecks_the_same_merge_before_reusing_results(proof, monkeypatch, result):
    _, pr, run, jobs, get, output = proof
    (output.parent / "event.json").write_text(json.dumps({"number": 7, "pull_request": pr}))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("METADATA_ONLY", "true")
    monkeypatch.setenv("GITHUB_RUN_ID", "9")
    monkeypatch.setattr(ci_reuse, "git", Mock(side_effect=["base head", "tree"]))
    get.side_effect = [
        {"workflow_runs": [dict(run, id=9, conclusion=None), dict(run, conclusion=result)]},
        {"jobs": jobs},
    ]
    ci_reuse.main()
    assert ("reused=true" in output.read_text().splitlines()) == (result == "success")


def test_edit_cannot_reuse_a_check_from_a_different_target(proof):
    _, pr, run, jobs, get, _ = proof
    pr["base"]["ref"] = "main"
    get.side_effect = [{"workflow_runs": [run]}, {"jobs": jobs}]
    assert ci_reuse.previous_success(pr, "base", "tree", get, 9) is None
