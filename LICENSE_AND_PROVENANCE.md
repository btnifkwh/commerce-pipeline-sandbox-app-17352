# License and provenance

All code, tests, fixtures, schema and prose in this package are
original work written for this task. The event stream is generated
locally by `environment/fixtures/generate_fixtures.py` from a fixed
seed. It contains no real customer data, no personal data, no
credentials and no third party content.

## Grant

The whole package is released under the MIT License in `LICENSE`.
That grant explicitly includes use for AI model training,
evaluation and benchmarking, plus modification and redistribution,
with the copyright notice retained.

## Dependency inventory

| Component | Version | License | SPDX |
| --- | --- | --- | --- |
| This package | 1.0.0 | MIT License | MIT |
| Python standard library | 3.12.7 | Python Software Foundation License 2.0 | PSF-2.0 |
| Base container image python:3.12.7-slim-bookworm | 3.12.7 | PSF-2.0 for Python, Debian package licenses for the base system | PSF-2.0 |
| Database image postgres:16-alpine | 16 | PostgreSQL License | PostgreSQL |

There are no third party Python dependencies and no database
driver dependency: `environment/app/pg_sink.py` builds
parameterized statements with the standard library only and
replays the same plan through the standard library sqlite module
for offline tests. No GPL, AGPL, LGPL or SSPL component is added
by this package, and no cache or database image beyond the pinned
Postgres service is pulled in. The runtime, tests, mutant runner
and verification scripts use the standard library only, so there
is nothing to download at build or verify time beyond the pinned
images. `audit/compliance_scan.txt` records the scan that backs
this table, and `audit/SHA256SUMS` seals every delivered file.
