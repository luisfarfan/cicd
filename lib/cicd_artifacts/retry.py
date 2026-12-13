"""Run again the jobs GitHub never started, and only those runs where nothing else went wrong.

A job that got no runner says nothing about the code. A job that ran and failed does, and is never
run again here: a retry that can hide a defect is worse than a red run.
"""

import json
import time
import urllib.parse
from collections.abc import Mapping

from . import ConfigError, github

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


def retry(env: Mapping) -> None:
    with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as file:
        run = json.load(file)["workflow_run"]
    branch = urllib.parse.quote(run["head_branch"], safe="")
    newest = github.get(f"actions/workflows/{run['workflow_id']}/runs?branch={branch}&per_page=1", env)["workflow_runs"]
    listing = github.get(f"actions/runs/{run['id']}/jobs?per_page=100", env)
    if listing["total_count"] > len(listing["jobs"]):
        raise ConfigError("the run has more jobs than one page: not judged")
    again, why = decide(run, newest[0]["head_sha"] if newest else "", listing["jobs"])
    print(f"{'running it again' if again else 'left alone'}: {why}", flush=True)
    if again:
        time.sleep(PAUSE * run["run_attempt"])  # room for the pool to recover
        github.rerun_failed(run["id"], env)
