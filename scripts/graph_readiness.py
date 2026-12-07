"""Graph readiness check for the R26 switchover (REL-090-F1).

Runs the same checks on any GraQle graph, given its config, against a SCRATCH
JSON copy only. ``--graph-copy`` is required: the copy is loaded explicitly and
pre-set on the server, so the server never auto-discovers a graph file in the
working directory, never connects to Neo4j, and never starts the background
grow watcher or the S3 sync. A config that names a Neo4j backend is refused
unless it carries an explicit URI on the scratch port 7690. Writes a JSON
report and prints a one-line verdict. Exit code is non-zero on any failed check
and on skipped checks unless ``--allow-skips`` is given.

Usage:
    python scripts/graph_readiness.py --config graqle.yaml --graph-copy /tmp/copy.json \
        --out /tmp/readiness.json [--skip-reason] [--require-layer] [--allow-skips]

Checks: version, health, learn round trip (written, read back from disk,
removed, removal confirmed from disk), reason smoke, provenance chain, R26
decision layer (pass-through, opt-out, configured provider EXECUTE/HOLD).
A check that cannot run reports ``skipped`` with a reason; skips are counted in
the verdict and never read as a pass. ``--require-layer`` turns a missing
decision layer into a failure (use it for the 0.90 release candidate).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SHARED_NEO4J_PORT = "7687"
SCRATCH_NEO4J_PORT = 7690
LIVE_GRAPH_NAMES = ("graqle.json", "knowledge_graph.json", "graph.json")
PASS, FAIL, SKIPPED = "pass", "fail", "skipped"
_FAR_FUTURE_MTIME = 9999999999.0  # same sentinel the server uses to disable hot-reload


def refuse_shared_neo4j(*values: str | None) -> None:
    """Fail closed if any config text points at the shared Neo4j (port 7687)."""
    for value in values:
        if value and re.search(r"(?<!\d)" + SHARED_NEO4J_PORT + r"(?!\d)", value):
            raise SystemExit(f"refused: {SHARED_NEO4J_PORT} is the shared Neo4j; use a scratch copy")


def _graph_section(config_text: str) -> dict[str, Any]:
    import yaml

    data = yaml.safe_load(config_text) or {}
    section = data.get("graph") if isinstance(data, dict) else None
    return section if isinstance(section, dict) else {}


def refuse_unsafe_backend(config_text: str | None) -> None:
    """Allowlist: a neo4j connector needs an explicit literal URI on the scratch port."""
    if not config_text:
        return
    try:
        section = _graph_section(config_text)
    except Exception as exc:  # noqa: BLE001 - unreadable config is refused
        raise SystemExit(f"refused: config is not parseable ({type(exc).__name__})") from exc
    connector = str(section.get("connector") or "networkx").lower()
    if connector != "neo4j":
        return
    uri = section.get("uri")
    port = None
    if isinstance(uri, str) and "$" not in uri and "{" not in uri:
        try:
            port = urlparse(uri).port
        except ValueError:
            port = None
    if port != SCRATCH_NEO4J_PORT:
        raise SystemExit(
            f"refused: neo4j backend needs an explicit literal uri on port {SCRATCH_NEO4J_PORT}")


def resolve_scratch_copy(config: str, graph_copy: str | None) -> Path:
    """Return the resolved scratch copy or exit; never fall back to a live file."""
    if not graph_copy:
        raise SystemExit("refused: --graph-copy is required (scratch copy only)")
    copy = Path(graph_copy).resolve()
    if not copy.is_file() or copy.suffix != ".json":
        raise SystemExit("refused: --graph-copy must be an existing .json file")
    live: set[Path] = set()
    for base in {Path(config).resolve().parent, Path.cwd().resolve()}:
        live.update((base / name).resolve() for name in LIVE_GRAPH_NAMES)
    if copy in live:
        raise SystemExit("refused: --graph-copy is a live graph file, not a scratch copy")
    return copy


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
    return _result(PASS if version else FAIL, version=version,
                   graqle_file=getattr(graqle, "__file__", None))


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


def _server(config: str, copy: Path) -> Any:
    """Build a server whose only graph is the scratch copy (no auto-discovery, no backend)."""
    os.environ["GRAQLE_DISABLE_BACKGROUND_GROW"] = "1"
    os.environ["GRAQLE_OFFLINE"] = "1"
    # The R22 SHACL output gate judges per-call governance traces (it blocks every call of a
    # standalone probe, replies included), so the probe turns it off; a block would hide the
    # learn reply and leave the probe node in the copy. The server module reads it at import.
    os.environ["GRAQLE_SHACL_GATE"] = "0"
    from graqle.config.settings import GraqleConfig
    from graqle.core.graph import Graqle
    from graqle.plugins import mcp_dev_server
    from graqle.plugins.mcp_dev_server import KogniDevServer

    mcp_dev_server._SHACL_GATE_ENABLED = False

    server = KogniDevServer(config_path=config)
    cfg_path = Path(config)
    cfg = GraqleConfig.from_yaml(str(cfg_path)) if cfg_path.exists() else GraqleConfig.default()
    graph = Graqle.from_json(str(copy), config=cfg)
    server._config = cfg
    server._graph = graph
    server._graph_file = str(copy)
    server._graph_mtime = _FAR_FUTURE_MTIME  # a hot-reload would re-run auto-discovery
    server._kg_load_state = "LOADED"
    server._assign_backend(graph, cfg)
    assert_scratch_bound(server, copy)
    return server


def assert_scratch_bound(server: Any, copy: Path) -> None:
    """Fail before any write unless the server is bound to the copy and has no backend."""
    if Path(str(server._graph_file)).resolve() != copy:
        raise RuntimeError("server graph file is not the scratch copy")
    if getattr(server._graph, "_neo4j_connector", None) is not None:
        raise RuntimeError("graph has a live backend connector")


def _disk_node_ids(copy: Path) -> set[str]:
    data = json.loads(copy.read_text(encoding="utf-8"))
    return {str(n.get("id")) for n in data.get("nodes", [])}


async def check_learn_round_trip(server: Any, copy: Path) -> dict[str, Any]:
    assert_scratch_bound(server, copy)
    if not getattr(server, "_session_started", False):
        # session gate CG-01; the preset graph means this reload cannot re-discover a file
        await server.handle_tool("graq_lifecycle", {"event": "session_start"})
        if not getattr(server, "_session_started", False):
            return _result(FAIL, step="session_start", error="session gate did not open")
        assert_scratch_bound(server, copy)
    baseline = _disk_node_ids(copy)
    tag = f"readiness-{uuid.uuid4().hex[:12]}"
    text = f"READINESS PROBE {tag}: temporary lesson, safe to delete"
    learned = json.loads(await server.handle_tool("graq_learn", {
        "mode": "knowledge", "description": text, "domain": "readiness", "tags": [tag],
    }))
    node_id = learned.get("node_id")
    if not learned.get("recorded") or not node_id:
        return _result(FAIL, step="write", reply=learned,
                       leftover_ids_in_copy=sorted(_disk_node_ids(copy) - baseline))
    on_disk = node_id in _disk_node_ids(copy)
    lessons = json.loads(await server.handle_tool(
        "graq_lessons", {"operation": tag, "severity_filter": "all"}))
    context = json.loads(await server.handle_tool("graq_context", {"task": tag}))
    # the tag is the query itself, so only the returned node id proves a read-back
    in_lessons = node_id in json.dumps(lessons)
    in_context = node_id in json.dumps(context)
    graph = server._load_graph()
    graph.nodes.pop(node_id, None)
    graph.edges = {k: e for k, e in graph.edges.items()
                   if node_id not in (e.source_id, e.target_id)}
    saved = server._save_graph(graph)
    save_status = str(getattr(getattr(saved, "status", None), "value", getattr(saved, "status", None)))
    removed_on_disk = node_id not in _disk_node_ids(copy)
    restored = _disk_node_ids(copy) == baseline
    ok = (on_disk and (in_lessons or in_context) and removed_on_disk and restored
          and bool(getattr(saved, "recorded", False)))
    return _result(
        PASS if ok else FAIL, node_id=node_id, read_back_on_disk=on_disk,
        read_back_via_lessons=in_lessons, read_back_via_context=in_context,
        save_status=save_status, removed_on_disk=removed_on_disk,
        copy_restored_to_baseline=restored,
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
        return _result(SKIPPED, provenance_root=str(root),
                       reason="no audit sessions in this graph copy")
    bad = []
    for meta in sessions:
        sid = meta.get("session_id")
        session = trail.load_session(sid) if sid else None
        if session is None or not session.verify_chain():
            bad.append(sid)
    return _result(PASS if not bad else FAIL, provenance_root=str(root),
                   sessions=len(sessions), broken=bad[:10])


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
    details["opt_out_never_imports_layer"] = _bridge_imported("off") is False
    # control run, informational: shows whether the probe can see the import at all
    details_info = {"layer_on_imports_bridge": _bridge_imported("graph")}
    return _result(PASS if all(details.values()) else FAIL, **details, **details_info)


def _bridge_imported(layer_setting: str) -> bool | None:
    """True/False if the baseline gate imports the bridge module under this setting; None on error."""
    code = (
        "import sys; import graqle.assurance.baseline; "
        "print('graqle.assurance.decision_layer.bridge' in sys.modules)"
    )
    env = {**os.environ, "GRAQLE_DAG_DECISION_LAYER": layer_setting}
    run = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, env=env, timeout=120, check=False, cwd=str(ROOT))
    if run.returncode != 0:
        return None
    return run.stdout.strip() == "True"


def run_all(config: str, graph_copy: str | None, skip_reason: bool,
            require_layer: bool, allow_skips: bool = False) -> dict[str, Any]:
    copy = resolve_scratch_copy(config, graph_copy)
    cfg_path = Path(config)
    config_text = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else None
    refuse_shared_neo4j(config_text, str(copy))
    refuse_unsafe_backend(config_text)

    checks: dict[str, dict[str, Any]] = {}
    checks["version"] = _guard(check_version)
    server_box: dict[str, Any] = {}

    def load() -> dict[str, Any]:
        server_box["server"] = _server(config, copy)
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
        checks["learn_round_trip"] = _guard(
            lambda: asyncio.run(check_learn_round_trip(server, copy)))
        if skip_reason:
            checks["reason_smoke"] = _result(SKIPPED, reason="--skip-reason")
        else:
            checks["reason_smoke"] = _guard(lambda: asyncio.run(check_reason_smoke(server)))
        checks["provenance_chain"] = _guard(lambda: check_provenance(copy.parent))
    checks["decision_layer"] = _guard(lambda: check_decision_layer(require_layer))
    failed = sorted(k for k, v in checks.items() if v["status"] == FAIL)
    skipped = sorted(k for k, v in checks.items() if v["status"] == SKIPPED)
    if failed:
        verdict = "FAIL"
    elif skipped:
        verdict = "PASS_WITH_SKIPS" if allow_skips else "FAIL_SKIPS"
    else:
        verdict = "PASS"
    return {
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "config": config, "graph_copy": str(copy), "provenance_root": str(copy.parent),
        "checks": checks, "failed": failed, "skipped": skipped, "verdict": verdict,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", required=True, help="graqle.yaml of the graph under test")
    p.add_argument("--graph-copy", required=True, help="scratch JSON copy of the graph (never the live file)")
    p.add_argument("--out", required=True, help="path of the JSON report")
    p.add_argument("--skip-reason", action="store_true", help="skip the model-backed reason smoke")
    p.add_argument("--require-layer", action="store_true", help="missing decision layer is a failure")
    p.add_argument("--allow-skips", action="store_true", help="skipped checks do not fail the run")
    args = p.parse_args(argv)

    report = run_all(args.config, args.graph_copy, args.skip_reason,
                     args.require_layer, args.allow_skips)
    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"{report['verdict']}: failed={report['failed']} skipped={report['skipped']} -> {args.out}")
    return 0 if report["verdict"] in ("PASS", "PASS_WITH_SKIPS") else 1


if __name__ == "__main__":
    sys.exit(main())
