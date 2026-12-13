import functools
import json
import os
import tempfile
import unittest
from unittest import mock

from support import SHA, WORKFLOW, GitHub, Issuer, Memory, environment, read, tree

from cicd_artifacts import ConfigError, NotFound, Rejected, StorageError, contract
from cicd_artifacts.github import Source

FILES = {"index.html": b"<html>", "assets/app.js": b"x" * 5000}


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.issuer = Issuer()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.source = tree(os.path.join(self.root, "source"), FILES)
        self.bucket = Memory()

    def put(self, env=None, kind="transfer", name="web-dist", sign=None):
        details = {"matrix": {}, "target": "", "certification": {}}
        return contract.put(self.bucket, self.source, name, kind, details, env or environment(), sign or self.issuer.sign)[0]

    def reference(self, ref, env=None):
        return contract.get_reference(self.bucket, ref, env or environment(), lambda: self.issuer.keys)

    def certified(self, github=None, env=None, name="unit"):
        env = env or environment(GITHUB_RUN_ID="900")
        source = Source("100", WORKFLOW, SHA)
        return contract.get_certified(self.bucket, ("evidence", name), source, env, lambda: self.issuer.keys, github or GitHub())

    def manifest_key(self):
        return next(key for key in self.bucket.objects if key.endswith("manifest.json"))


class InsideOneRun(Case):
    def test_round_trip(self):
        target = os.path.join(self.root, "out")
        contract.fetch(self.bucket, self.reference(self.put()), target)
        self.assertEqual(read(target), FILES)

    def test_rerun_of_another_job_keeps_the_first_attempt(self):
        ref = self.put()
        self.assertEqual(self.reference(ref, environment(GITHUB_RUN_ATTEMPT="3"))["run_attempt"], "1")

    def test_reference_of_another_run_is_rejected(self):
        ref = self.put()
        with self.assertRaises(Rejected):
            self.reference(ref, environment(GITHUB_RUN_ID="101"))

    def test_reference_from_a_later_attempt_is_rejected(self):
        ref = self.put(environment(GITHUB_RUN_ATTEMPT="2"))
        with self.assertRaises(Rejected):
            self.reference(ref)

    def test_absent_output_is_a_configuration_failure(self):
        for ref in ("", "transfer/100/1/web-dist", "transfer/100/1/../x@sha256:" + "0" * 64):
            with self.subTest(ref), self.assertRaises(ConfigError):
                self.reference(ref)

    def test_second_producer_of_a_name_is_rejected(self):
        self.put()
        tree(self.source, {"index.html": b"other"})
        with self.assertRaises(Rejected):
            self.put()


class Transfer(Case):
    def test_nothing_is_published_when_the_payload_does_not_arrive(self):
        with mock.patch.object(self.bucket, "create", side_effect=StorageError("down")), self.assertRaises(StorageError):
            self.put()
        self.assertEqual(self.bucket.objects, {})

    def test_a_short_payload_publishes_no_manifest(self):
        with mock.patch.object(self.bucket, "size", return_value=1), self.assertRaises(Rejected):
            self.put()
        self.assertEqual([key for key in self.bucket.objects if key.endswith("manifest.json")], [])

    def test_payload_without_manifest_is_no_evidence(self):
        self.put(kind="evidence", name="unit")
        del self.bucket.objects[self.manifest_key()]
        with self.assertRaises(NotFound):
            self.certified()

    def test_altered_or_cut_payload_is_rejected(self):
        manifest = self.reference(self.put())
        key, target = manifest["payload"]["key"], os.path.join(self.root, "out")
        good = self.bucket.objects[key]
        for bad in (good[:-1], good[:-1] + bytes([good[-1] ^ 1])):
            self.bucket.objects[key] = bad
            with self.assertRaises(Rejected):
                contract.fetch(self.bucket, manifest, target)
            self.assertFalse(os.path.exists(target))


