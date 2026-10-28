"""CR-DOG-04 — peak-RSS measurement harness (the AC-2/AC-3 producing artefact).

Run as its own interpreter (NOT under pytest, which already has other
imports resident) so each stage's private-bytes delta reflects only what
that stage actually added. Prints one ``key=value`` line per checkpoint;
paste the full stdout verbatim in the PR as the AC-2 evidence, or commit
it as a results file (see cr_dog_04_measure_memory.*.output.txt next to
this script).

Reads the SDK's own ``graqle.yaml`` (same file ``graq mcp serve`` loads) so
stage2 measures a real Neo4j-backed boot with the project's actual node/
chunk volume. ``from_neo4j`` is a strict read (T01, v0.51.6) -- this script
never writes to the graph.

Usage:
    python scripts/cr_dog_04_measure_memory.py                # baseline (lazy_chunks=False, current default)
    python scripts/cr_dog_04_measure_memory.py --lazy-chunks   # AC-3 evidence: with the fix's flag turned on
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path


def _private_bytes_mb() -> float:
    """Current process private-bytes RSS in MB via GetProcessMemoryInfo.

    No psutil dependency -- this script must run in a bare interpreter
    before anything else (including psutil) is imported.
    """
    if sys.platform != "win32":
        # CR-DOG-05: Linux builders -- current resident set size from
        # /proc/self/status (VmRSS), same MB unit as the Windows path.
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
        raise OSError("VmRSS not found in /proc/self/status")

    import ctypes.wintypes as wintypes

    class _ProcessMemoryCountersEx(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    # ctypes defaults restype to c_int, which truncates the 64-bit process
    # HANDLE on 64-bit Python and makes GetProcessMemoryInfo fail -- both
    # must be declared explicitly.
    ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_ProcessMemoryCountersEx),
        wintypes.DWORD,
    ]
    ctypes.windll.psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    counters = _ProcessMemoryCountersEx()
    counters.cb = ctypes.sizeof(_ProcessMemoryCountersEx)
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    ok = ctypes.windll.psapi.GetProcessMemoryInfo(
        handle, ctypes.byref(counters), counters.cb
    )
    if not ok:
        raise OSError(f"GetProcessMemoryInfo failed: {ctypes.GetLastError()}")
    return counters.PrivateUsage / (1024 * 1024)


def _peak_rss_mb() -> float | None:
    """Peak resident set size in MB (Linux VmHWM); None where unavailable.

    CR-DOG-05: AC-1 is a PEAK criterion; the per-stage figures above are the
    current size at that stage.
    """
    if sys.platform == "win32":
        return None
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1]) / 1024
    return None


def main() -> None:
    lazy_topology = "--lazy-topology" in sys.argv[1:]
    # --lazy-topology (CR-DOG-05) is measured on top of --lazy-chunks.
    lazy_chunks = "--lazy-chunks" in sys.argv[1:] or lazy_topology

    stage0 = _private_bytes_mb()
    print(f"stage0_interpreter_boot: private_mb={stage0:.1f}")
    print(f"lazy_chunks={lazy_chunks}")
    print(f"lazy_topology={lazy_topology}")

    # `python scripts/foo.py` puts scripts/ (not the project root) on
    # sys.path[0], so the in-source graqle/ package would otherwise only
    # be importable via a pip install. Add the root explicitly.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

    import graqle  # noqa: F401
    from graqle.config.settings import GraqleConfig
    from graqle.core.graph import Graqle

    stage1 = _private_bytes_mb()
    print(
        f"stage1_after_import_graqle: private_mb={stage1:.1f} "
        f"delta_mb={stage1 - stage0:.1f}"
    )
    print(f"torch_in_sys_modules_after_import={'torch' in sys.modules}")
    print(
        "sentence_transformers_in_sys_modules_after_import="
        f"{'sentence_transformers' in sys.modules}"
    )

    yaml_path = Path(__file__).resolve().parent.parent / "graqle.yaml"
    cfg = GraqleConfig.from_yaml(yaml_path)
    graph_cfg = cfg.graph
    graph_cfg.lazy_chunks = lazy_chunks
    graph_cfg.lazy_topology = lazy_topology

    graph = Graqle.from_neo4j(
        uri=graph_cfg.uri,
        username=graph_cfg.username,
        password=graph_cfg.password,
        database=graph_cfg.database,
        config=cfg,
    )

    stage2 = _private_bytes_mb()
    nodes_with_chunks = sum(1 for n in graph.nodes.values() if n.properties.get("chunks"))
    total_chunk_chars = sum(
        len(c.get("text", ""))
        for n in graph.nodes.values()
        for c in (n.properties.get("chunks") or [])
    )
    print(
        "stage2_after_from_neo4j: "
        f"private_mb={stage2:.1f} delta_mb={stage2 - stage1:.1f}"
    )
    peak = _peak_rss_mb()
    print(f"peak_rss_mb_after_from_neo4j={'unavailable' if peak is None else f'{peak:.1f}'}")
    print(f"nodes={len(graph.nodes)} edges={len(graph.edges)}")
    print(
        "nodes_with_embedding_resident_in_memory="
        f"{sum(1 for n in graph.nodes.values() if n.properties.get('embedding') is not None)}"
    )
    print(
        f"nodes_with_chunks_resident_in_memory={nodes_with_chunks} "
        f"total_chunk_text_chars_resident_in_memory={total_chunk_chars}"
    )

    # CR-DOG-04 PR #389 round-7 (gate response): queries Neo4j directly for
    # the legacy raw `embedding` node property, independent of whether
    # Neo4jConnector.load() currently strips it from `properties(n)`
    # (round-6, B-1). This makes the 64,711/77,270-node diagnostic figure a
    # committed, reproducible artefact of this harness instead of a
    # hand-run, uncommitted one-off script -- the property's actual count
    # on this graph is unaffected by the Python-side strip, only its
    # residency in `graph.nodes[...].properties` is.
    driver = graph._neo4j_connector._get_driver()
    with driver.session(database=graph_cfg.database) as session:
        count_result = session.run(
            "MATCH (n:CogniNode) WHERE n.embedding IS NOT NULL RETURN count(n) AS cnt"
        ).single()
        # count(n) is an aggregate, so Neo4j always returns exactly one row
        # (cnt=0 on zero matches) -- `.single()` cannot be None here. Guarded
        # anyway since this is the only place in the script that indexes a
        # `.single()` result without already checking it for None (graq_review
        # round-7 finding).
        legacy_embedding_count = count_result["cnt"] if count_result else 0
        sample = session.run(
            "MATCH (n:CogniNode) WHERE n.embedding IS NOT NULL "
            "RETURN n.embedding AS emb LIMIT 1"
        ).single()
        legacy_embedding_dims = len(sample["emb"]) if sample and sample["emb"] else 0
    print(
        f"nodes_with_legacy_embedding_property_in_neo4j={legacy_embedding_count} "
        f"legacy_embedding_dims={legacy_embedding_dims} "
        "resident_float_count_if_loaded_into_properties="
        f"{legacy_embedding_count * legacy_embedding_dims}"
    )

    # CR-DOG-05: AC-1 is a PEAK criterion that must hold across a representative
    # runner build (what graq_context / graq_reason do on their first call), not
    # only right after from_neo4j. With lazy_topology the build restores the
    # embeddings transiently into the runner payload, so this is where the
    # saving could be lost; the figure is measured, not assumed.
    from graqle.workflow.seed import to_runner_graph_dict

    runner_dict = to_runner_graph_dict(graph)
    stage_runner = _private_bytes_mb()
    print(
        "stage_after_runner_build: "
        f"private_mb={stage_runner:.1f} delta_mb={stage_runner - stage2:.1f}"
    )
    peak_runner = _peak_rss_mb()
    print(
        "peak_rss_mb_after_runner_build="
        f"{'unavailable' if peak_runner is None else f'{peak_runner:.1f}'}"
    )
    print(f"runner_dict_nodes={len(runner_dict['nodes'])}")
    del runner_dict

    if lazy_chunks:
        # AC-3 target check: with the fix's flag on, the eager chunk load
        # (the dominant cost measured in the baseline run) is skipped, so
        # this is the figure the <=4GB target is evaluated against.
        # CR-DOG-05: evaluated on the PEAK after the runner build; fails closed
        # (False) where no peak figure is available.
        print(f"ac3_target_4096mb_met={peak_runner is not None and peak_runner <= 4096.0}")
    else:
        graph._get_embedding_engine("transformers")

        stage3 = _private_bytes_mb()
        print(
            "stage3_after_forced_sentence_transformers_fallback: "
            f"private_mb={stage3:.1f} delta_mb={stage3 - stage2:.1f}"
        )
        print(f"torch_in_sys_modules_after_fallback={'torch' in sys.modules}")
        print(
            "sentence_transformers_in_sys_modules_after_fallback="
            f"{'sentence_transformers' in sys.modules}"
        )


if __name__ == "__main__":
    main()
