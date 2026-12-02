import errno
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from kite_watch.cli import main
from kite_watch.terms import normalize


class SnapshotWrites(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "approved.json"
        self.url = "https://seller.invalid/quote"
        example = Path(__file__).resolve().parents[1] / "examples/terms.json"
        self.terms = normalize(json.loads(example.read_text()))

    def snapshot(self):
        return main(["snapshot", self.url, "--baseline", str(self.path)])

    def test_write_error_does_not_block_retry(self):
        def fail_write(data, stream, **kwargs):
            stream.write('{"version":')
            raise OSError("simulated write failure")

        with patch("kite_watch.cli.observe", return_value=self.terms):
            with patch("kite_watch.cli.json.dump", side_effect=fail_write):
                self.assertEqual(self.snapshot(), 2)
            self.assertEqual(list(self.path.parent.iterdir()), [])
            self.assertEqual(self.snapshot(), 0)
            self.assertEqual(json.loads(self.path.read_text())["terms"], self.terms)

    def test_two_writers_publish_one_complete_snapshot(self):
        both_ready = threading.Barrier(2, timeout=5)
        dump = json.dump

        def synchronize(data, stream, **kwargs):
            self.assertFalse(self.path.exists())
            both_ready.wait()
            dump(data, stream, **kwargs)

        with patch("kite_watch.cli.observe", return_value=self.terms), patch("kite_watch.cli.json.dump", synchronize):
            with ThreadPoolExecutor(max_workers=2) as pool:
                saves = [pool.submit(self.snapshot) for _ in range(2)]
                self.assertEqual(sorted(save.result(timeout=10) for save in saves), [0, 2])
        self.assertEqual(json.loads(self.path.read_text()), {"version": 1, "url": self.url, "terms": self.terms})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_filesystem_without_hard_links_keeps_exclusive_creation_and_retry(self):
        with patch("kite_watch.cli.observe", return_value=self.terms), patch(
            "kite_watch.cli.os.link", side_effect=OSError(errno.ENOTSUP, "hard links unavailable")
        ):
            with patch("kite_watch.cli.shutil.copyfileobj", side_effect=OSError("copy failed")):
                self.assertEqual(self.snapshot(), 2)
            self.assertFalse(self.path.exists())
            self.assertEqual(self.snapshot(), 0)
            self.path.write_text("preserve existing baseline")
            self.assertEqual(self.snapshot(), 2)
            self.assertEqual(self.path.read_text(), "preserve existing baseline")
