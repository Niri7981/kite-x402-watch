"""Command line interface. No credential or signing support."""
import argparse
import errno
import http.client
import json
import math
import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from .terms import FIELDS, decode, normalize, price

CHECK_ERRORS = (OSError, ValueError, http.client.HTTPException, RecursionError)
KITE_NETWORKS = {"mainnet": "eip155:2366", "testnet": "eip155:2368"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def validate_url(url):
    if not isinstance(url, str):
        raise ValueError("invalid endpoint")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None or parts.fragment:
        raise ValueError("expected an HTTP(S) URL without credentials or fragment")


def observe(url, timeout):
    validate_url(url)
    try:
        response = build_opener(NoRedirect).open(url, timeout=timeout)
    except HTTPError as exc:
        response = exc
    except TimeoutError as exc:
        raise ValueError("endpoint request timed out") from exc
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise ValueError("endpoint request timed out") from exc
        raise ValueError(f"could not reach endpoint: {exc.reason}") from exc
    with response:
        if response.status != 402:
            raise ValueError(f"expected HTTP 402, got HTTP {response.status}")
        return decode(response.headers.get("payment-required"))


def positive_timeout(value):
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("timeout must be a positive number of seconds") from None
    if not math.isfinite(seconds) or not 0 < seconds <= 60:
        raise argparse.ArgumentTypeError("timeout must be greater than 0 and at most 60 seconds")
    return seconds


def load_baseline(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("unsupported baseline format")
    url = data.get("url")
    validate_url(url)
    return url, normalize(data.get("terms"))


def save_baseline(path, data):
    """Create a new baseline, publishing the staged file atomically where supported."""
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".kite-watch-") as directory:
        staged = Path(directory) / "snapshot.json"
        with staged.open("x", encoding="utf8") as out:
            json.dump(data, out, indent=2)
            out.write("\n")
        try:
            os.link(staged, path)
        except OSError as exc:
            link_unsupported = exc.errno in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EPERM}
            if not link_unsupported and getattr(exc, "winerror", None) != 1:
                raise
            with staged.open("rb") as source:
                target = path.open("xb")
                try:
                    with target:
                        shutil.copyfileobj(source, target)
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise


def compare(url, old, new, *, candidate_url=None):
    changes = {key: {"before": old[key], "after": new[key]} for key in FIELDS if new[key] != old[key]}
    if candidate_url is not None and candidate_url != url:
        changes["url"] = {"before": url, "after": candidate_url}
    lines = [f"{key}: {values['before']} -> {values['after']}" for key, values in changes.items()]
    status = "changed" if changes else "unchanged"
    report = {"status": status, "url": url, "changes": changes}
    if changes.keys() & {"amount", "asset", "network"}:
        previous_price, current_price = price(old), price(new)
        report["price"] = {"before": previous_price, "after": current_price}
        lines.append(f"price: {previous_price} -> {current_price}")
    return int(bool(changes)), report, "\n".join([status, *lines])


def describe_quote(status, heading, url, terms):
    display_price = price(terms)
    lines = [heading, f"url: {url}", *(f"{key}: {terms[key]}" for key in FIELDS),
             f"price: {display_price}"]
    return 0, {"status": status, "url": url, "terms": terms, "price": display_price}, "\n".join(lines)


def check_baseline(path, timeout, *, candidate_url=None):
    url, old = load_baseline(path)
    endpoint = url if candidate_url is None else candidate_url
    return compare(url, old, observe(endpoint, timeout), candidate_url=candidate_url)


def require_network(terms, network):
    if network is not None and terms["network"] != KITE_NETWORKS[network]:
        raise ValueError(f"expected Kite {network} ({KITE_NETWORKS[network]}), got {terms['network']}")


def check_batch_entry(path, timeout):
    try:
        code, result, message = check_baseline(path, timeout)
    except CHECK_ERRORS as exc:
        code, result, message = 2, {"status": "error", "error": str(exc)}, f"error: {exc}"
    return code, {"baseline": str(path), **result}, f"{path}: {message}"


def check_many(paths, timeout, jobs):
    check_one = partial(check_batch_entry, timeout=timeout)
    if jobs == 1 or len(paths) == 1:
        entries = [check_one(path) for path in paths]
    else:
        with ThreadPoolExecutor(max_workers=min(jobs, len(paths))) as executor:
            entries = list(executor.map(check_one, paths))

    results = []
    messages = []
    exit_code = 0
    for code, result, message in entries:
        results.append(result)
        messages.append(message)
        exit_code = max(exit_code, code)
    return exit_code, {"status": ("unchanged", "changed", "error")[exit_code], "results": results}, "\n".join(messages)


