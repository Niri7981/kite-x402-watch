import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from examples.seller import handler


class BatchCheck(unittest.TestCase):
    def test_reports_all_results_and_the_highest_exit_code(self):
        root = Path(__file__).resolve().parents[1]
        seller_terms = root / "examples/terms.json"
        terms = json.loads(seller_terms.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            seller = ThreadingHTTPServer(("127.0.0.1", 0), handler(seller_terms))
            self.addCleanup(seller.server_close)
            thread = threading.Thread(target=seller.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(seller.shutdown)
            url = f"http://127.0.0.1:{seller.server_port}/quote"
            approved = Path(tmp) / "approved.json"
            stale = Path(tmp) / "stale.json"
            missing = Path(tmp) / "missing.json"
            for path, amount in ((approved, terms["amount"]), (stale, "5")):
                path.write_text(json.dumps({"version": 1, "url": url, "terms": {**terms, "amount": amount}}))

            def batch(*paths):
                result = subprocess.run([sys.executable, "-m", "kite_watch.cli", "check-many", "--json", *paths],
                                        capture_output=True, text=True, timeout=10, cwd=root)
                return result.returncode, json.loads(result.stdout)

            code, report = batch(approved)
            self.assertEqual((code, report["status"]), (0, "unchanged"))
            code, report = batch(approved, stale)
            self.assertEqual((code, report["status"]), (1, "changed"))
            code, report = batch(missing, stale, approved)
            self.assertEqual((code, report["status"]), (2, "error"))
            results = report["results"]
            self.assertEqual([row["baseline"] for row in results], list(map(str, [missing, stale, approved])))
            self.assertEqual([row["status"] for row in results], ["error", "changed", "unchanged"])
            self.assertEqual(results[1]["changes"], {"amount": {"before": "5", "after": terms["amount"]}})
            self.assertEqual(results[1]["price"], {"before": "0.000005 USDC.e", "after": "0.001 USDC.e"})
            self.assertNotIn("price", results[0])
            self.assertNotIn("price", results[2])
            self.assertEqual(batch("--jobs", "2", missing, stale, approved), (code, report))
            text = subprocess.run(
                [sys.executable, "-m", "kite_watch.cli", "check-many", missing, stale, approved],
                capture_output=True, text=True, timeout=10, cwd=root,
            )
            self.assertEqual(text.returncode, 2)
            self.assertEqual(text.stdout.splitlines()[-1], "Summary: 1 unchanged, 1 changed, 1 could not check")

    def test_parallel_checks_overlap_and_keep_input_order(self):
        root = Path(__file__).resolve().parents[1]
        seller_terms = root / "examples/terms.json"
        terms = json.loads(seller_terms.read_text())
        simultaneous = threading.Barrier(2, timeout=3)

        class ConcurrentSeller(handler(seller_terms)):
            def do_GET(self):
                try:
                    simultaneous.wait()
                except threading.BrokenBarrierError:
                    self.send_error(503)
                    return
                super().do_GET()

        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), ConcurrentSeller) as seller:
            thread = threading.Thread(target=seller.serve_forever, daemon=True)
            thread.start()
            try:
                baseline = {"version": 1, "url": f"http://127.0.0.1:{seller.server_port}/quote", "terms": terms}
                paths = [Path(tmp) / name for name in ("second.json", "first.json")]
                for path in paths:
                    path.write_text(json.dumps(baseline))
                result = subprocess.run(
                    [sys.executable, "-m", "kite_watch.cli", "check-many", "--jobs", "2", "--json", *paths],
                    capture_output=True, text=True, cwd=root, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                rows = json.loads(result.stdout)["results"]
                self.assertEqual([row["baseline"] for row in rows], list(map(str, paths)))
                self.assertEqual([row["status"] for row in rows], ["unchanged", "unchanged"])
            finally:
                seller.shutdown()
                thread.join()
