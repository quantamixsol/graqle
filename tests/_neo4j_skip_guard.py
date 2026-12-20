"""DL-04 (P-AM-4): fail-closed guard for skipped live-Neo4j tests.

CI has no Neo4j service container, so every test that needs a live Neo4j
server currently calls ``pytest.skip(...)`` and the run exits green —
silently turning a required check into a no-op. Call
``skip_no_live_neo4j(...)`` instead of a bare ``pytest.skip(...)`` at the
specific call sites that skip because no live Neo4j server is reachable
(not for any other skip reason). Doing so explicitly records the skip so the
session hooks below (wired into ``tests/conftest.py``) fail the run, with an
explicit, auditable opt-out for environments that genuinely have none.

For tests that skip because a precondition dataset (a populated SOT graph) is
missing — as distinct from the server being unreachable — use
``skip_sot_unpopulated(...)`` instead. This helper does NOT record the skip
and will not trip the fail-closed guard, since a missing dataset is a benign
precondition failure, not an infrastructure availability issue.

Both helpers are deliberately explicit calls, not a text-matching heuristic over
skip reasons or a pytest marker inspected after the fact: a skip reason
can legitimately contain the substring "neo4j" for reasons unrelated to
live-infra availability (e.g. an API-removal skip on a `to_neo4j` test),
and a marker is not reliably recoverable from a collection-time,
module-level skip. Recording at the call site has neither failure mode.
"""

from __future__ import annotations

import os

import pytest

ALLOW_ENV_VAR = "GRAQLE_ALLOW_NEO4J_SKIP"

# Reset at the start of every session so repeated in-process pytest runs
# (e.g. via the `pytester` fixture) do not leak state between sessions.
_neo4j_skips: list[str] = []


def skip_no_live_neo4j(reason: str, *, allow_module_level: bool = False) -> None:
    """Skip the current test/module because no live Neo4j server is
    reachable, recording the skip for the fail-closed session guard
    before raising."""
    _neo4j_skips.append(reason)
    pytest.skip(reason, allow_module_level=allow_module_level)


def skip_sot_unpopulated(reason: str, *, allow_module_level: bool = False) -> None:
    """Skip the current test/module because a precondition SOT graph dataset
    is missing. Does NOT record the skip for the fail-closed guard (benign
    precondition failure, not an infrastructure availability issue)."""
    pytest.skip(reason, allow_module_level=allow_module_level)


def pytest_sessionstart(session) -> None:  # noqa: ARG001 (pluggy requires this exact param name)
    _neo4j_skips.clear()


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ARG001 (pluggy requires this exact param name)
    if not _neo4j_skips:
        return
    if os.environ.get(ALLOW_ENV_VAR) == "1":
        return
    skips = list(_neo4j_skips)
    terminalreporter = session.config.pluginmanager.get_plugin("terminalreporter")
    header = (
        f"FAIL-CLOSED ({ALLOW_ENV_VAR}): {len(skips)} live-Neo4j test(s) skipped — "
        f"a skip is not a pass. Set {ALLOW_ENV_VAR}=1 to explicitly allow this."
    )
    if terminalreporter is not None:
        terminalreporter.write_line("")
        terminalreporter.write_line(header, red=True, bold=True)
        for skip in skips:
            terminalreporter.write_line(f"  {skip}", red=True)
    if session.exitstatus == 0:
        session.exitstatus = 1