def run(args):
    if args.command == "check-many":
        paths = args.baselines
        if args.directory is not None:
            paths = sorted(path for path in args.directory.iterdir()
                           if path.suffix == ".json" and path.is_file())
            if not paths:
                raise ValueError(f"no .json baseline files in {args.directory}")
        return check_many(paths, args.timeout, args.jobs)
    if args.command == "quote":
        terms = observe(args.url, args.timeout)
        require_network(terms, args.network)
        return describe_quote("quoted", "Current payment terms", args.url, terms)
    path = args.baseline
    if args.command == "check":
        return check_baseline(path, args.timeout, candidate_url=args.candidate_url)
    if args.command == "snapshot":
        terms = observe(args.url, args.timeout)
        if terms["network"] not in KITE_NETWORKS.values():
            raise ValueError("initial baseline must advertise a Kite network")
        require_network(terms, args.network)
        data = {"version": 1, "url": args.url, "terms": terms}
        save_baseline(path, data)
        return 0, {"status": "saved", **data}, f"Saved {path}: {price(terms)}, payTo {terms['payTo']}"
    url, old = load_baseline(path)
    if args.command == "inspect":
        return describe_quote("inspected", "Saved payment terms", url, old)
    candidate_url, new = load_baseline(args.candidate)
    if candidate_url != url and not args.allow_url_change:
        raise ValueError("baseline and candidate must use the same URL")
    return compare(url, old, new, candidate_url=candidate_url)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="kite-watch")
    try:
        installed_version = version("kite-x402-watch")
    except PackageNotFoundError:
        installed_version = "(uninstalled source)"
    parser.add_argument("--version", action="version", version=f"%(prog)s {installed_version}")
    subs = parser.add_subparsers(dest="command", required=True)
    snapshot = subs.add_parser("snapshot", help="create a new baseline for review")
    snapshot.add_argument("url")
    snapshot.add_argument("--network", choices=KITE_NETWORKS,
                          help="require this Kite network before saving")
    quote = subs.add_parser("quote", help="read current payment terms without saving a baseline")
    quote.add_argument("url")
    quote.add_argument("--network", choices=KITE_NETWORKS,
                       help="require this Kite network in the current quote")
    check = subs.add_parser("check", help="compare with a saved baseline")
    check.add_argument("--candidate-url", metavar="URL",
                       help="read a proposed replacement endpoint and compare it with the saved baseline")
    batch = subs.add_parser("check-many", help="check multiple baselines and report all outcomes")
    batch.add_argument("baselines", type=Path, nargs="*", metavar="FILE")
    batch.add_argument("--directory", type=Path, metavar="DIR",
                       help="check .json files directly in this directory")
    batch.add_argument("--jobs", type=int, choices=range(1, 17), default=1, metavar="N",
                       help="simultaneous checks from 1 to 16 (default: 1)")
    inspect = subs.add_parser("inspect", help="show saved payment terms without contacting the endpoint")
    diff = subs.add_parser("diff", help="compare two saved baselines without contacting the endpoint")
    diff.add_argument("candidate", type=Path)
    diff.add_argument("--allow-url-change", action="store_true",
                      help="include different endpoint URLs in the diff")
    for sub in (snapshot, check, inspect, diff):
        sub.add_argument("--baseline", type=Path, default=Path("kite-baseline.json"))
    for sub in (snapshot, check, inspect, diff, batch, quote):
        sub.add_argument("--json", action="store_true")
    for sub in (snapshot, check, batch, quote):
        sub.add_argument("--timeout", type=positive_timeout, default=5, metavar="SECONDS",
                         help="network timeout in seconds, up to 60 (default: 5)")
    args = parser.parse_args(argv)
    if args.command == "check-many":
        if args.directory is None and not args.baselines:
            batch.error("provide at least one FILE or --directory")
        if args.directory is not None and args.baselines:
            batch.error("--directory cannot be combined with FILE arguments")
    try:
        code, payload, message = run(args)
    except CHECK_ERRORS as exc:
        code, payload, message = 2, {"status": "error", "error": str(exc)}, f"error: {exc}"
    print(json.dumps(payload, ensure_ascii=False) if args.json else message)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
