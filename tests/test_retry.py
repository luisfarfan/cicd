import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "actions", "retry-unstarted"))

from retry import ATTEMPTS, decide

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


if __name__ == "__main__":
    unittest.main()
