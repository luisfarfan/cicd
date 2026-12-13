"""One directory as a deterministic .tar.gz, and its strict extraction: regular files and directories only."""

import gzip
import os
import shutil
import tarfile
import time
import unicodedata
import zlib

from . import ConfigError, Rejected, StorageError

MAX_FILES = 100_000
WINDOWS_DEVICES = {"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))}


def check_name(name):
    """A relative POSIX path that means the same file on Linux, macOS and Windows."""
    parts = name.split("/")
    bad = (
        not name
        or any(ord(c) < 32 or c in '\\:*?"<>|' for c in name)
        or any(p in ("", ".", "..") or p != p.rstrip(" .") for p in parts)
        or any(p.split(".")[0].lower() in WINDOWS_DEVICES for p in parts)
    )
    if bad:
        raise Rejected(f"unsafe or non-portable path in the artifact: {name!r}")
    return name


def _fold(name):
    return unicodedata.normalize("NFC", name).casefold()


def _files(root):
    found = []
    for folder, folders, names in os.walk(root, followlinks=False):
        for name in folders + names:
            path = os.path.join(folder, name)
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            if os.path.islink(path):
                raise ConfigError(f"links are not packed: {relative} (ship such a tree as one file, e.g. a .dmg)")
            if os.path.isfile(path):
                found.append((check_name(relative), path))
            elif name in names:
                raise ConfigError(f"not a regular file: {relative}")
    return sorted(found)


def pack(root, target):
    """Write `root` to `target`; return (files, bytes). The same content gives the same archive."""
    if not os.path.isdir(root) or os.path.islink(root):
        raise ConfigError(f"not a directory: {root}")
    files = _files(root)
    if not files:
        raise ConfigError(f"nothing to pack: {root} has no files")
    if len(files) > MAX_FILES or len({_fold(name) for name, _ in files}) != len(files):
        raise ConfigError("too many files, or two paths that differ only in case")
    total = 0
    with open(target, "wb") as raw, gzip.GzipFile("", "wb", 6, raw, mtime=0) as zipped:
        with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for name, path in files:
                with open(path, "rb") as source:
                    info = tarfile.TarInfo(name)
                    stat = os.fstat(source.fileno())
                    info.size, info.mode = stat.st_size, 0o755 if stat.st_mode & 0o100 else 0o644
                    tar.addfile(info, source)
                    total += info.size
    return len(files), total


class _Extraction:
    """What has been written so far, held to what the manifest declares."""

    def __init__(self, root, files, size):
        self._root, self._files, self._left, self._seen, self._now = root, files, size, set(), time.time()

    def write(self, tar, info):
        name = check_name(info.name)
        if not info.isreg() or info.issparse():
            raise Rejected(f"only regular files are extracted: {name!r}")
        self._left -= info.size
        if _fold(name) in self._seen or len(self._seen) >= self._files or self._left < 0:
            raise Rejected("the archive holds more than its manifest declares, or a path twice")
        self._seen.add(_fold(name))
        path = os.path.join(self._root, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with tar.extractfile(info) as source, open(path, "xb") as out:
            shutil.copyfileobj(source, out, 1 << 20)
        os.chmod(path, 0o755 if info.mode & 0o100 else 0o644)
        os.utime(path, (self._now, self._now))

    def finish(self):
        if len(self._seen) != self._files or self._left:
            raise Rejected("the archive holds less than its manifest declares")


def extract(archive, target, files, size):
    """Extract into `target`, which must be absent or empty. It appears only when everything held.

    Files get the time of extraction: `aws s3 sync` skips a changed file that looks older than the remote one.
    """
    if os.path.lexists(target) and (os.path.islink(target) or not os.path.isdir(target) or os.listdir(target)):
        raise ConfigError(f"the destination must be absent or an empty directory: {target}")
    staging = f"{os.path.abspath(target)}.partial-{os.getpid()}"
    try:
        os.makedirs(staging)
        extraction = _Extraction(staging, files, size)
        with tarfile.open(archive, "r:gz") as tar:
            for info in tar:
                extraction.write(tar, info)
            while tar.fileobj.read(1 << 20):  # tarfile stops before the gzip trailer: read on, so its CRC is checked
                pass
        extraction.finish()
        if os.path.isdir(target):
            os.rmdir(target)
        os.replace(staging, target)
    except (tarfile.TarError, EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise Rejected(f"the archive is malformed: {error}") from error
    except OSError as error:
        raise StorageError(f"cannot write the artifact to this disk: {error}") from error
    finally:
        shutil.rmtree(staging, ignore_errors=True)
