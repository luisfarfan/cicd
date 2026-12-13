"""Contract v1: what is stored, under which key, and what must hold before anyone uses it."""

import datetime
import hashlib
import io
import json
import os
import re
import tempfile

from . import ConfigError, NotFound, Rejected, archive, github, oidc
from .s3 import AlreadyExists

CONTRACT = "cicd-artifact/v1"
# Days each type is kept. The type is the first segment of the key, so the bucket's lifecycle and lock rules
# (engineering-infra) follow the same table: tests/test_contract.py pins it.
RETENTION = {
    "transfer": 7,
    "diagnostic": 14,
    "report": 30,
    "sourcemap": 90,
    "evidence": 90,
    "release-candidate": 90,
    "coverage": 365,
}
NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
REF = re.compile(r"([a-z-]+)/([0-9]+)/([0-9]+)/([a-z0-9][a-z0-9._-]{0,99})@sha256:([0-9a-f]{64})")
# Facts of the manifest that GitHub signs: claim name -> manifest name.
SIGNED = {
    "repository": "repository",
    "repository_id": "repository_id",
    "sha": "sha",
    "ref": "ref",
    "event_name": "event",
    "workflow_ref": "workflow_ref",
    "workflow_sha": "workflow_sha",
    "run_id": "run_id",
    "run_attempt": "run_attempt",
    "check_run_id": "check_run_id",
    "runner_environment": "runner_environment",
}
MANIFEST_LIMIT = 256 * 1024


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _prefix(kind, run_id, attempt, name):
    if kind not in RETENTION:
        raise ConfigError(f"unknown type {kind!r}; one of {', '.join(RETENTION)}")
    if not NAME.fullmatch(name):
        raise ConfigError(f"invalid artifact name {name!r}: lowercase letters, digits, dot, dash and underscore")
    return f"{kind}/{int(run_id)}/{int(attempt)}/{name}"


def _create(bucket, key, path, digest):
    try:
        bucket.create(key, path, digest)
        return True
    except AlreadyExists:
        return False


def put(bucket, root, name, kind, details, env=os.environ, sign=oidc.request_token):
    """Pack, transfer, and only then publish the manifest. Return the reference a consumer needs."""
    prefix = _prefix(kind, env["GITHUB_RUN_ID"], env["GITHUB_RUN_ATTEMPT"], name)
    with tempfile.TemporaryDirectory(dir=env.get("RUNNER_TEMP")) as work:
        payload = os.path.join(work, "payload.tar.gz")
        files, unpacked = archive.pack(root, payload)
        digest, size = _sha256(payload), os.path.getsize(payload)
        key = f"{prefix}/{digest}.tar.gz"
        # The key holds the digest: an object already there is this same payload, sent by an answer we lost.
        _create(bucket, key, payload, digest)
        if bucket.size(key) != size:
            raise Rejected(f"storage holds {key} with another size than the one sent")
        now = _now()
        manifest = {
            "contract": CONTRACT,
            "name": name,
            "type": kind,
            "repository": env["GITHUB_REPOSITORY"],
            "repository_id": env["GITHUB_REPOSITORY_ID"],
            "sha": env["GITHUB_SHA"],
            "ref": env["GITHUB_REF"],
            "event": env["GITHUB_EVENT_NAME"],
            "workflow_ref": env["GITHUB_WORKFLOW_REF"],
            "workflow_sha": env["GITHUB_WORKFLOW_SHA"],
            "run_id": env["GITHUB_RUN_ID"],
            "run_attempt": env["GITHUB_RUN_ATTEMPT"],
            "job": env["GITHUB_JOB"],
            "check_run_id": env["CICD_CHECK_RUN_ID"],
            "runner_environment": env["RUNNER_ENVIRONMENT"],
            "platform": f"{env['RUNNER_OS']}-{env['RUNNER_ARCH']}",
            **details,
            "payload": {"key": key, "sha256": digest, "size": size, "files": files, "unpacked_size": unpacked},
            "created_at": _stamp(now),
            "expires_at": _stamp(now + datetime.timedelta(days=RETENTION[kind])),
        }
        text = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
        manifest_sha = hashlib.sha256(text.encode()).hexdigest()
        envelope = os.path.join(work, "manifest.json")
        with open(envelope, "w", encoding="utf-8", newline="") as out:
            json.dump({"manifest": text, "provenance": sign(manifest_sha, env)}, out)
        if not _create(bucket, f"{prefix}/manifest.json", envelope, _sha256(envelope)):
            with open(envelope, "rb") as sent:
                if _read(bucket, f"{prefix}/manifest.json") != sent.read():
                    raise Rejected(f"another producer already published {prefix}: names are unique per attempt")
    return f"{prefix}@sha256:{manifest_sha}", manifest


