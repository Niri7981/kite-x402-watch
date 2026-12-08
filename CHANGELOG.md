# Changelog

## Unreleased

- Extend the GitHub Actions example with batch checks and downloadable JSON reports.

- Allow concurrent quote checks with `check-many --jobs` while preserving report order.

- Include formatted before and after prices in JSON reports when the amount, token, or network changes.

- Added `kite-watch diff` to compare approved and candidate snapshots offline before accepting new terms.
- Show the before and after price when a check detects a different token or network, even if the raw amount is unchanged.
- Added `kite-watch inspect` to read saved terms and display their price offline.
- Made network timeouts configurable and distinguished timeouts from other endpoint failures.
- Added a GitHub Actions example that reports changed terms separately from comparison errors.
- Added an installed-wheel demo for snapshot, unchanged and changed quotes, and a seller outage.
- Documented architecture, CLI usage, testing, and deployment.

## 0.1.0

Initial local release: snapshot and compare Kite x402 payment terms, text and JSON reports, CI exit codes and an offline seller demo.
