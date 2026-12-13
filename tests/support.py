import atexit
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from cicd_artifacts import NotFound, oidc  # noqa: E402
from cicd_artifacts.s3 import AlreadyExists  # noqa: E402

WORKFLOW = ".github/workflows/ci.yml"
SHA = "a" * 40


def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Issuer:
    """Signs like GitHub, with OpenSSL: an implementation independent from the verifier under test."""

    def __init__(self, kid="test"):
        folder = tempfile.mkdtemp()
        atexit.register(shutil.rmtree, folder, True)
        self._key = os.path.join(folder, "key.pem")
        subprocess.run(["openssl", "genrsa", "-out", self._key, "2048"], check=True, capture_output=True)
        modulus = subprocess.run(
            ["openssl", "rsa", "-in", self._key, "-noout", "-modulus"], check=True, capture_output=True, text=True
        )
        number = bytes.fromhex(modulus.stdout.strip().split("=")[1])
        self.kid = kid
        self.keys = [{"kid": kid, "kty": "RSA", "alg": "RS256", "n": encode(number), "e": "AQAB"}]

    def token(self, claims, algorithm="RS256"):
        header = encode(json.dumps({"alg": algorithm, "kid": self.kid}).encode())
        signed = f"{header}.{encode(json.dumps(claims).encode())}"
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", self._key], input=signed.encode(), check=True, capture_output=True
        )
        return f"{signed}.{encode(signature.stdout)}"

    def sign(self, manifest_sha, env, **changes):
        claims = {
            "iss": oidc.ISSUER,
            "aud": oidc.audience(manifest_sha),
            "exp": 1,
            "repository": env["GITHUB_REPOSITORY"],
            "repository_id": env["GITHUB_REPOSITORY_ID"],
            "sha": env["GITHUB_SHA"],
            "ref": env["GITHUB_REF"],
            "event_name": env["GITHUB_EVENT_NAME"],
            "workflow_ref": env["GITHUB_WORKFLOW_REF"],
            "workflow_sha": env["GITHUB_WORKFLOW_SHA"],
            "run_id": env["GITHUB_RUN_ID"],
            "run_attempt": env["GITHUB_RUN_ATTEMPT"],
            "check_run_id": env["CICD_CHECK_RUN_ID"],
            "runner_environment": env["RUNNER_ENVIRONMENT"],
        }
        return self.token({**claims, **changes})


def environment(**changes):
    env = {
        "GITHUB_REPOSITORY": "owner/product",
        "GITHUB_REPOSITORY_ID": "7",
        "GITHUB_SHA": SHA,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_WORKFLOW_REF": f"owner/product/{WORKFLOW}@refs/heads/main",
        "GITHUB_WORKFLOW_SHA": SHA,
        "GITHUB_RUN_ID": "100",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_JOB": "build",
        "CICD_CHECK_RUN_ID": "555",
        "RUNNER_ENVIRONMENT": "github-hosted",
        "RUNNER_OS": "Linux",
        "RUNNER_ARCH": "X64",
    }
    return {**env, **changes}


class Memory:
    """The three operations of Bucket over a dict."""

    def __init__(self):
        self.objects = {}

    def create(self, key, path, digest):
        with open(path, "rb") as body:
            content = body.read()
        assert hashlib.sha256(content).hexdigest() == digest
        if key in self.objects:
            raise AlreadyExists(key)
        self.objects[key] = content

    def size(self, key):
        if key not in self.objects:
            raise NotFound(key)
        return len(self.objects[key])

    def download(self, key, sink):
        self.size(key)
        sink.write(self.objects[key])


class GitHub:
    """What the API answers about one run and its jobs."""

    def __init__(self, attempts=1, **run):
        self.run = {
            "status": "completed",
            "conclusion": "success",
            "path": WORKFLOW,
            "head_sha": SHA,
            "event": "push",
            "run_attempt": attempts,
            "repository": {"id": 7},
            "head_repository": {"id": 7},
            **run,
        }
        self.job = {"name": "build", "run_id": 100, "run_attempt": 1, "status": "completed", "conclusion": "success"}

    def __call__(self, path):
        return self.job if "/jobs/" in path else self.run


def tree(root, files):
    for name, content in files.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as out:
            out.write(content)
    return root


def content(path):
    with open(path, "rb") as source:
        return source.read()


def read(root):
    return {
        os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/"): content(os.path.join(folder, name))
        for folder, _, names in os.walk(root)
        for name in names
    }
