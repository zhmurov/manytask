# Test behavior inventory

[baseline.tsv](baseline.tsv) records the cases in `df4b8d166022ec57b5b262d1c7f6d4784dd1393e`.
Each Python row identifies a pytest case, including its parameter ID where present. The Node
rows use the titles emitted by the test runner. The course-template rows identify the
observable checks in its workflow. The `level` column names the boundary exercised by the
module. Some modules contain tests at more than one level.

| Suite | Modules | Cases | Shared fixtures and runners |
| --- | ---: | ---: | --- |
| Manytask Python | 23 | 796 | `tests/conftest.py` PostgreSQL 17 container, Alembic upgrade/downgrade and DB transactions, `tests/helpers.py` Flask and RMS doubles |
| Manytask JavaScript | 9 | 43 | Node test runner, small DOM and HTTP doubles in each widget module |
| Checker | 27 | 842 | `tests/conftest.py` supplies temporary course resources and the Firejail switch, Git repositories use temporary directories |
| MR reviewer | 37 | 256 | `tests/conftest.py` ASGI client, fakeredis, HTTP doubles and shared check contexts, plus adapters in `tests/_fakes.py` |
| Course template | 1 workflow | 9 checks | In-tree checker, temporary export tree, built base and testenv Docker images |

The reviewer count includes its opt-in benchmark. The checker count includes cases
collected with CI's `--skip-firejail` switch, where Firejail cases are skipped at
execution. Collection and passing counts are tracked separately.

## Ownership during replacement

Every baseline row starts as retained. A replacing branch should add
`plans/testing/TNN.md` and record original node IDs or Node titles, replacement
IDs and coverage level. Record a removed duplicate against its surviving
case and explain the matching setup, assertions and observable behavior. Keep the
baseline stable so a later branch can compare it against the collected tests and
these mapping files. A case may stay in place when its boundary still matters.

| Overlap to inspect | What must survive |
| --- | --- |
| Checker shared-folder detection: matching patterns, deleted student files and single-task fallback appear in both detection modules | Preserve direct selector inputs and the Git-backed change-discovery examples when consolidating fixture setup |
| Manytask score checks span `test_api.py`, `test_db_api.py`, `test_course.py` and model tests | Preserve HTTP formatting and status, deadline/reduction rules, persistence, transaction and solved-flag behavior |
| Manytask mock RMS tests and provider-specific tests exercise common provisioning operations | Preserve observable shared results and separate provider request/error assertions |
| Reviewer client reporting and worker scoring both cover retry behavior | Preserve transport retry rules and worker-facing state transitions separately |
| Template validation and checker exporter tests verify overlapping privacy rules | Preserve both adversarial small trees and the actual published template in its Docker fixture |

No existing case was removed in the inventory change.

## CI baseline and execution notes

The [Test run](https://github.com/manytask/manytask/actions/runs/47439945858)
for the baseline SHA passed. Measured step times exclude dependency setup and image
build jobs.

| Step | Duration |
| --- | ---: |
| Manytask tests and Node tests | 1 min 35 s |
| Checker tests | 12 s |
| MR reviewer tests | 9 s |
| Manytask lint | 8 s |
| Checker lint | 6 s |
| MR reviewer lint | 7 s |

The closest successful [course-template run](https://github.com/manytask/manytask/actions/runs/47399810313)
on main used `4236cc538af89e57bdbd530fd26ed1c1ff3de2ec`. Validation took 3 s,
the Docker build and raw-checkout check took 1 min 21 s, and grading the
known solutions took 7 s.

- Manytask's Testcontainers setup requires a working Docker endpoint. The Makefile
  disables Ryuk by default because it can fail to connect on macOS. Schema and
  migrations still run in the actual PostgreSQL container.
- Checker CI skips 94 Firejail cases by design. Known expected failures are
  marked in checker resolver, script plugin and Manytask configuration tests.
- The reviewer benchmark uses a separate marker. Checklist Git tests have a
  platform capability skip when Git is unavailable, and the worker integration
  uses fakeredis.
- The baseline runs above succeeded. They establish the cost for those executions,
  and repeated failures would need separate run evidence before classifying a
  scenario as flaky.

Local baseline collection used the component virtual environments. The Node suite
ran all 43 cases successfully. The registry includes every collected case, including
the tests that execution markers can skip.
