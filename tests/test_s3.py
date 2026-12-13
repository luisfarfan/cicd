"""The storage client, against a server that fails on purpose and against a real provider when one is configured."""

import hashlib
import http.server
import io
import os
import tempfile
import threading
import unittest
import uuid

import support  # noqa: F401  (puts lib/ on the path)

from cicd_artifacts import ConfigError, NotFound, StorageError
from cicd_artifacts.s3 import ATTEMPTS, AlreadyExists, Bucket, Key

KEY = Key("k", "s", "auto")


class Flaky(unittest.TestCase):
    """Answers the statuses of `script` in order, then 200 with b"payload"; "cut" breaks the body."""

    def setUp(self):
        case = self
        self.script, self.calls = [], 0

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                case.calls += 1
                step = case.script.pop(0) if case.script else 200
                body = b"payload" if step in (200, "cut") else b"<Code>X</Code>"
                self.send_response(200 if step == "cut" else step)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:3] if step == "cut" else body)

            def log_message(self, *_):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.bucket = Bucket(f"http://127.0.0.1:{server.server_port}", "b", KEY, sleep=lambda _: None)

    def test_transient_failures_are_retried_and_a_cut_body_is_not_kept(self):
        self.script = [503, "cut", 429]
        sink = io.BytesIO()
        self.bucket.download("x", sink)
        self.assertEqual((sink.getvalue(), self.calls), (b"payload", 4))

    def test_retries_are_bounded(self):
        self.script = [500] * 50
        with self.assertRaises(StorageError):
            self.bucket.download("x", io.BytesIO())
        self.assertEqual(self.calls, ATTEMPTS)

    def test_deterministic_answers_are_not_retried(self):
        for status, error in ((403, StorageError), (404, NotFound), (412, AlreadyExists)):
            self.calls, self.script = 0, [status]
            with self.subTest(status), self.assertRaises(error):
                self.bucket.download("x", io.BytesIO())
            self.assertEqual(self.calls, 1)


class Configuration(unittest.TestCase):
    def test_plain_http_and_missing_values_are_refused(self):
        for endpoint in ("http://storage.example.com", "https://h/path", "ftp://h", ""):
            with self.subTest(endpoint), self.assertRaises(ConfigError):
                Bucket(endpoint, "b", KEY)
        with self.assertRaisesRegex(ConfigError, "CICD_S3_BUCKET"):
            Bucket.from_env({"CICD_S3_ENDPOINT": "https://h"})


@unittest.skipUnless(os.environ.get("CICD_S3_ENDPOINT"), "no real provider configured (CICD_S3_*)")
class Provider(unittest.TestCase):
    """The only operations the contract relies on. Run it against every provider the documentation names."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "body")
        self.bucket = Bucket.from_env()
        self.key = f"transfer/0/1/conformance/{uuid.uuid4()} +ñ.bin"

    def write(self, body):
        with open(self.path, "wb") as out:
            out.write(body)
        return hashlib.sha256(body).hexdigest()

    def test_write_once_read_back(self):
        body, sink = os.urandom(3_000_000), io.BytesIO()
        self.bucket.create(self.key, self.path, self.write(body))
        self.bucket.download(self.key, sink)
        self.assertEqual((sink.getvalue(), self.bucket.size(self.key)), (body, len(body)))
        with self.assertRaises(AlreadyExists):
            self.bucket.create(self.key, self.path, self.write(b"overwrite"))
        self.assertEqual(self.bucket.size(self.key), len(body))

    def test_body_that_does_not_match_its_digest_is_refused(self):
        self.write(b"altered in transit")
        with self.assertRaises(StorageError):
            self.bucket.create(self.key, self.path, hashlib.sha256(b"original").hexdigest())
        with self.assertRaises(NotFound):
            self.bucket.size(self.key)

    def test_wrong_secret_and_absent_bucket_are_failures(self):
        for change in ({"CICD_S3_SECRET_ACCESS_KEY": "wrong"}, {"CICD_S3_BUCKET": "absent-" + uuid.uuid4().hex}):
            with self.subTest(list(change)), self.assertRaises((StorageError, NotFound)):
                Bucket.from_env({**os.environ, **change}).create(self.key, self.path, self.write(b"x"))


if __name__ == "__main__":
    unittest.main()
