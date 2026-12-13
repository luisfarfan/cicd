import json
import os
import tempfile
import unittest
from unittest import mock

import support  # noqa: F401  (puts lib/ on the path)
from cicd_artifacts import github
from cicd_artifacts import retry as module
from cicd_artifacts.retry import ATTEMPTS, decide

RUN = {"run_attempt": 1, "head_sha": "a"}


def job(name, conclusion, steps=1):
    return {"name": name, "conclusion": conclusion, "steps": [{}] * steps, "runner_name": "r" if steps else ""}


PASSED, DROPPED = job("linux", "success"), job("macos", "cancelled", steps=0)


class Retry(unittest.TestCase):
    def test_only_jobs_that_never_started(self):
        self.assertEqual(decide(RUN, "a", [PASSED, DROPPED, job("after", "skipped", 0)]), (True, "never started: macos"))

    def test_what_ran_and_did_not_pass_is_never_run_again(self):
        for conclusion in ("failure", "timed_out", "cancelled", "startup_failure", None):
            with self.subTest(conclusion=conclusion):
                again, why = decide(RUN, "a", [DROPPED, job("linux", conclusion)])
                self.assertFalse(again)
                self.assertIn("linux", why)

    def test_bounded_and_only_for_the_newest_push(self):
        self.assertFalse(decide({**RUN, "run_attempt": ATTEMPTS}, "a", [DROPPED])[0])
        self.assertFalse(decide(RUN, "b", [DROPPED])[0])
        self.assertFalse(decide(RUN, "a", [PASSED])[0])

    def run_main(self, jobs):
        event = {"workflow_run": {**RUN, "id": 7, "workflow_id": 3, "head_branch": "a/b&c"}}
        asked = []

        def get(path, env):
            asked.append(path)
            return {"workflow_runs": [{"head_sha": "a"}], "jobs": jobs, "total_count": len(jobs)}

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "event.json")
            with open(path, "w", encoding="utf-8") as file:
                json.dump(event, file)
            with mock.patch.object(github, "get", get), mock.patch.object(module.time, "sleep") as sleep:
                with mock.patch.object(github, "rerun_failed") as rerun:
                    module.retry({"GITHUB_EVENT_PATH": path})
        self.assertIn("branch=a%2Fb%26c&", asked[0])
        return rerun.call_args, sleep.call_count

    def test_only_a_dropped_job_is_asked_for_again(self):
        call, pauses = self.run_main([DROPPED])
        self.assertEqual((call.args[0], pauses), (7, 1))
        self.assertEqual(self.run_main([DROPPED, job("linux", "failure")]), (None, 0))


if __name__ == "__main__":
    unittest.main()
