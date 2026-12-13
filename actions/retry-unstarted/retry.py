"""Run again the jobs GitHub never started, and only those runs where nothing else went wrong.

A job that got no runner says nothing about the code. A job that ran and failed does, and is never
run again here: a retry that can hide a defect is worse than a red run.
"""

import json
import os
import subprocess
import sys
import time

ATTEMPTS = 4
PAUSE = 120


def never_started(job: dict) -> bool:
    return job["conclusion"] == "cancelled" and not job["steps"] and not job["runner_name"]


def decide(run: dict, newest_sha: str, jobs: list) -> tuple[bool, str]:
    """(whether to run it again, why)"""
    if run["run_attempt"] >= ATTEMPTS:
        return False, f"attempt {run['run_attempt']} was the last one"
    if newest_sha != run["head_sha"]:
        return False, "a newer push replaced this run"
    dropped = [job["name"] for job in jobs if never_started(job)]
    failed = [
        job["name"] for job in jobs if job["conclusion"] not in ("success", "skipped", "neutral") and not never_started(job)
    ]
    if failed:
        return False, f"ran and did not pass: {', '.join(failed)}"
    if not dropped:
        return False, "every job started"
    return True, f"never started: {', '.join(dropped)}"


def _gh(*arguments: str) -> bytes:
    command = ["gh", "api", *arguments]  # the runner's own gh, with paths built from GitHub's event
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, timeout=60).stdout  # noqa: S603


def main() -> None:
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as file:
        run = json.load(file)["workflow_run"]
    root = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions"
    newest = json.loads(
        _gh("-X", "GET", f"{root}/workflows/{run['workflow_id']}/runs", "-f", f"branch={run['head_branch']}", "-f", "per_page=1")
    )["workflow_runs"]
    listing = json.loads(_gh(f"{root}/runs/{run['id']}/jobs?per_page=100"))
    if listing["total_count"] > len(listing["jobs"]):
        sys.exit("the run has more jobs than one page: not judged")
    again, why = decide(run, newest[0]["head_sha"] if newest else "", listing["jobs"])
    print(f"{'running it again' if again else 'left alone'}: {why}", flush=True)
    if again:
        time.sleep(PAUSE * run["run_attempt"])  # room for the pool to recover
        _gh("-X", "POST", f"{root}/runs/{run['id']}/rerun-failed-jobs")


if __name__ == "__main__":
    main()