class Provenance(Case):
    def test_altered_manifest_is_rejected(self):
        """What someone who only holds the storage key could do."""
        self.put(kind="evidence", name="unit")
        envelope = json.loads(self.bucket.objects[self.manifest_key()])
        envelope["manifest"] = envelope["manifest"].replace('"certification":{}', '"certification":{"suite":"full"}')
        self.bucket.objects[self.manifest_key()] = json.dumps(envelope).encode()
        with self.assertRaisesRegex(Rejected, "another manifest"):
            self.certified()

    def test_manifest_that_contradicts_the_signature_is_rejected(self):
        for claim, value in {
            "run_id": "99",
            "run_attempt": "2",
            "sha": "b" * 40,
            "check_run_id": "1",
            "repository_id": "8",
        }.items():
            with self.subTest(claim):
                self.bucket = Memory()
                self.put(kind="evidence", name="unit", sign=functools.partial(self.issuer.sign, **{claim: value}))
                with self.assertRaisesRegex(Rejected, "contradicts"):
                    self.certified()

    def test_signature_of_someone_else_is_rejected(self):
        self.put(kind="evidence", name="unit", sign=Issuer().sign)
        with self.assertRaisesRegex(Rejected, "signature"):
            self.certified()

    def test_other_algorithms_are_rejected(self):
        self.put(kind="evidence", name="unit", sign=lambda sha, env: self.issuer.token({}, algorithm="none"))
        with self.assertRaises(Rejected):
            self.certified()

    def test_retired_signing_key_is_rejected(self):
        ref = self.put()
        with self.assertRaises(Rejected):
            contract.get_reference(self.bucket, ref, environment(), lambda: [])

    def test_artifact_of_another_repository_is_rejected(self):
        self.put(kind="evidence", name="unit")
        with self.assertRaisesRegex(Rejected, "another repository"):
            self.certified(env=environment(GITHUB_RUN_ID="900", GITHUB_REPOSITORY_ID="8"))

    def test_manifest_moved_to_another_key_is_rejected(self):
        self.put(kind="evidence", name="lint")
        for key in list(self.bucket.objects):
            self.bucket.objects[key.replace("/lint/", "/unit/")] = self.bucket.objects[key]
        with self.assertRaisesRegex(Rejected, "another artifact"):
            self.certified()


class AcrossRuns(Case):
    def setUp(self):
        super().setUp()
        self.put(kind="evidence", name="unit")

    def test_a_standing_run_is_accredited(self):
        self.assertEqual(self.certified()["run_id"], "100")

    def test_what_github_no_longer_certifies_is_rejected(self):
        cases = {
            "failed later": {"conclusion": "failure"},
            "cancelled later": {"conclusion": "cancelled"},
            "running again": {"status": "in_progress", "conclusion": None},
            "other workflow": {"path": ".github/workflows/x.yml"},
            "other commit": {"head_sha": "b" * 40},
            "other event": {"event": "pull_request"},
            "a fork": {"head_repository": {"id": 8}},
        }
        for name, run in cases.items():
            with self.subTest(name), self.assertRaisesRegex(Rejected, "does not certify"):
                self.certified(GitHub(attempts=2, **run))

    def test_a_job_that_did_not_finish_well_is_rejected(self):
        for change in ({"conclusion": "failure"}, {"conclusion": "cancelled"}, {"run_attempt": 2}, {"run_id": 1}):
            github = GitHub()
            github.job.update(change)
            with self.subTest(change), self.assertRaises(Rejected):
                self.certified(github)

    def test_rerun_of_another_job_keeps_the_evidence(self):
        self.assertEqual(self.certified(GitHub(attempts=3))["run_attempt"], "1")

    def test_the_newest_producer_wins(self):
        self.put(environment(GITHUB_RUN_ATTEMPT="2", CICD_CHECK_RUN_ID="556"), kind="evidence", name="unit")
        github = GitHub(attempts=2)
        github.job["run_attempt"] = 2
        self.assertEqual(self.certified(github)["run_attempt"], "2")

    def test_absent_evidence_is_not_a_pass(self):
        with self.assertRaises(NotFound):
            self.certified(name="never-produced")

    def test_expired_evidence_is_refused(self):
        self.bucket = Memory()
        with mock.patch.dict(contract.RETENTION, evidence=0):
            self.put(kind="evidence", name="unit")
        with self.assertRaisesRegex(NotFound, "expired"):
            self.certified()


class Table(unittest.TestCase):
    def test_retention(self):
        """The bucket rules in engineering-infra copy this table: change both."""
        expected = {
            "transfer": 7,
            "diagnostic": 14,
            "report": 30,
            "sourcemap": 90,
            "evidence": 90,
            "release-candidate": 90,
            "coverage": 365,
        }
        self.assertEqual(contract.RETENTION, expected)


if __name__ == "__main__":
    unittest.main()
