import os
from pathlib import Path
import tempfile
import unittest

from package import digest, pack


class PackageTests(unittest.TestCase):
    def test_archive_identity_does_not_depend_on_source_file_metadata(self):
        for windows in [False, True]:
            with self.subTest(windows=windows), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                stage = root / "stage"
                stage.mkdir()
                source = stage / "library.a"
                source.write_bytes(b"native archive fixture")
                first = root / "first.archive"
                second = root / "second.archive"

                pack(stage, first, windows)
                os.utime(source, (1000, 1000))
                source.chmod(0o600)
                pack(stage, second, windows)

                self.assertEqual(digest(first), digest(second))
