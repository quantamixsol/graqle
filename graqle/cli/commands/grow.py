"""graq grow — incrementally update the knowledge graph.

Called automatically by the git post-commit hook. Can also be run manually.
This is the core of GraQle's promise: the graph adapts and grows with
every commit. It does an incremental scan + ingest + merge.

The grow command:
  1. Re-scans changed files (git diff of last commit, or --since/--ref)
  2. Re-ingests only the markdown KG sources that changed
  3. Merges into existing graqle.json
  4. Writes the delta (not the whole graph) to Neo4j when configured
  5. Updates metrics
  6. Scopes work to the diff range instead of the whole graph (full-graph
     timing against the real SDK graph is measured post-merge by the
     control room, per the CR-GROW-01 spec's Acceptance #5 waiver,
     EDL-006 §1 -- not asserted here as an unverified number)

Usage:
    graq grow                       # Interactive output
    graq grow --quiet               # Silent (for git hooks)
    graq grow --full                # Full rescan (not just diff)
    graq grow --since <sha>         # Diff baseline (default HEAD~1)
    graq grow --ref <ref>           # Diff target; file contents read from
                                     # this ref via `git show`, not the
                                     # working tree (default HEAD)
    graq grow --cloud-sync          # Also sync the merged graph to cloud
    graq grow --no-local-embed      # Skip the local .npz cache update
                                     # (Neo4j-backed deployments keep
                                     # vectors in Neo4j)
"""

# ── graqle:intelligence ──
# module: graqle.cli.commands.grow
# risk: LOW (impact radius: 1 modules)
# consumers: main
# dependencies: __future__, json, logging, subprocess, time +5 more
# constraints: none
# ── /graqle:intelligence ──

from __future__ import annotations

import json
import logging
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any

import typer
from rich.console import Console

console = Console()
logger = logging.getLogger("graqle.cli.grow")


class GitScanError(RuntimeError):
    """A git-diff subprocess used for incremental scanning failed.

    M-1 (orchestrator GATE_RESULT, PR #378, 2026-10-05): a git-scan failure
    must never be mistaken for "no changes" -- grow_command catches this and
    exits non-zero so a scheduled/hook grow escalates instead of silently
    reporting a successful no-op.
    """


def _get_changed_files(since: str | None = None, ref: str | None = None) -> list[str]:
    """Get files changed in the diff range ``<since>..<ref>``.

    No args (git hook default): last commit only (``HEAD~1``..``HEAD``),
    preserving the pre-CR-GROW-01 contract. ``since``/``ref`` widen the
    range so a queued grow can cover several merged commits at once.

    Raises:
        GitScanError: if the underlying ``git diff`` fails to run, times
            out, or exits non-zero. Callers must not treat this as "no
            changed files" (M-1).
    """
    base = since or "HEAD~1"
    target = ref or "HEAD"
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", base, target],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "git diff %s..%s failed to run (%s: %s)",
            base, target, type(exc).__name__, exc,
        )
        raise GitScanError(f"git diff {base}..{target} failed to run: {exc}") from exc
    if result.returncode != 0:
        logger.warning(
            "git diff %s..%s exited %d: %s",
            base, target, result.returncode, result.stderr.strip(),
        )
        raise GitScanError(
            f"git diff {base}..{target} exited {result.returncode}: {result.stderr.strip()}"
        )
    return [f for f in result.stdout.strip().split("\n") if f]


def _get_deleted_files(since: str | None = None, ref: str | None = None) -> list[str]:
    """Get files deleted (not just changed) in the diff range ``<since>..<ref>``.

    CR-GROW-01: ``_incremental_scan`` never emits a node for a deleted path
    (``_read_file_content`` returns ``None`` for it), so this separate list
    lets ``grow_command`` report which files were deleted (grow only
    adds/updates nodes and edges; it does not remove them). Same
    base/target defaulting as ``_get_changed_files``; kept as its own call
    (not a change to that function's return shape) because every existing
    caller of ``_get_changed_files`` expects a flat list of changed paths,
    deleted or not.

    Raises:
        GitScanError: same fail-closed contract as ``_get_changed_files``
            (M-1) -- a git-scan failure must never be mistaken for "no
            deleted files".
    """
    base = since or "HEAD~1"
    target = ref or "HEAD"
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", "--diff-filter=D", base, target],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "git diff --diff-filter=D %s..%s failed to run (%s: %s)",
            base, target, type(exc).__name__, exc,
        )
        raise GitScanError(
            f"git diff --diff-filter=D {base}..{target} failed to run: {exc}"
        ) from exc
    if result.returncode != 0:
        logger.warning(
            "git diff --diff-filter=D %s..%s exited %d: %s",
            base, target, result.returncode, result.stderr.strip(),
        )
        raise GitScanError(
            f"git diff --diff-filter=D {base}..{target} exited "
            f"{result.returncode}: {result.stderr.strip()}"
        )
    return [f for f in result.stdout.strip().split("\n") if f]


