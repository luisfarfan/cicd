"""Provenance: a GitHub OIDC token whose audience is the digest of the manifest.

Storage credentials prove which repository wrote an object, not which run. GitHub signs the token, so its
claims (repository, run, attempt, job, commit, workflow, runner) cannot be forged by another run, and the
audience ties them to these exact bytes. It grants nothing: no cloud role trusts that audience.

The token's expiry is not enforced: it is a signed statement about the past, not a login. When GitHub
retires the signing key the statement can no longer be checked and the artifact is refused.
"""

import base64
import hashlib
import hmac
import json
import os
import urllib.parse
import urllib.request

from . import ConfigError, Rejected, StorageError

ISSUER = "https://token.actions.githubusercontent.com"
# DigestInfo prefix of SHA-256 (RFC 8017, section 9.2).
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def audience(manifest_sha):
    return f"cicd-artifact:v1:sha256:{manifest_sha}"


def _json(request):
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (OSError, ValueError) as error:
        raise StorageError(f"cannot reach GitHub's token service: {error}") from error


def request_token(manifest_sha, env=os.environ):
    url, bearer = env.get("ACTIONS_ID_TOKEN_REQUEST_URL"), env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not url or not bearer:
        raise ConfigError("the job needs 'permissions: id-token: write' to state the artifact's provenance")
    url += "&audience=" + urllib.parse.quote(audience(manifest_sha), safe="")
    return _json(urllib.request.Request(url, headers={"Authorization": f"Bearer {bearer}"}))["value"]


def published_keys():
    return _json(f"{ISSUER}/.well-known/jwks")["keys"]


def _decode(part):
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _signature_holds(signed, signature, key):
    """RSASSA-PKCS1-v1_5 with SHA-256: rebuild the only valid encoding and compare all of it."""
    modulus = int.from_bytes(_decode(key["n"]), "big")
    exponent = int.from_bytes(_decode(key["e"]), "big")
    length = (modulus.bit_length() + 7) // 8
    if length < 256 or len(signature) != length:
        return False
    tail = SHA256_PREFIX + hashlib.sha256(signed).digest()
    expected = b"\x00\x01" + b"\xff" * (length - len(tail) - 3) + b"\x00" + tail
    actual = pow(int.from_bytes(signature, "big"), exponent, modulus).to_bytes(length, "big")
    return hmac.compare_digest(actual, expected)


def verify(token, manifest_sha, keys):
    """Return the claims GitHub signed for this manifest, or raise Rejected."""
    try:
        head, body, signature = token.split(".")
        header, claims, raw = json.loads(_decode(head)), json.loads(_decode(body)), _decode(signature)
    except (ValueError, AttributeError) as error:
        raise Rejected("the provenance is not a token") from error
    key = next((k for k in keys if k.get("kid") == header.get("kid") and k.get("kty") == "RSA"), None)
    if header.get("alg") != "RS256" or key is None:
        raise Rejected("the provenance is not signed with a key GitHub publishes today")
    if not _signature_holds(f"{head}.{body}".encode(), raw, key):
        raise Rejected("the signature of the provenance does not hold")
    if claims.get("iss") != ISSUER or claims.get("aud") != audience(manifest_sha):
        raise Rejected("the provenance was issued for another manifest")
    return claims
