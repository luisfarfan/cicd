"""Artifact contract v1: pack, publish, resolve and verify CI artifacts on S3-compatible storage."""


class ArtifactError(Exception):
    """A failure with a class a person can act on. `code` is the process exit status."""

    kind = "unknown"
    code = 1


class ConfigError(ArtifactError):
    kind = "configuration"
    code = 2


class NotFound(ArtifactError):
    kind = "missing"
    code = 3


class Rejected(ArtifactError):
    """Integrity, identity or provenance did not hold. Never retried."""

    kind = "rejected"
    code = 4


class StorageError(ArtifactError):
    kind = "storage"
    code = 5
