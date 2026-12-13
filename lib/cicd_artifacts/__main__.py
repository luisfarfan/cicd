"""Entry point of the actions: `python3 -m cicd_artifacts put|get|retry`. Inputs arrive as CICD_* variables."""

import json
import os
import sys

from . import ArtifactError, ConfigError, contract, github
from .retry import retry
from .s3 import Bucket


def _object(name, env):
    try:
        value = json.loads(env.get(name) or "{}")
    except ValueError as error:
        raise ConfigError(f"{name} is not JSON") from error
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a JSON object")
    return value


def _output(env, **values):
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in values.items():
            out.write(f"{key}={value}\n")


def put(env):
    details = {
        "matrix": _object("CICD_MATRIX", env),
        "target": env.get("CICD_TARGET") or "",
        "certification": _object("CICD_CERTIFICATION", env),
    }
    reference, manifest = contract.put(Bucket.from_env(env), env["CICD_PATH"], env["CICD_NAME"], env["CICD_TYPE"], details, env)
    _output(env, ref=reference)
    payload = manifest["payload"]
    print(f"published {reference} ({payload['files']} files, {payload['size']} bytes, until {manifest['expires_at']})")


def get(env):
    bucket = Bucket.from_env(env)
    if env.get("CICD_REF"):
        manifest = contract.get_reference(bucket, env["CICD_REF"], env)
    else:
        kind, name, run_id, workflow, sha = (env.get(f"CICD_{k}") for k in ("TYPE", "NAME", "RUN_ID", "WORKFLOW", "SHA"))
        if not (kind and name and run_id and workflow and sha):
            raise ConfigError("give 'ref', or all of: name, type, run-id, workflow, sha")
        source = github.Source(run_id, workflow, sha, tuple((env.get("CICD_EVENTS") or "push").split()))
        manifest = contract.get_certified(bucket, (kind, name), source, env)
    contract.fetch(bucket, manifest, env["CICD_PATH"], env)
    if env.get("CICD_MANIFEST"):
        with open(env["CICD_MANIFEST"], "w", encoding="utf-8") as out:
            json.dump(manifest, out, indent=2, sort_keys=True)
    print(f"verified {manifest['type']}/{manifest['name']} of run {manifest['run_id']} attempt {manifest['run_attempt']}")


def main(arguments, env=os.environ):
    command = {"put": put, "get": get, "retry": retry}.get(arguments[0] if len(arguments) == 1 else "")
    try:
        if command is None:
            raise ConfigError("usage: python3 -m cicd_artifacts put|get|retry")
        command(env)
        return 0
    except ArtifactError as error:
        message = str(error).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=cicd: {error.kind}::{message}", flush=True)
        return error.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
