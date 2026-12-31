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
| This package | 3.0.0 | MIT License | MIT |
| Python standard library | 3.12.7 | Python Software Foundation License 2.0 | PSF-2.0 |
| Base container image python:3.12.7-slim-bookworm | 3.12.7 | PSF-2.0 for Python, Debian package licenses for the base system | PSF-2.0 |
| pg8000 | 1.31.2 | BSD 3-Clause License | BSD-3-Clause |
| redis (redis-py client) | 5.2.1 | MIT License | MIT |
| scramp | 1.4.5 | MIT No Attribution License | MIT-0 |
| asn1crypto | 1.5.1 | MIT License | MIT |
| python-dateutil | 2.9.0.post0 | Apache License 2.0 and BSD 3-Clause License | Apache-2.0 AND BSD-3-Clause |
| six | 1.16.0 | MIT License | MIT |
| Database image postgres:16.4-alpine | 16.4 | PostgreSQL License | PostgreSQL |
| Cache image redis:7.2.4-alpine | 7.2.4 | BSD 3-Clause License | BSD-3-Clause |

Direct Python dependencies are pg8000 and redis, pinned in
`requirements.lock` together with their transitive dependencies
scramp, asn1crypto, python-dateutil and six. The machine readable
inventory is `spdx_inventory.json`. Every component above uses a
permissive license; no copyleft component is added by this
package. `audit/compliance_scan.txt` records the scan that backs
this table, and `audit/SHA256SUMS` seals every delivered file.
