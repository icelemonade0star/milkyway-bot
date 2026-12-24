"""PR 편집 또는 dev 병합 시 파일 전체가 같은 기준에서 PR 검사를 통과했는지 확인한다."""

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def github(path: str) -> Any:
    result = subprocess.run(
        ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/{path}"],
        capture_output=True, check=True, text=True, timeout=8,
    )
    return json.loads(result.stdout)


def test_step(pr: dict, base: str, tree: str) -> str:
    return f"Run tests ({pr['base']['ref']} #{pr['number']} {base} {pr['head']['sha']} {tree})"


def verified_run(event: dict, parents: list[str], tree: str, get: Callable[[str], Any]) -> int | None:
    if (event["ref"] != "refs/heads/dev" or event["forced"] or len(parents) not in (1, 2)
            or parents[0] != event["before"]):
        return None

    repo = event["repository"]["full_name"]
    sha = event["after"]
    merged = [
        pr for pr in get(f"commits/{sha}/pulls")
        if pr["merged_at"] and pr["merge_commit_sha"] == sha and pr["base"]["ref"] == "dev"
        and pr["base"]["repo"]["full_name"] == repo
    ]
    if len(merged) != 1:
        return None
    pr = merged[0]
    head = pr["head"]["sha"]
    if len(parents) == 2 and parents[1] != head:
        return None
    return previous_success(pr, parents[0], tree, get)


def previous_success(pr: dict, base: str, tree: str, get: Callable[[str], Any],
                     current_run: int | None = None) -> int | None:
    repo = pr["base"]["repo"]["full_name"]
    if pr["head"]["repo"]["full_name"] != repo:
        return None
    head = pr["head"]["sha"]
    expected = test_step(pr, base, tree)
    runs = get(f"actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}&per_page=10")
    for run in runs["workflow_runs"]:
        if current_run is not None and run["id"] >= current_run:
            continue
        if (run["event"] != "pull_request" or run["head_sha"] != head
                or run["head_repository"]["full_name"] != repo or run["head_branch"] != pr["head"]["ref"]):
            continue
        if run["conclusion"] != "success":
            return None
        jobs = get(f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs")["jobs"]
        checks = {job["name"]: job for job in jobs}
        if checks["ci-required"]["conclusion"] != "success":
            return None
        # 결과를 재사용한 편집 실행을 건너뛰고 실제 테스트를 실행한 기록까지 확인한다.
        if checks["test"]["conclusion"] == "skipped" and checks["dependencies"]["conclusion"] == "skipped":
            continue
        if any(checks[name]["conclusion"] != "success" for name in ("security", "dependencies", "test")):
            return None
        if any(step["name"] == expected and step["conclusion"] == "success" for step in checks["test"]["steps"]):
            return run["id"]
        return None
    return None


def main() -> None:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    parents = git("show", "-s", "--format=%P", "HEAD").split()
    tree = git("rev-parse", "HEAD^{tree}")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        try:
            if os.environ["GITHUB_EVENT_NAME"] == "pull_request":
                pr = event["pull_request"]
                if parents != [pr["base"]["sha"], pr["head"]["sha"]]:
                    return
                print("test_step=" + test_step(pr, parents[0], tree), file=output)
                if os.environ.get("METADATA_ONLY") != "true":
                    return
                run = previous_success(pr, parents[0], tree, github, int(os.environ["GITHUB_RUN_ID"]))
            else:
                run = verified_run(event, parents, tree, github)
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
            print("PR 검증 기록을 확인할 수 없어 전체 테스트를 실행합니다.")
            return
        if run:
            print(f"동일한 병합 결과를 검증한 PR 실행 {run}의 테스트를 재사용합니다.")
            print("reused=true", file=output)


if __name__ == "__main__":
    main()
