import base64
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from examples.seller import handler
from kite_watch.terms import decode, price

ROOT = Path(__file__).resolve().parents[1]


class Watch(unittest.TestCase):
    def test_http_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            terms_file = Path(tmp) / "terms"
            baseline = Path(tmp) / "baseline"
            terms = json.loads((ROOT / "examples/terms.json").read_text())
            terms_file.write_text(json.dumps(terms))
            with ThreadingHTTPServer(("127.0.0.1", 0), handler(terms_file)) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                def cli(*args):
                    result = subprocess.run([sys.executable, "-m", "kite_watch.cli", *args,
                        "--baseline", str(baseline), "--json"], capture_output=True, text=True, cwd=ROOT)
                    return result.returncode, json.loads(result.stdout)
                try:
                    url = f"http://127.0.0.1:{server.server_port}/quote"
                    for network, expected_code in [("mainnet", 0), ("testnet", 2)]:
                        with self.subTest(quote_network=network):
                            result = subprocess.run(
                                [sys.executable, "-m", "kite_watch.cli", "quote", url,
                                 "--network", network, "--json"],
                                capture_output=True, text=True, cwd=ROOT, timeout=5,
                            )
                            self.assertEqual(result.returncode, expected_code)
                            report = json.loads(result.stdout)
                            if expected_code:
                                self.assertEqual(report, {
                                    "status": "error",
                                    "error": "expected Kite testnet (eip155:2368), got eip155:2366",
                                })
                            else:
                                self.assertEqual(report["status"], "quoted")
                                self.assertEqual(report["terms"]["network"], "eip155:2366")
                            self.assertFalse(baseline.exists())
                    code, report = cli("snapshot", url, "--network", "testnet")
                    self.assertEqual(code, 2)
                    self.assertEqual(report, {
                        "status": "error", "error": "expected Kite testnet (eip155:2368), got eip155:2366",
                    })
                    self.assertFalse(baseline.exists())
                    self.assertEqual(cli("snapshot", url, "--network", "mainnet")[0], 0)
                    original = baseline.read_bytes()
                    self.assertEqual(cli("check"), (0, {"status": "unchanged", "url": url, "changes": {}}))
                    self.assertEqual(cli("snapshot", url)[0], 2)
                    for field, value, expected_price in [
                        ("amount", "10000", "0.01 USDC.e"),
                        ("payTo", "0x" + "2"*40, None),
                        ("network", "eip155:2368", "1000 atomic units"),
                        ("asset", "0x" + "3"*40, "1000 atomic units"),
                    ]:
                        with self.subTest(field=field):
                            terms_file.write_text(json.dumps({**terms, field: value}))
                            code, report = cli("check")
                            self.assertEqual(code, 1)
                            self.assertEqual(list(report["changes"]), [field])
                            self.assertEqual(report["changes"][field]["after"], value)
                            if expected_price is None:
                                self.assertNotIn("price", report)
                            else:
                                self.assertEqual(report["price"], {"before": "0.001 USDC.e", "after": expected_price})
                    result = subprocess.run(
                        [sys.executable, "-m", "kite_watch.cli", "check", "--baseline", str(baseline)],
                        capture_output=True, text=True, cwd=ROOT, timeout=5,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn("price: 0.001 USDC.e -> 1000 atomic units", result.stdout)
                    terms_file.unlink()
                    self.assertEqual(cli("check"), (2, {"status": "error", "error": "expected HTTP 402, got HTTP 503"}))
                    self.assertEqual(baseline.read_bytes(), original)
                finally:
                    server.shutdown()
                    thread.join()
            self.assertEqual(cli("check")[0], 2)
            code, report = cli("inspect")
            self.assertEqual(code, 0)
            self.assertEqual(report, {"status": "inspected", "url": url,
                                      "terms": json.loads(original)["terms"], "price": "0.001 USDC.e"})
            self.assertEqual(baseline.read_bytes(), original)
            baseline.write_text(json.dumps({**json.loads(original), "version": True}))
            self.assertEqual(cli("inspect"), (2, {"status": "error", "error": "unsupported baseline format"}))

    def test_check_many_discovers_json_baselines_in_filename_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            nested = directory / "nested.json"
            nested.mkdir()
            (nested / "ignored.json").write_text("{}")
            (directory / "ignored.txt").write_text("{}")

            def batch(*flags):
                return subprocess.run(
                    [sys.executable, "-m", "kite_watch.cli", "check-many", *flags, "--json"],
                    capture_output=True, text=True, cwd=ROOT, timeout=5,
                )

            result = batch("--directory", str(directory))
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout), {
                "status": "error", "error": f"no .json baseline files in {directory}",
            })

            later = directory / "z.json"
            earlier = directory / "a.json"
            terms = json.loads((ROOT / "examples/terms.json").read_text())
            terms_file = directory / "terms.txt"
            terms_file.write_text(json.dumps(terms))
            with ThreadingHTTPServer(("127.0.0.1", 0), handler(terms_file)) as server:
                url = f"http://127.0.0.1:{server.server_port}/quote"
                later.write_text(json.dumps({"version": 1, "url": url, "terms": terms}))
                earlier.write_text("{}")
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    result = batch("--directory", str(directory), "--jobs", "2")
                    explicit = batch(str(earlier), str(later), "--jobs", "2")
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(explicit.returncode, result.returncode)
                    self.assertEqual(explicit.stdout, result.stdout)
                    entries = json.loads(result.stdout)["results"]
                    self.assertEqual(
                        [(entry["baseline"], entry["status"]) for entry in entries],
                        [(str(earlier), "error"), (str(later), "unchanged")],
                    )
                finally:
                    server.shutdown()
                    thread.join()

            result = batch("--directory", str(directory), str(later))
            self.assertEqual(result.returncode, 2)
            self.assertIn("--directory cannot be combined", result.stderr)

    def test_diff_compares_saved_candidates_without_network(self):
        url = "https://seller.invalid/quote"
        terms = json.loads((ROOT / "examples/terms.json").read_text())
        saved = {"version": 1, "url": url, "terms": terms}
        with tempfile.TemporaryDirectory() as tmp:
            approved = Path(tmp) / "approved.json"
            candidate = Path(tmp) / "candidate.json"
            approved.write_text(json.dumps(saved))
            approved_bytes = approved.read_bytes()

            def diff(data, *flags):
                candidate.write_text(json.dumps(data), encoding="utf-8-sig")
                candidate_bytes = candidate.read_bytes()
                result = subprocess.run(
                    [sys.executable, "-m", "kite_watch.cli", "diff", str(candidate),
                     "--baseline", str(approved), "--json", *flags],
                    capture_output=True, text=True, cwd=ROOT, timeout=5,
                )
                self.assertEqual(candidate.read_bytes(), candidate_bytes)
                self.assertEqual(approved.read_bytes(), approved_bytes)
                return result.returncode, json.loads(result.stdout)

            self.assertEqual(diff(saved), (0, {"status": "unchanged", "url": url, "changes": {}}))
            updated = {**saved, "terms": {**terms, "amount": "2000"}}
            self.assertEqual(diff(updated), (1, {
                "status": "changed", "url": url,
                "changes": {"amount": {"before": "1000", "after": "2000"}},
                "price": {"before": "0.001 USDC.e", "after": "0.002 USDC.e"},
            }))
            new_url = "https://seller.invalid/other"
            self.assertEqual(diff({**saved, "url": new_url}), (2, {
                "status": "error", "error": "baseline and candidate must use the same URL",
            }))
            self.assertEqual(diff({**saved, "url": new_url}, "--allow-url-change"), (1, {
                "status": "changed", "url": url,
                "changes": {"url": {"before": url, "after": new_url}},
            }))
            code, report = diff({**updated, "url": new_url}, "--allow-url-change")
            self.assertEqual(code, 1)
            self.assertEqual(report["changes"], {
                "amount": {"before": "1000", "after": "2000"},
                "url": {"before": url, "after": new_url},
            })

    def test_rejects_invalid_endpoint_ports_when_inspecting_a_baseline(self):
        terms = json.loads((ROOT / "examples/terms.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / "baseline.json"
            for port in ("", ":443", ":", ":abc", ":65536", ":0"):
                with self.subTest(port=port):
                    url = f"https://[::1]{port}/quote"
                    baseline.write_text(json.dumps({"version": 1, "url": url, "terms": terms}))
                    result = subprocess.run(
                        [sys.executable, "-m", "kite_watch.cli", "inspect",
                         "--baseline", str(baseline), "--json"],
                        capture_output=True, text=True, cwd=ROOT, timeout=5,
                    )
                    report = json.loads(result.stdout)
                    if port in ("", ":443"):
                        self.assertEqual(result.returncode, 0)
                        self.assertEqual(report["url"], url)
                    else:
                        self.assertEqual(result.returncode, 2)
                        self.assertEqual(report, {
                            "status": "error",
                            "error": "endpoint port must be an integer from 1 to 65535",
                        })

    def test_reports_timeout_for_seller_that_never_sends_headers(self):
        request_received = threading.Event()
        finish_request = threading.Event()

        class SlowSeller(BaseHTTPRequestHandler):
            def do_GET(self):
                request_received.set()
                finish_request.wait(timeout=5)

        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / "baseline.json"
            with ThreadingHTTPServer(("127.0.0.1", 0), SlowSeller) as server:
                url = f"http://127.0.0.1:{server.server_port}/quote"
                terms = json.loads((ROOT / "examples/terms.json").read_text())
                baseline.write_text(json.dumps({"version": 1, "url": url, "terms": terms}))
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    result = subprocess.run(
                        [sys.executable, "-m", "kite_watch.cli", "check", "--baseline", str(baseline),
                         "--timeout", "0.5", "--json"], capture_output=True, text=True, cwd=ROOT, timeout=5,
                    )
                    self.assertTrue(request_received.is_set())
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(json.loads(result.stdout), {"status": "error", "error": "endpoint request timed out"})
                finally:
                    finish_request.set()
                    server.shutdown()
                    thread.join()

    def test_reject_ambiguous_or_invalid_challenges(self):
        for options in ([], [{}, {}], [{"scheme":"exact","amount":1}]):
            header = base64.b64encode(json.dumps({"x402Version":2,"accepts":options}).encode())
            with self.assertRaises(ValueError):
                decode(header)
        with self.assertRaises(ValueError):
            decode("not-base64")

    def test_known_kite_prices_preserve_atomic_precision(self):
        cases = [
            ("eip155:2366", "0x7ab6f3ed87c42ef0adb67ed95090f8bf5240149e", "1000001", "1.000001 USDC.e"),
            ("eip155:2368", "0x38129cf4ce5e183eff248f42a7d345bb1b47621a", "1", "0.000000000000000001 pieUSD"),
            ("eip155:2368", "0x7ab6f3ed87c42ef0adb67ed95090f8bf5240149e", "1000001", "1000001 atomic units"),
        ]
        for network, asset, amount, expected in cases:
            with self.subTest(network=network, asset=asset):
                self.assertEqual(price({"network": network, "asset": asset, "amount": amount}), expected)