def _read_file_content(root: Path, rel_path: str, ref: str | None) -> str | None:
    """Read a changed file's content for scanning.

    With ``ref`` set, reads from that ref via ``git show`` instead of the
    working tree (CR-GROW-01: --ref must not depend on what's checked out).
    Returns None if the file doesn't exist there — this is how a file
    deleted within the diff range is "handled": it's skipped, not crashed.
    """
    if ref:
        try:
            result = subprocess.run(
                ["git", "show", f"{ref}:{rel_path}"],
                capture_output=True,
                text=True,
                timeout=30,  # N-3 (independent_reviewer, PR #378): match the
                              # 30s used by _get_changed_files/_get_deleted_files
                              # for the same class of git subprocess call.
                cwd=str(root),
            )
        except Exception as exc:  # noqa: BLE001
            # B-1 (independent_reviewer, PR #378): a git-show error must not
            # be conflated with "deleted at this ref" -- raise so the caller
            # escalates (same fail-closed contract as _get_changed_files),
            # instead of silently emptying this file out of the delta.
            raise GitScanError(
                f"git show {ref}:{rel_path} failed to run: {exc}"
            ) from exc
        if result.returncode == 0:
            return result.stdout
        stderr = result.stderr or ""
        if "does not exist in" in stderr:
            # Expected: the path was deleted within the diff range, or
            # never existed at this ref -- not a git-scan failure.
            return None
        # B-1: any other non-zero exit (bad ref, corrupt object, etc.) is a
        # real git-scan failure and must escalate, not look like a delete.
        raise GitScanError(
            f"git show {ref}:{rel_path} exited {result.returncode}: {stderr.strip()}"
        )
    fpath = root / rel_path
    if not fpath.exists() or not fpath.is_file():
        return None
    try:
        return fpath.read_text(errors="ignore")
    except Exception:
        return None


