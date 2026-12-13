import io
import os
import tarfile
import tempfile
import time
import unittest

from support import content, read, tree

from cicd_artifacts import ConfigError, Rejected, archive


class Archive(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.out = folder.name, os.path.join(folder.name, "out")
        self.file = os.path.join(folder.name, "a.tar.gz")

    def source(self, files):
        return tree(os.path.join(self.root, "src"), files)

    def forge(self, *members):
        with tarfile.open(self.file, "w:gz") as tar:
            for info, body in members:
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))

    def test_round_trip_is_deterministic_and_fresh(self):
        source = self.source({"b/ñ.txt": b"1", "a": b"22"})
        os.utime(os.path.join(source, "a"), (1, 1))
        counts = archive.pack(source, self.file)
        first = content(self.file)
        os.utime(os.path.join(source, "a"), (9, 9))
        archive.pack(source, self.file)
        self.assertEqual(first, content(self.file))
        archive.extract(self.file, self.out, *counts)
        self.assertEqual(read(self.out), {"b/ñ.txt": b"1", "a": b"22"})
        self.assertLess(time.time() - os.path.getmtime(os.path.join(self.out, "a")), 60)

    def test_hostile_names(self):
        for name in ("../x", "/etc/x", "a/../../x", "a\\..\\x", "C:/x", "a//b", "./a", "con.txt", "a/NUL", "a. ", "x\ny", ""):
            with self.subTest(name), self.assertRaises(Rejected):
                archive.check_name(name)
        self.forge((tarfile.TarInfo("../escaped"), b"x"))
        with self.assertRaises(Rejected):
            archive.extract(self.file, self.out, 1, 1)
        self.assertEqual(os.listdir(self.root), ["a.tar.gz"])

    def test_links_and_devices(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.FIFOTYPE, tarfile.DIRTYPE):
            info = tarfile.TarInfo("link")
            info.type, info.linkname = kind, "/etc/passwd"
            self.forge((info, b""))
            with self.subTest(kind), self.assertRaises(Rejected):
                archive.extract(self.file, self.out, 1, 0)

    def test_more_less_or_repeated_files(self):
        one, same, other = ((tarfile.TarInfo(name), b"1") for name in ("a", "A", "b"))
        for members, files, size in (
            ((one, same), 2, 2),
            ((one,), 2, 1),
            ((one,), 1, 2),
            ((one, other), 1, 2),
            ((one, other), 2, 1),
        ):
            self.forge(*members)
            with self.subTest(files=files, size=size), self.assertRaises(Rejected):
                archive.extract(self.file, self.out, files, size)
            self.assertFalse(os.path.exists(self.out))

    def test_malformed(self):
        counts = archive.pack(self.source({"a": os.urandom(50_000)}), self.file)
        good = content(self.file)
        for bad in (b"", b"not gzip", good[: len(good) // 2], good[:1000] + b"\0" * 50 + good[1050:]):
            with open(self.file, "wb") as out:
                out.write(bad)
            with self.assertRaises(Rejected):
                archive.extract(self.file, self.out, *counts)
            self.assertFalse(os.path.exists(self.out))

    def test_destination_is_never_mixed(self):
        counts = archive.pack(self.source({"a": b"1"}), self.file)
        tree(self.out, {"stale": b""})
        with self.assertRaises(ConfigError):
            archive.extract(self.file, self.out, *counts)

    def test_pack_refuses_empty_trees_and_links(self):
        source = os.path.join(self.root, "src")
        os.makedirs(source)
        with self.assertRaises(ConfigError):
            archive.pack(source, self.file)
        if os.name == "posix":
            os.symlink("/etc/passwd", os.path.join(source, "link"))
            with self.assertRaises(ConfigError):
                archive.pack(source, self.file)


if __name__ == "__main__":
    unittest.main()
