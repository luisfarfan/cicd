"""The four S3 operations the contract needs, signed with SigV4.

Only PUT (conditional), GET and HEAD on one object: the subset verified on R2 and MinIO. Standard library
on purpose: some runners have neither the AWS CLI nor Node, and nothing has to be downloaded to run this.
"""

import contextlib
import dataclasses
import datetime
import hashlib
import hmac
import http.client
import os
import shutil
import ssl
import time
import urllib.parse

from . import ConfigError, NotFound, StorageError

ATTEMPTS = 4
TIMEOUT = 60
EMPTY = hashlib.sha256(b"").hexdigest()
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class AlreadyExists(Exception):
    """The conditional write found an object under the key."""


def _hmac(key, text):
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


@dataclasses.dataclass(frozen=True)
class Key:
    identifier: str
    secret: str
    region: str


def sign(method, path, headers, key):
    """Return the Authorization header (AWS Signature Version 4, service s3, no query string)."""
    values = {name.lower(): str(value).strip() for name, value in headers.items()}
    now, signed = values["x-amz-date"], ";".join(sorted(values))
    lines = [f"{name}:{values[name]}" for name in sorted(values)]
    canonical = "\n".join([method, path, "", *lines, "", signed, values["x-amz-content-sha256"]])
    scope = f"{now[:8]}/{key.region}/s3/aws4_request"
    text = "\n".join(["AWS4-HMAC-SHA256", now, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    derived = f"AWS4{key.secret}".encode()
    for part in scope.split("/"):
        derived = _hmac(derived, part)
    signature = hmac.new(derived, text.encode(), hashlib.sha256).hexdigest()
    return f"AWS4-HMAC-SHA256 Credential={key.identifier}/{scope}, SignedHeaders={signed}, Signature={signature}"


def _receive(response, sink):
    """Copy the body into `sink`, from its start: an earlier attempt may have left part of one."""
    sink.seek(0)
    sink.truncate()
    shutil.copyfileobj(response, sink, 1 << 20)
    declared = response.getheader("Content-Length")
    if declared is not None and sink.tell() != int(declared):
        raise ConnectionError("the response body was cut short")


def _judge(status, text, what):
    """Raise what a final answer means; return only for a success."""
    if status in (200, 204):
        return
    if status == 404 and b"NoSuchBucket" not in text:
        raise NotFound(f"no object for {what}")
    if status == 412 or (status == 409 and b"ObjectLocked" in text):
        raise AlreadyExists(what)
    raise StorageError(f"{what}: HTTP {status} {text[:300].decode(errors='replace')}")


class Bucket:
    def __init__(self, endpoint, bucket, key, sleep=time.sleep):
        url = urllib.parse.urlsplit(endpoint)
        if url.scheme != "https" and not (url.scheme == "http" and url.hostname in LOOPBACK):
            raise ConfigError("the storage endpoint must be https (http is accepted only on loopback)")
        if url.path.strip("/") or url.query or not url.hostname:
            raise ConfigError("the storage endpoint must be an origin, without path or query")
        self._url, self._bucket, self._key, self._sleep = url, bucket, key, sleep

    @classmethod
    def from_env(cls, env=os.environ):
        names = ("CICD_S3_ENDPOINT", "CICD_S3_BUCKET", "CICD_S3_ACCESS_KEY_ID", "CICD_S3_SECRET_ACCESS_KEY")
        missing = [name for name in names if not env.get(name)]
        if missing:
            raise ConfigError(f"artifact storage is not configured: {', '.join(missing)} missing")
        endpoint, bucket, identifier, secret = (env[name] for name in names)
        return cls(endpoint, bucket, Key(identifier, secret, env.get("CICD_S3_REGION") or "auto"))

    def _connect(self):
        host, port = self._url.hostname, self._url.port
        if self._url.scheme == "http":
            return http.client.HTTPConnection(host, port, timeout=TIMEOUT)
        return http.client.HTTPSConnection(host, port, timeout=TIMEOUT, context=ssl.create_default_context())

    def _once(self, method, key, sent, sink):
        """One exchange. `sent` is None or (path of the body, its SHA-256): a body is only ever sent to create."""
        path = "/" + urllib.parse.quote(f"{self._bucket}/{key}", safe="/-_.~")
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        headers = {"Host": self._url.netloc, "x-amz-date": now, "x-amz-content-sha256": sent[1] if sent else EMPTY}
        if sent:
            headers["If-None-Match"] = "*"
        headers["Authorization"] = sign(method, path, headers, self._key)
        with contextlib.closing(self._connect()) as connection:
            with open(sent[0], "rb") if sent else contextlib.nullcontext() as body:
                if sent:
                    headers["Content-Length"] = str(os.path.getsize(sent[0]))
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                if response.status == 200 and sink is not None:
                    _receive(response, sink)
                    return response.status, response.headers, b""
                return response.status, response.headers, response.read(4096)

    def _request(self, method, key, sent=None, sink=None):
        """Bounded retries, only for what a retry can fix: the connection, throttling and 5xx."""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                status, headers, text = self._once(method, key, sent, sink)
                if status < 500 and status != 429:
                    _judge(status, text, f"{method} {key}")
                    return headers
                problem = f"HTTP {status} {text[:300].decode(errors='replace')}".strip()
            except (OSError, http.client.HTTPException) as error:
                problem = f"{type(error).__name__}: {error}"
            if attempt < ATTEMPTS:
                print(f"storage: {method} attempt {attempt} of {ATTEMPTS} failed ({problem}); retrying", flush=True)
                self._sleep(2**attempt)
        raise StorageError(f"{method} {key}: {ATTEMPTS} attempts failed, last: {problem}")

    def create(self, key, body_path, payload_sha):
        """Write once. The signed SHA-256 makes the provider refuse a body cut short or altered in transit."""
        self._request("PUT", key, sent=(body_path, payload_sha))

    def size(self, key):
        return int(self._request("HEAD", key)["Content-Length"])

    def download(self, key, sink):
        self._request("GET", key, sink=sink)