def _read(bucket, key):
    if bucket.size(key) > MANIFEST_LIMIT:
        raise Rejected(f"{key} is too large to be a manifest")
    sink = io.BytesIO()
    bucket.download(key, sink)
    return sink.getvalue()


def open_manifest(raw, prefix, repository_id, keys):
    """Check an envelope against the key it was read from and against what GitHub signed."""
    try:
        envelope = json.loads(raw)
        text, token = envelope["manifest"], envelope["provenance"]
        manifest = json.loads(text)
        kind, run_id, attempt, name = prefix.split("/")
        payload = manifest["payload"]
        identity = (manifest["contract"], manifest["type"], manifest["run_id"], manifest["run_attempt"], manifest["name"])
        key_holds = payload["key"] == f"{prefix}/{payload['sha256']}.tar.gz"
        expired = _stamp(_now()) >= manifest["expires_at"]
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Rejected(f"{prefix} has a malformed manifest") from error
    manifest_sha = hashlib.sha256(text.encode()).hexdigest()
    claims = oidc.verify(token, manifest_sha, keys)
    if identity != (CONTRACT, kind, run_id, attempt, name) or not key_holds:
        raise Rejected(f"{prefix} holds the manifest of another artifact")
    wrong = [fact for claim, fact in SIGNED.items() if str(claims.get(claim)) != manifest.get(fact)]
    if wrong:
        raise Rejected(f"{prefix}: the manifest contradicts what GitHub signed ({', '.join(wrong)})")
    if claims["repository_id"] != str(repository_id):
        raise Rejected(f"{prefix} belongs to another repository")
    if expired:
        raise NotFound(f"{prefix} expired on {manifest['expires_at']}")
    return manifest, manifest_sha, claims


def get_reference(bucket, reference, env=os.environ, keys=oidc.published_keys):
    """A transfer inside one run: the producer job handed the reference over as a job output."""
    match = REF.fullmatch(reference)
    if not match:
        raise ConfigError("the producer handed over no valid reference: did its job run, and export the output?")
    kind, run_id, attempt, name, digest = match.groups()
    if run_id != env["GITHUB_RUN_ID"] or int(attempt) > int(env["GITHUB_RUN_ATTEMPT"]):
        raise Rejected("a reference is only valid inside the run that produced it")
    prefix = _prefix(kind, run_id, attempt, name)
    manifest, actual, _ = open_manifest(_read(bucket, f"{prefix}/manifest.json"), prefix, env["GITHUB_REPOSITORY_ID"], keys())
    if actual != digest or manifest["sha"] != env["GITHUB_SHA"]:
        raise Rejected(f"{prefix} is not the artifact its producer announced")
    return manifest


def get_certified(bucket, artifact, source, env=os.environ, keys=oidc.published_keys, ask=github.get):
    """Evidence of another run. GitHub decides whether that run and that job stand; storage only holds bytes.

    `artifact` is (type, name); `source`, the github.Source it must come from.
    """
    kind, name = artifact
    run = github.certified_run(source, ask)
    for attempt in range(run["run_attempt"], 0, -1):
        prefix = _prefix(kind, source.run_id, attempt, name)
        try:
            raw = _read(bucket, f"{prefix}/manifest.json")
        except NotFound:
            continue
        manifest, _, claims = open_manifest(raw, prefix, env["GITHUB_REPOSITORY_ID"], keys())
        if manifest["workflow_ref"].split("@")[0] != f"{env['GITHUB_REPOSITORY']}/{source.workflow}":
            raise Rejected(f"{prefix} was produced by another workflow")
        github.successful_job(claims, ask)
        return manifest
    raise NotFound(f"run {source.run_id} keeps no {kind}/{name}")


def fetch(bucket, manifest, target, env=os.environ):
    """Download the payload of a verified manifest, check it, and only then extract it."""
    payload = manifest["payload"]
    with tempfile.TemporaryDirectory(dir=env.get("RUNNER_TEMP")) as work:
        path = os.path.join(work, "payload.tar.gz")
        if bucket.size(payload["key"]) != payload["size"]:
            raise Rejected("the stored payload has another size than its manifest declares")
        with open(path, "wb") as sink:
            bucket.download(payload["key"], sink)
        if _sha256(path) != payload["sha256"]:
            raise Rejected("the stored payload is not the one its manifest declares")
        archive.extract(path, target, payload["files"], payload["unpacked_size"])
