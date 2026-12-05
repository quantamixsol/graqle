"""REL-088-REL B-3: flag-off golden output, run unchanged against two trees.

Usage (once per tree, with that tree first on PYTHONPATH):

    PYTHONPATH=<tree> python scripts/rel_088_flag_off_golden.py

Prints one canonical JSON document and its sha256. Only code paths touched by
the 0.88 train are exercised, with no flag-specific arguments (so the same
script runs on 0.87.1, where the lazy settings do not exist). Equal digests on
both trees mean the flag-off output is byte-identical for these inputs.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import graqle
from graqle.connectors.neo4j import Neo4jConnector
from graqle.core.node import CogniNode
from graqle.workflow.seed import to_runner_graph_dict


def _record(data: dict) -> MagicMock:
    rec = MagicMock()
    rec.__getitem__ = lambda s, k, d=data: d[k]
    rec.get = lambda k, default=None, d=data: d.get(k, default)
    return rec


def _connector_load() -> tuple[dict, dict]:
    node_rows = [
        {
            "id": "n1", "label": "Auth", "type": "SERVICE",
            "description": "Auth service",
            "properties": {
                "region": "eu", "embedding": [0.1] * 8,
                "chunks": [{"text": "legacy", "type": "text"}],
                "type": "dup", "id": "dup",
            },
        },
        {
            "id": "n2", "label": "Db", "type": "STORE",
            "description": "Db",
            "properties": {"tier": 1},
        },
    ]
    edge_rows = [
        {"id": "e1", "source": "n1", "target": "n2",
         "relationship": "USES", "properties": {"weight": 2}},
    ]
    session = MagicMock()
    session.__enter__ = lambda s: s
    session.__exit__ = lambda s, *a: False
    session.run.side_effect = [
        [_record(r) for r in node_rows], [_record(r) for r in edge_rows],
    ]
    driver = MagicMock()
    driver.session.return_value = session
    connector = Neo4jConnector()
    connector._driver = driver
    return connector.load()


class _StubGraph:
    def __init__(self, nodes: dict, edges: dict) -> None:
        self.nodes = {
            nid: CogniNode(
                id=nid, label=n["label"], entity_type=n["type"],
                description=n["description"], properties=n["properties"],
            )
            for nid, n in nodes.items()
        }
        self.edges = {}


def _incremental_scan_output() -> dict:
    from graqle.cli.commands.grow import _incremental_scan

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "pkg").mkdir()
        (root / "pkg" / "a.py").write_text(
            "from pkg.b import thing\n\ndef foo():\n    pass\n\nclass Bar:\n    pass\n",
            encoding="utf-8",
        )
        nodes, edges = _incremental_scan(root, ["pkg/a.py"])
    return {"nodes": nodes, "edges": edges}


def main() -> int:
    nodes, edges = _connector_load()
    out = {
        "connector_load": {"nodes": nodes, "edges": edges},
        "to_runner_graph_dict": to_runner_graph_dict(_StubGraph(nodes, edges)),
        "incremental_scan": _incremental_scan_output(),
    }
    text = json.dumps(out, sort_keys=True, indent=2, default=str)
    print(text)
    print("sha256:", hashlib.sha256(text.encode("utf-8")).hexdigest())
    print("graqle_module:", Path(graqle.__file__).resolve().parent, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
