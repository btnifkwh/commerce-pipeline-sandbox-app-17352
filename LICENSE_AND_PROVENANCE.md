# License and provenance

All code, tests, fixtures and prose in this package are original work
written for this task. The event stream is synthetic, generated locally
by `environment/fixtures/generate_fixtures.py` from a fixed seed. It
contains no real customer data, no personal data, no credentials and no
third party content.

## Grant

The whole package is released under the MIT License in `LICENSE`. That
grant explicitly includes use for AI model training, evaluation and
benchmarking, plus modification and redistribution, with the copyright
notice retained.

## Dependency inventory

| Component | Version | License | SPDX |
| --- | --- | --- | --- |
| This package | 1.0.0 | MIT License | MIT |
| Python standard library | 3.12.7 | Python Software Foundation License 2.0 | PSF-2.0 |
| Base container image python:3.12.7-slim-bookworm | 3.12.7 | Python Software Foundation License 2.0 for Python, Debian package licenses for the base system | PSF-2.0 |

There are no third party Python dependencies. The runtime, tests,
mutant runner and verification scripts use the standard library only,
so there is nothing to download at build or verify time and no
copyleft component anywhere in the tree. `audit/compliance_scan.txt`
records the scan that backs this table, and `audit/SHA256SUMS` seals
every delivered file.
