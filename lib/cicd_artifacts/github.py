"""GitHub is the authority on runs and jobs. This module only asks it."""

import dataclasses
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Mapping

from . import ConfigError, NotFound, Rejected, StorageError


def rerun_failed(run_id: int, env: Mapping) -> None:
    """Ask for the failed jobs of a run again. Asked once: a lost answer may hide a rerun that started."""
    request = urllib.request.Request(
        f"{env.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{env['GITHUB_REPOSITORY']}/actions/runs/{run_id}/rerun-failed-jobs",
        headers={"Authorization": f"Bearer {env['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30):
        pass


def get(path, env=os.environ, sleep=time.sleep):
    token = env.get("GITHUB_TOKEN")
    if not token:
        raise ConfigError("GITHUB_TOKEN is required to ask GitHub about a run ('permissions: actions: read')")
    request = urllib.request.Request(
        f"{env.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{env['GITHUB_REPOSITORY']}/{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise NotFound(f"GitHub knows no {path}") from error
            if error.code < 500 and error.code != 429:
                raise ConfigError(f"GitHub refused {path}: HTTP {error.code}") from error
            problem = f"HTTP {error.code}"
        except (OSError, ValueError) as error:
            problem = str(error)
        if attempt < 3:
            sleep(2**attempt)
    raise StorageError(f"GitHub did not answer {path}: {problem}")


@dataclasses.dataclass(frozen=True)
class Source:
    """The run a consumer is willing to trust: which one, of what workflow and commit, for which events."""

    run_id: str
    workflow: str
    sha: str
    events: tuple = ("push",)


def certified_run(source, ask=get):
    """The run, if GitHub says that today it stands as a success of that workflow on that commit."""
    run = ask(f"actions/runs/{int(source.run_id)}")
    expected = {
        "status": (run["status"], ["completed"]),
        "conclusion": (run["conclusion"], ["success"]),
        "workflow": (run["path"].split("@")[0], [source.workflow]),
        "commit": (run["head_sha"], [source.sha]),
        "event": (run["event"], source.events),
        "head repository": ((run.get("head_repository") or {}).get("id"), [run["repository"]["id"]]),
    }
    wrong = [f"{name} is {actual}" for name, (actual, allowed) in expected.items() if actual not in allowed]
    if wrong:
        raise Rejected(f"run {source.run_id} does not certify: {', '.join(wrong)}")
    return run


def successful_job(claims, ask=get):
    """The job GitHub signed for must belong to that run and attempt, and have finished well."""
    job = ask(f"actions/jobs/{int(claims['check_run_id'])}")
    facts = (str(job["run_id"]), str(job["run_attempt"]), job["status"], job["conclusion"])
    if facts != (claims["run_id"], claims["run_attempt"], "completed", "success"):
        raise Rejected(f"the job that produced the artifact does not stand: {job['name']} is {job['conclusion']}")
    return job