def _rel_posix(path: Path, root: Path) -> str:
    """Path -> forward-slash path relative to root, matching git diff output."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _flag(value: object) -> bool:
    """Coerce a possibly-unfilled Typer option to a plain bool.

    Typer fills these in when the command is invoked from the CLI, but a
    direct Python call (as the test suite does for ``grow_command``) leaves
    the ``OptionInfo`` sentinel in place. ``OptionInfo`` is truthy, so a
    naive ``bool()`` would read an unsupplied flag as enabled (CR-GROW-03:
    this previously made every direct call silently skip local embedding).
    """
    return value is True


def _incremental_scan(
    root: Path, changed_files: list[str], ref: str | None = None
) -> tuple[list[dict], list[dict]]:
    """Scan only changed source files and return new nodes + edges.

    ``ref`` (CR-GROW-01), when set, reads file contents from that ref via
    ``git show`` instead of the working tree. A file that's missing there
    (deleted within the diff range, or on disk) is skipped, not an error.
    """
    import re

    from graqle.cli.commands.init import _should_skip

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    node_ids: set[str] = set()

    py_exts = {".py"}
    js_exts = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
    source_exts = py_exts | js_exts

    for rel_path in changed_files:
        # Bug 14 fix: skip build output, node_modules, etc.
        if _should_skip(Path(rel_path)):
            continue

        fsuffix = Path(rel_path).suffix
        if fsuffix not in source_exts:
            continue

        content = _read_file_content(root, rel_path, ref)
        if content is None:
            continue  # deleted, or unreadable at this ref / on disk

        file_id = rel_path.replace("\\", "/")

        entity_type = "PythonModule" if fsuffix in py_exts else "JSModule"
        nodes.append({
            "id": file_id,
            "label": Path(rel_path).stem,
            "type": entity_type,
            "description": f"{entity_type}: {rel_path}",
        })
        node_ids.add(file_id)

        # Directory node
        parts = Path(rel_path).parts
        if len(parts) > 1:
            dir_id = "/".join(parts[:-1])
            if dir_id not in node_ids:
                nodes.append({
                    "id": dir_id,
                    "label": parts[-2],
                    "type": "Directory",
                    "description": f"Directory: {dir_id}",
                })
                node_ids.add(dir_id)
            edges.append({
                "source": dir_id,
                "target": file_id,
                "relationship": "CONTAINS",
            })

        # Parse imports + function definitions + calls (v0.12)
        try:
            if fsuffix in py_exts:
                # Imports
                for match in re.finditer(
                    r"(?:from|import)\s+([\w.]+)", content
                ):
                    module = match.group(1)
                    if "." in module:
                        target = module.replace(".", "/") + ".py"
                        edges.append({
                            "source": file_id,
                            "target": target,
                            "relationship": "IMPORTS",
                        })
                # Function definitions → DEFINES edges
                for match in re.finditer(
                    r"(?:def|class)\s+(\w+)", content
                ):
                    func_name = match.group(1)
                    func_id = f"{file_id}::{func_name}"
                    if func_id not in node_ids:
                        nodes.append({
                            "id": func_id,
                            "label": func_name,
                            "type": "Function",
                            "description": f"Function/Class {func_name} in {rel_path}",
                        })
                        node_ids.add(func_id)
                    edges.append({
                        "source": file_id,
                        "target": func_id,
                        "relationship": "DEFINES",
                    })
            elif fsuffix in js_exts:
                # Imports
                for match in re.finditer(
                    r"""(?:import|require)\s*\(?\s*['"]([./][^'"]+)['"]\s*\)?""",
                    content,
                ):
                    edges.append({
                        "source": file_id,
                        "target": match.group(1),
                        "relationship": "IMPORTS",
                    })
                # Function/component definitions → DEFINES edges
                for match in re.finditer(
                    r"(?:function|const|class)\s+(\w+)", content
                ):
                    func_name = match.group(1)
                    func_id = f"{file_id}::{func_name}"
                    if func_id not in node_ids:
                        nodes.append({
                            "id": func_id,
                            "label": func_name,
                            "type": "Function",
                            "description": f"Function/Component {func_name} in {rel_path}",
                        })
                        node_ids.add(func_id)
                    edges.append({
                        "source": file_id,
                        "target": func_id,
                        "relationship": "DEFINES",
                    })
        except Exception:
            pass

    return nodes, edges


def _resolve_backend(backend: str, config: str) -> str:
    """Resolve the effective write backend.

    'auto' derives from graqle.yaml graph.connector (neo4j -> 'neo4j', else
    'local'). An explicit value is validated. Returns 'local' or 'neo4j'.
    """
    backend = (backend or "auto").lower()
    if backend in ("local", "neo4j"):
        return backend
    if backend != "auto":
        raise typer.BadParameter(
            f"--backend must be auto|local|neo4j, got {backend!r}"
        )
    # auto: read graph.connector from config (best-effort; default local)
    try:
        from graqle.config.settings import GraqleConfig
        cfg_path = Path(config)
        if cfg_path.exists():
            cfg = GraqleConfig.from_yaml(cfg_path)
            connector = getattr(getattr(cfg, "graph", None), "connector", None)
            if connector == "neo4j":
                return "neo4j"
    except Exception as exc:  # noqa: BLE001 — config read is best-effort
        logger.info("Backend auto-resolve fell back to local (%s)", exc)
    return "local"


def _embed_local(graph_path: Path, changed_node_ids: set[str], quiet: bool) -> None:
    """Incrementally embed changed nodes into .graqle/chunk_embeddings.npz.

    Loud-on-real-error, quiet-on-expected-degradation (v0.63.0 §3.3a). Never
    blocks the grow: embedding failure logs and returns.
    """
    try:
        from graqle.activation.chunk_scorer import ChunkScorer
        from graqle.activation.embeddings import create_embedding_engine
        from graqle.config._resolver_compat import load_via_resolver_or_legacy
        from graqle.core.graph import Graqle

        graph = Graqle.from_json(str(graph_path))
        # v0.63.1 (Fix C): build the embedding engine from CONFIG so a
        # bedrock-backed project routes to Titan V2, instead of a bare
        # EmbeddingEngine() that feeds the Titan model-id to sentence-
        # transformers and fails to load.
        _cfg = load_via_resolver_or_legacy()
        scorer = ChunkScorer(embedding_engine=create_embedding_engine(_cfg))
        stats = scorer.update_cache_incremental(graph, changed_node_ids)
        if not quiet:
            console.print(
                f"[dim]Embedded {stats['reembedded_nodes']} changed node(s): "
                f"+{stats['reembedded_chunks']} chunk(s), "
                f"+{stats['reembedded_descs']} desc(s)"
                f"{' (full rebuild)' if stats.get('rebuilt_full') else ''}[/dim]"
            )
    except Exception as exc:  # noqa: BLE001
        # Loud — the user must SEE embedding failed (anti-silent-fail guard).
        logger.warning(
            "Local embedding failed (%s: %s) — graph written but new nodes "
            "are not yet queryable by semantic search. Re-run with --embed "
            "once the cause is fixed.",
            type(exc).__name__, exc,
        )
        if not quiet:
            console.print(
                f"[yellow]Embedding skipped: {type(exc).__name__}: {exc}[/yellow]"
            )


def _write_neo4j(
    new_nodes: list[dict[str, Any]],
    new_links: list[dict[str, Any]],
    new_node_ids: set[str],
    embed: bool,
    config: str,
    quiet: bool,
) -> bool:
    """Write this grow's delta (not the whole graph) to Neo4j.

    CR-GROW-01: a single-file grow used to call ``connector.save()`` with
    every merged node/edge every time, regardless of graph size (see the
    spec's Evidence section for the measured incident this traces to).
    ``save()`` MERGEs by id, so it's idempotent, but it's also O(graph) per
    grow — this now passes only ``new_nodes``/``new_links`` (this grow's added or
    updated nodes/edges), making the write O(delta). This grow only adds or
    updates nodes and edges; a file deleted in the diff range is reported
    (see ``deleted_paths`` in ``grow_command``), not removed from Neo4j —
    deletion is a separate change with its own live-DB proof.

    Graceful-but-loud: if Neo4j is unreachable the caller still writes
    graqle.json, so work is never lost. Connection-unavailable is logged
    INFO once (not WARNING-per-grow) to avoid CI noise (§3.3a).

    CR-GROW-02: chunk embedding is now content-hash-skipped and
    bounded-concurrency (``Neo4jConnector.save_chunks``); unlike the rest of
    this function, a chunk that still fails to embed after retries is
    fail-closed — see ``Returns`` below.

    Returns:
        True if one or more chunks failed to embed after retries (CR-GROW-02
        required change 2) — the caller (``grow_command``) must then exit
        non-zero and skip recording ``.graqle/grow_last``, since the grow is
        incomplete: some chunks are not queryable at their current content.
        Also True when the Neo4j connector cannot be built or
        ``connector.save`` fails (REL-088-REL B-1): the delta never reached
        Neo4j, so the grow is not complete. graqle.json is still written.
        False otherwise, including "embedding crashed outright", which
        stays graceful per CR-GROW-01.
    """
    try:
        from graqle.config.settings import GraqleConfig
        from graqle.connectors.neo4j import Neo4jConnector

        cfg_path = Path(config)
        cfg = GraqleConfig.from_yaml(cfg_path) if cfg_path.exists() else None
        graph_cfg = getattr(cfg, "graph", None) if cfg else None
        # Only pass keys that are actually set so Neo4jConnector's own
        # defaults (bolt://localhost:7687, user neo4j, db neo4j) apply when
        # config is silent. Passing None would clobber those defaults.
        conn_kwargs: dict[str, Any] = {}
        for cfg_key, arg_key in (
            ("uri", "uri"), ("username", "username"),
            ("password", "password"), ("database", "database"),
        ):
            val = getattr(graph_cfg, cfg_key, None)
            if val is not None:
                conn_kwargs[arg_key] = val
        connector = Neo4jConnector(**conn_kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.info(
            "Neo4j backend selected but connector unavailable (%s) — "
            "wrote graqle.json only; new nodes not in Neo4j until reachable.",
            exc,
        )
        return True

    # Build nodes/edges dicts keyed by id from this grow's delta only.
    nodes = {n["id"]: n for n in new_nodes if isinstance(n, dict) and "id" in n}
    edges = {
        e.get("id", f"{e['source']}->{e['target']}"): e
        for e in new_links
        if isinstance(e, dict) and e.get("source") and e.get("target")
    }
    try:
        connector.save(nodes, edges)
    except Exception as exc:  # noqa: BLE001
        logger.info(
            "Neo4j write unavailable (%s) — wrote graqle.json only.", exc
        )
        return True

    if not embed:
        return False

    try:
        embed_fn = _make_redacting_embed_fn()
        chunks_by_node = _chunks_for_nodes(nodes, new_node_ids)
        stats: dict[str, int] = {}
        written = connector.save_chunks(chunks_by_node, embed_fn=embed_fn, stats_out=stats)
        unchanged = stats.get("unchanged", 0)
        reembedded = stats.get("reembedded", 0)
        failed = stats.get("failed", 0)
        if not quiet:
            console.print(
                f"[dim]Neo4j: {written} chunk(s) — {reembedded} re-embedded, "
                f"{unchanged} unchanged, {failed} failed[/dim]"
            )
        if failed:
            logger.error(
                "grow: %d chunk(s) failed to embed after retries — not "
                "marking this grow complete.",
                failed,
            )
            return True
        return False
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Neo4j chunk embedding failed (%s: %s) — nodes/edges saved "
            "but new chunks not embedded in Neo4j.",
            type(exc).__name__, exc,
        )
        return False


def _chunks_for_nodes(
    nodes: dict[str, Any], new_node_ids: set[str]
) -> dict[str, list[dict]]:
    """Build {node_id: [chunk-dicts]} for the new nodes, for save_chunks().

    Falls back to a single description-chunk when a node has no explicit
    chunks (mirrors build_cache's desc-only path).
    """
    out: dict[str, list[dict]] = {}
    for nid in new_node_ids:
        node = nodes.get(nid)
        if node is None:
            continue
        props = node.get("properties", {}) if isinstance(node, dict) else {}
        chunks = props.get("chunks") or []
        if chunks:
            out[nid] = [c for c in chunks if isinstance(c, (dict, str))]
        else:
            desc = node.get("description", "") if isinstance(node, dict) else ""
            if desc:
                out[nid] = [{"text": desc, "type": "description"}]
    return out


def _make_redacting_embed_fn():
    """Return embed_fn(text) -> list[float] with R-SEC-1 redaction applied.

    Wraps EmbeddingEngine.embed and routes text through the same G4 gate
    used by ChunkScorer so SECRET+ content never reaches the embedding API.
    """
    from graqle.activation.chunk_scorer import ChunkScorer
    from graqle.activation.embeddings import create_embedding_engine
    from graqle.config._resolver_compat import load_via_resolver_or_legacy

    # v0.63.1 (Fix C): config-aware engine — routes to Bedrock Titan V2 when
    # the project config is bedrock-backed, instead of a bare EmbeddingEngine()
    # that mis-loads the Titan model-id via sentence-transformers.
    engine = create_embedding_engine(load_via_resolver_or_legacy())

    def embed_fn(text: str) -> list:
        redacted = ChunkScorer._redact_texts_for_embedding([text])[0]
        vec = engine.embed(redacted)
        return vec.tolist() if hasattr(vec, "tolist") else list(vec)

    return embed_fn


def _record_grow_last(root: Path, ref: str) -> None:
    """Record the grown ref's resolved SHA in .graqle/grow_last.

    M-1 (independent_reviewer, PR #378): this is not one of the spec's
    numbered Acceptance criteria -- it is required by the spec's "Required
    change" section, item 5, quoted verbatim: "`--since <sha>` (diff range)
    and `--ref <ref>` (read file contents from a ref, not the working
    tree); record the grown sha in `.graqle/grow_last` after a successful
    write; non-zero exit on a failed write." (CR-GROW-01_grow-since-sha.md
    §Required change, item 5). Best-effort bookkeeping: never fails the
    grow itself. Resolves ``ref`` to a full SHA via ``git rev-parse`` so
    the recorded value is stable even if the ref later moves.
    """
    sha = ref
    try:
        result = subprocess.run(
            ["git", "rev-parse", ref],
            capture_output=True, text=True, timeout=10, cwd=str(root),
        )
        if result.returncode == 0 and result.stdout.strip():
            sha = result.stdout.strip()
    except Exception:
        pass
    try:
        grow_dir = root / ".graqle"
        grow_dir.mkdir(parents=True, exist_ok=True)
        (grow_dir / "grow_last").write_text(sha + "\n", encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.info("Could not record .graqle/grow_last (%s)", exc)


def grow_command(
    quiet: bool = typer.Option(
        False, "--quiet", "-q", help="Suppress output (for git hooks)"
    ),
    full: bool = typer.Option(
        False, "--full", "-f", help="Full rescan instead of incremental"
    ),
    config: str = typer.Option(
        "graqle.yaml", "--config", "-c", help="Config file path"
    ),
    embed: bool = typer.Option(
        True, "--embed/--no-embed",
        help="Embed new chunks so they're queryable by reasoning (default: on). "
             "Incremental — only changed nodes are re-embedded.",
    ),
    no_local_embed: bool = typer.Option(
        False, "--no-local-embed",
        help="Skip the local .graqle/chunk_embeddings.npz update entirely "
             "(for Neo4j-backed deployments that keep vectors in Neo4j via "
             "--backend neo4j, where a local cache is redundant). Does not "
             "affect Neo4j chunk embedding, which --embed/--no-embed controls.",
    ),
    since: str | None = typer.Option(
        None, "--since",
        help="Diff baseline SHA/ref for the incremental scan (default: HEAD~1). "
             "Combine with --ref to grow over a range of merged commits.",
    ),
    ref: str | None = typer.Option(
        None, "--ref",
        help="Diff target ref (default: HEAD). File contents for code "
             "scanning are read from this ref via `git show`, not the "
             "working tree, so it works while a different branch is "
             "checked out.",
    ),
    cloud_sync: bool = typer.Option(
        False, "--cloud-sync",
        help="Sync the merged graph to GraQle cloud after this grow "
             "(default: off — grow no longer syncs implicitly).",
    ),
    backend: str = typer.Option(
        "auto", "--backend",
        help="Where to write the graph: auto (from graqle.yaml graph.connector) "
             "| local (graqle.json) | neo4j",
    ),
) -> None:
    """Incrementally update the knowledge graph.

    Called automatically by the git post-commit hook. Scans changed files,
    re-ingests markdown KG sources, merges into graqle.json, embeds the new
    chunks, and writes to the configured backend (local JSON or Neo4j).

    \b
    Auto (git hook):
        graq grow --quiet

    \b
    Manual full rescan:
        graq grow --full

    \b
    Queued grow over several merged commits:
        graq grow --since abc123 --ref HEAD

    \b
    Skip embedding (legacy v0.62.x behaviour):
        graq grow --no-embed

    \b
    Neo4j-backed deployment, skip the local .npz cache entirely:
        graq grow --backend neo4j --no-local-embed

    \b
    Force a specific backend:
        graq grow --backend neo4j

    \b
    Sync to GraQle cloud after this grow:
        graq grow --cloud-sync
    """
    if full and (since or ref):
        raise typer.BadParameter("--full cannot be combined with --since/--ref")

    # CR-GROW-03: grow_command is also called directly (every existing test
    # in this module does so), which does not go through Typer/Click -- the
    # unfilled typer.Option(False, ...) default then arrives as the
    # (truthy) OptionInfo sentinel, which would wrongly select
    # --no-local-embed and silently skip local embedding on every such call.
    no_local_embed = _flag(no_local_embed)

    root = Path(".").resolve()
    start = time.perf_counter()

    graph_path = root / "graqle.json"
    if not graph_path.exists():
        if not quiet:
            console.print("[yellow]No graqle.json found. Run 'graq init' first.[/yellow]")
        return

    # Load existing graph
    try:
        existing = json.loads(graph_path.read_text(encoding="utf-8"))
    except Exception:
        if not quiet:
            console.print("[red]Failed to read graqle.json[/red]")
        return

    new_nodes: list[dict[str, Any]] = []
    new_links: list[dict[str, Any]] = []
    changed_paths: list[str] = []

    # ── Code scan (incremental or full) ──────────────────────────
    if full:
        # Full rescan
        try:
            from graqle.cli.commands.init import scan_repository
            graph_data = scan_repository(root)
            new_nodes.extend(graph_data.get("nodes", []))
            new_links.extend(graph_data.get("links", []))
        except Exception as e:
            if not quiet:
                console.print(f"[yellow]Full scan failed: {e}[/yellow]")
    else:
        # Incremental: only files changed in [since, ref] (default: last commit)
        try:
            changed_paths = _get_changed_files(since=since, ref=ref)
        except GitScanError as exc:
            # M-1 (orchestrator GATE_RESULT, PR #378): a git-scan failure
            # must not be swallowed into the "no changes detected" exit-0
            # path below -- a scheduled/hook grow needs to escalate instead
            # of silently reporting a successful no-op.
            if not quiet:
                console.print(f"[red]Incremental scan aborted: {exc}[/red]")
            logger.error("grow aborted: git scan failed: %s", exc)
            raise typer.Exit(1) from exc
        if changed_paths:
            try:
                inc_nodes, inc_edges = _incremental_scan(root, changed_paths, ref=ref)
            except GitScanError as exc:
                # B-1 (independent_reviewer, PR #378): _read_file_content's
                # --ref branch now raises on a real git-show failure instead
                # of returning None -- same fail-closed contract and exit
                # path as the _get_changed_files/_get_deleted_files calls
                # above (M-1).
                if not quiet:
                    console.print(f"[red]Incremental scan aborted: {exc}[/red]")
                logger.error("grow aborted: git scan failed: %s", exc)
                raise typer.Exit(1) from exc
            new_nodes.extend(inc_nodes)
            new_links.extend(inc_edges)

    deleted_paths: list[str] = []
    if not full:
        # CR-GROW-01: a file deleted in the diff range never produces a
        # node from _incremental_scan above, so it simply vanishes from
        # new_nodes/new_links. This grow only adds/updates nodes and edges
        # (owner decision, PR #378) -- deleted_paths is used only to report
        # the deletion to the user, not to remove the stale Neo4j node.
        try:
            deleted_paths = _get_deleted_files(since=since, ref=ref)
        except GitScanError as exc:
            # M-1: same fail-closed contract as the _get_changed_files call
            # above.
            if not quiet:
                console.print(f"[red]Incremental scan aborted: {exc}[/red]")
            logger.error("grow aborted: git scan failed: %s", exc)
            raise typer.Exit(1) from exc

    # ── Knowledge ingestion (incremental: only changed KG sources) ─
    try:
        from graqle.cli.commands.ingest import (
            _discover_sources_auto,
            _discover_sources_from_config,
        )
        from graqle.ontology.markdown_parser import parse_and_infer

        config_path_obj = Path(config)
        kg_sources = _discover_sources_from_config(config_path_obj)
        if not kg_sources:
            kg_sources = _discover_sources_auto(root)

        if not full:
            # CR-GROW-01 root cause 2: re-parsing every KG source on every
            # grow makes new_node_ids (and so Neo4j writes + re-embedding)
            # O(all KG entities) instead of O(delta). Only sources that
            # actually changed in this diff range are re-parsed.
            changed_set = {p.replace("\\", "/") for p in changed_paths}
            kg_sources = [
                s for s in kg_sources
                if _rel_posix(s, root) in changed_set
            ]

        if kg_sources:
            entities, edges_list = parse_and_infer(kg_sources)
            for e in entities:
                new_nodes.append(e.to_node_dict())
            for edge in edges_list:
                new_links.append({
                    "source": edge.source_id,
                    "target": edge.target_id,
                    "relationship": edge.relationship,
                    "confidence": edge.confidence,
                    "source_file": edge.source_file,
                })
    except Exception:
        pass  # Ingestion is best-effort

    # ── Merge ────────────────────────────────────────────────────
    if not new_nodes and not new_links and not deleted_paths:
        if not quiet:
            console.print("[dim]No changes detected — graph unchanged.[/dim]")
        return

    from graqle.cli.commands.ingest import _merge_graphs
    merged = _merge_graphs(existing, new_nodes, new_links)
    stats = merged.pop("_merge_stats", {})

    # Write (atomic: temp file + rename to prevent data loss on MemoryError).
    # The graqle.json serialization is byte-for-byte unchanged from v0.62.x
    # (EG_15 guard) — embedding + Neo4j writes are sidecar/separate-store only.
    from graqle.core.graph import _write_with_lock
    content = json.dumps(merged, indent=2, default=str, ensure_ascii=False)
    try:
        _write_with_lock(str(graph_path), content)
    except Exception as exc:
        # M-1 / CR-GROW-01 spec "Required change" item 5: a failed write
        # must not exit 0 — the scheduled grow needs to know this run did
        # NOT land.
        if not quiet:
            console.print(f"[red]Failed to write graqle.json: {exc}[/red]")
        raise typer.Exit(1) from exc

    # v0.63.0: embed new chunks + write configured backend so new code is
    # actually queryable by reasoning (the end-to-end auto-grow fix).
    # CR-GROW-01: both are now delta-scoped — new_node_ids only contains
    # ids from THIS grow's new_nodes (the changed files / changed KG
    # sources above), not the whole merged graph.
    new_node_ids = {n["id"] for n in new_nodes if isinstance(n, dict) and "id" in n}
    if deleted_paths and not quiet:
        # Grow only adds/updates nodes and edges (owner decision, PR #378):
        # a file deleted in the diff range is reported here, not removed
        # from Neo4j -- deletion is a separate change with its own live-DB
        # proof.
        console.print(
            f"[dim]{len(deleted_paths)} file(s) deleted in this range "
            f"(not removed from the graph): {', '.join(deleted_paths)}[/dim]"
        )
    resolved_backend = _resolve_backend(backend, config)
    neo4j_chunk_embed_failed = False
    if resolved_backend == "neo4j":
        neo4j_chunk_embed_failed = bool(_write_neo4j(
            new_nodes, new_links, new_node_ids, embed=embed, config=config,
            quiet=quiet,
        ))
    if embed and new_node_ids and not no_local_embed:
        _embed_local(graph_path, new_node_ids, quiet=quiet)
    elif not quiet:
        # CR-GROW-03 requirement 3: the summary always states what happened
        # to local embedding, not just silently nothing.
        if no_local_embed:
            reason = "--no-local-embed"
        elif not embed:
            reason = "--no-embed"
        else:
            reason = "no changed nodes"
        console.print(f"[dim]Local embedding: skipped ({reason})[/dim]")

    if neo4j_chunk_embed_failed:
        # CR-GROW-02 Required change 2: a chunk that still fails to embed
        # after retries must not be silently treated as "grown" -- the grow
        # exits non-zero and .graqle/grow_last is not recorded, so a
        # scheduled/hook grow escalates instead of reporting false success.
        if not quiet:
            console.print(
                "[red]Neo4j write or chunk embedding failed — grow not "
                "marked complete.[/red]"
            )
        logger.error("grow aborted: Neo4j write or chunk embedding failure")
        raise typer.Exit(1)

    _record_grow_last(root, ref or "HEAD")

    elapsed = time.perf_counter() - start

    # ── Update metrics ───────────────────────────────────────────
    try:
        from graqle.metrics.engine import MetricsEngine
        metrics = MetricsEngine(root / ".graqle")
        metrics.load()
        type_counts = Counter(n.get("type", "") for n in merged.get("nodes", []))
        metrics.graph_stats_current = {
            "nodes": len(merged.get("nodes", [])),
            "edges": len(merged.get("links", [])),
            "node_types": dict(type_counts.most_common()),
        }
        metrics.save()
    except Exception:
        pass

    if not quiet:
        added = stats.get("nodes_added", 0)
        updated = stats.get("nodes_updated", 0)
        edges_added = stats.get("edges_added", 0)
        total = len(merged.get("nodes", []))
        console.print(
            f"[green]Graph updated[/green] in {elapsed:.1f}s: "
            f"+{added} nodes, ~{updated} updated, +{edges_added} edges "
            f"({total} total)"
        )

    # CR-GROW-01 requirement 4: cloud sync is opt-in. It used to run on
    # every grow unconditionally — an unasked-for write to an external
    # store on every commit.
    if cloud_sync:
        try:
            from graqle.cli.commands.cloud import auto_cloud_sync
            auto_cloud_sync(root, quiet=quiet, graph_json=merged)
        except Exception:
            pass  # Cloud sync is non-blocking
