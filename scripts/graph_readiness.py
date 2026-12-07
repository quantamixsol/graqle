"""Graph readiness check for the R26 switchover (REL-090-F1).

Runs the same checks on any GraQle graph, given its config, against a SCRATCH
copy only: a JSON graph copy or the scratch Neo4j on bolt port 7690. The shared
Neo4j (port 7687) is refused. Writes a JSON report and prints a one-line verdict.
Exit code is non-zero on any failed check.

Usage:
    python scripts/graph_readiness.py --config graqle.yaml --graph-copy /tmp/copy.json \
        --out /tmp/readiness.json [--skip-reason] [--require-layer]

Checks: version, health, learn round trip, reason smoke, provenance chain,
R26 decision layer (pass-through, opt-out, configured provider EXECUTE/HOLD).
A check that cannot run reports ``skipped`` with a reason; skips are counted in
the verdict and never read as a pass. ``--require-layer`` turns a missing
decision layer into a failure (use it for the 0.90 release candidate).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SHARED_NEO4J_PORT = "7687"
PASS, FAIL, SKIPPED = "pass", "fail", "skipped"


def refuse_shared_neo4j(*values: str | None) -> None:
    """Fail closed if any config text points at the shared Neo4j (port 7687)."""
    for value in values:
        if value and re.search(r"(?<!\d)" + SHARED_NEO4J_PORT + r"(?!\d)", value):
            raise SystemExit(f"refused: {SHARED_NEO4J_PORT} is the shared Neo4j; use a scratch copy")


def _result(status: str, **detail: Any) -> dict[str, Any]:
    return {"status": status, **detail}


def _guard(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run one check; any exception is a failure, never a pass."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 - fail closed
        return _result(FAIL, error=f"{type(exc).__name__}: {exc}"[:300])


def check_version() -> dict[str, Any]:
    import graqle

    version = getattr(graqle, "__version__", None)
    return _result(PASS if version else FAIL, version=version)


def check_health(graph: Any) -> dict[str, Any]:
    nodes, edges = graph.nodes, graph.edges
    connected: set[str] = set()
    for e in edges.values():
        connected.add(e.source_id)
        connected.add(e.target_id)
    orphans = sum(1 for nid in nodes if nid not in connected)
    with_chunks = sum(1 for n in nodes.values() if getattr(n, "chunks", None))
    return _result(
        PASS if nodes else FAIL,
        nodes=len(nodes),
        edges=len(edges),
        orphans=orphans,
        chunk_coverage=(with_chunks / len(nodes)) if nodes else 0.0,
    )


def _server(config: str, graph_copy: str | None) -> Any:
    from graqle.plugins.mcp_dev_server import KogniDevServer

    server = KogniDevServer(config_path=config)
    if graph_copy:
        server._graph_file = graph_copy  # scratch copy only; never the live file
    return server


async def check_learn_round_trip(server: Any) -> dict[str, Any]:
    tag = f"readiness-{uuid.uuid4().hex[:12]}"
    text = f"READINESS PROBE {tag}: temporary lesson, safe to delete"
    learned = json.loads(await server.handle_tool("graq_learn", {
        "mode": "knowledge", "description": text, "domain": "readiness", "tags": [tag],
    }))
    node_id = learned.get("node_id")
    if not learned.get("recorded") or not node_id:
        return _result(FAIL, step="write", reply=learned)
    graph = server._load_graph()
    in_graph = node_id in graph.nodes
    lessons = json.loads(await server.handle_tool(
        "graq_lessons", {"operation": tag, "severity_filter": "all"}))
    context = json.loads(await server.handle_tool("graq_context", {"task": tag}))
    in_lessons = tag in json.dumps(lessons)
    in_context = tag in json.dumps(context)
    removed = False
    if in_graph:
        graph.nodes.pop(node_id, None)
        graph.edges = {k: e for k, e in graph.edges.items()
                       if node_id not in (e.source_id, e.target_id)}
        server._save_graph(graph)
        removed = node_id not in graph.nodes
    ok = in_graph and (in_lessons or in_context) and removed
    return _result(
        PASS if ok else FAIL, node_id=node_id, read_back_in_graph=in_graph,
        read_back_via_lessons=in_lessons, read_back_via_context=in_context, removed=removed,
    )


async def check_reason_smoke(server: Any) -> dict[str, Any]:
    out = json.loads(await server.handle_tool(
        "graq_reason", {"question": "What does this graph describe?", "max_rounds": 1}))
    ok = bool(out.get("answer")) and not out.get("error") and not out.get("backend_error")
    return _result(PASS if ok else FAIL, rounds=out.get("rounds"), nodes_used=out.get("nodes_used"),
                   error=out.get("error") or out.get("backend_error"))


def check_provenance(root: Path) -> dict[str, Any]:
    from graqle.intelligence.governance.audit import AuditTrail

    trail = AuditTrail(root)
    sessions = trail.list_sessions(limit=1000)
    if not sessions:
        return _result(SKIPPED, reason="no audit sessions in this graph copy")
    bad = []
    for meta in sessions:
        sid = meta.get("session_id")
        session = trail.load_session(sid) if sid else None
        if session is None or not session.verify_chain():
            bad.append(sid)
    return _result(PASS if not bad else FAIL, sessions=len(sessions), broken=bad[:10])


def check_decision_layer(require_layer: bool) -> dict[str, Any]:
    try:
        from graqle.assurance.decision_layer import default_wiring as dw
        from graqle.assurance.decision_layer.bridge import NOT_APPLICABLE, combine_outcome
        from graqle.assurance.outcomes import GateOutcome
        from graqle.assurance.settings import DagSettings
    except ImportError as exc:
        status = FAIL if require_layer else SKIPPED
        return _result(status, reason=f"decision layer not present: {exc}"[:200])

    class _Out:
        def __init__(self, outcome: str) -> None:
            self.outcome = outcome

    def stage_for(label: str) -> Callable[[Any, Any], Any]:
        return lambda _c, _x: _Out(label)

    details: dict[str, Any] = {}
    dw.clear_layer_provider()
    try:
        wiring = dw.resolve_layer_wiring()
        passthrough = wiring.mode == "pass-through" and not wiring.provider_configured
        same = True
        for base in GateOutcome:
            out, _rule, _codes, _err, label = combine_outcome(
                base, "R", [], wiring.stage, None, None)
            # a base REJECT is never re-evaluated by the layer (label NOT_EVALUATED)
            expected = "NOT_EVALUATED" if base is GateOutcome.REJECT else NOT_APPLICABLE
            same = same and out is base and label == expected
        details["pass_through_equals_off"] = passthrough and same

        dw.configure_layer_provider(dw.LayerProvider(
            ontology=object(), extractor=object(), stage=stage_for("PERMIT")))
        active = dw.resolve_layer_wiring()
        execute, *_ = combine_outcome(GateOutcome.EXECUTE, "R", [], active.stage, None, None)
        dw.configure_layer_provider(dw.LayerProvider(
            ontology=object(), extractor=object(), stage=stage_for("HOLD")))
        held, *_ = combine_outcome(
            GateOutcome.EXECUTE, "R", [], dw.resolve_layer_wiring().stage, None, None)
        details["provider_execute"] = execute is GateOutcome.EXECUTE
        details["provider_hold"] = held is GateOutcome.HOLD

        dw.configure_layer_provider(dw.LayerProvider(ontology=object()))
        try:
            dw.resolve_layer_wiring()
            details["partial_provider_fails_closed"] = False
        except dw.LayerConfigurationError:
            details["partial_provider_fails_closed"] = True
    finally:
        dw.clear_layer_provider()

    details["default_is_on"] = DagSettings.model_fields["decision_layer"].default == "graph"
    details["opt_out_never_imports_layer"] = _opt_out_leaves_layer_unimported()
    return _result(PASS if all(details.values()) else FAIL, **details)


def _opt_out_leaves_layer_unimported() -> bool:
    """With the opt-out set, importing the baseline gate must not load the bridge module."""
    code = (
        "import sys; import graqle.assurance.baseline; "
        "print('graqle.assurance.decision_layer.bridge' in sys.modules)"
    )
    env = {**__import__("os").environ, "GRAQLE_DAG_DECISION_LAYER": "off"}
    run = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, env=env, timeout=120, check=False, cwd=str(ROOT))
    return run.returncode == 0 and run.stdout.strip() == "False"


def run_all(config: str, graph_copy: str | None, skip_reason: bool,
            require_layer: bool) -> dict[str, Any]:
    checks: dict[str, dict[str, Any]] = {}
    checks["version"] = _guard(check_version)
    server_box: dict[str, Any] = {}

    def load() -> dict[str, Any]:
        server_box["server"] = _server(config, graph_copy)
        graph = server_box["server"]._load_graph()
        if graph is None:
            return _result(FAIL, error="graph did not load")
        server_box["graph"] = graph
        return check_health(graph)

    checks["health"] = _guard(load)
    server = server_box.get("server")
    if server is None or "graph" not in server_box:
        for name in ("learn_round_trip", "reason_smoke", "provenance_chain"):
            checks[name] = _result(FAIL, error="graph not loaded")
    else:
        checks["learn_round_trip"] = _guard(lambda: asyncio.run(check_learn_round_trip(server)))
        if skip_reason:
            checks["reason_smoke"] = _result(SKIPPED, reason="--skip-reason")
        else:
            checks["reason_smoke"] = _guard(lambda: asyncio.run(check_reason_smoke(server)))
        checks["provenance_chain"] = _guard(lambda: check_provenance(Path(config).resolve().parent))
    checks["decision_layer"] = _guard(lambda: check_decision_layer(require_layer))
    failed = sorted(k for k, v in checks.items() if v["status"] == FAIL)
    skipped = sorted(k for k, v in checks.items() if v["status"] == SKIPPED)
    return {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "config": config, "graph_copy": graph_copy,
        "checks": checks, "failed": failed, "skipped": skipped,
        "verdict": "FAIL" if failed else ("PASS_WITH_SKIPS" if skipped else "PASS"),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", required=True, help="graqle.yaml of the graph under test")
    p.add_argument("--graph-copy", help="scratch JSON copy of the graph (never the live file)")
    p.add_argument("--out", required=True, help="path of the JSON report")
    p.add_argument("--skip-reason", action="store_true", help="skip the model-backed reason smoke")
    p.add_argument("--require-layer", action="store_true", help="missing decision layer is a failure")
    args = p.parse_args(argv)

    cfg_path = Path(args.config)
    refuse_shared_neo4j(cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else None,
                        args.graph_copy)
    report = run_all(args.config, args.graph_copy, args.skip_reason, args.require_layer)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"{report['verdict']}: failed={report['failed']} skipped={report['skipped']} -> {args.out}")
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
