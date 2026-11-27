"""Tests for CR-GROW-01: incremental `graq grow` via --since/--ref.

Covers the acceptance criteria from
C:/Users/haris/Research/.gsm/external/DAG-2026/CR-GROW-01_grow-since-sha.md:
  AC1 - a one-file change writes only that file's nodes/edges to Neo4j.
  AC2 - unchanged markdown KG sources are not parsed/re-embedded.
  AC3 - --since over 3 commits scans all three; --ref works across a
        checked-out branch; a deleted file in range doesn't crash.
  AC4 - no cloud sync without --cloud-sync.
"""

# ── graqle:intelligence ──
# module: tests.test_cli.test_grow_incremental
# risk: LOW (impact radius: 0 modules)
# dependencies: json, pytest, subprocess, typer, grow
# constraints: none
# ── /graqle:intelligence ──

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import typer

from graqle.cli.commands import grow as grow_mod


def _seed_graph_json(tmp_path: Path) -> Path:
    gj = tmp_path / "graqle.json"
    gj.write_text(json.dumps({
        "directed": True, "multigraph": False, "graph": {},
        "nodes": [{"id": "old.py", "label": "old", "type": "PythonModule",
                   "description": "old module"}],
        "links": [],
    }), encoding="utf-8")
    return gj


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True,
    )


def _init_repo(tmp_path: Path) -> Path:
    # M-2 (independent_reviewer, PR #378): force the initial branch name so
    # tests that pass a literal "master" ref (e.g. test_AC3_ref_reads_from_
    # named_ref_not_working_tree) don't depend on the host's
    # init.defaultBranch config (which is "main" on many hosts/CI).
    _git(["init", "-q", "-b", "master"], tmp_path)
    _git(["config", "user.email", "t@example.com"], tmp_path)
    _git(["config", "user.name", "Test"], tmp_path)
    return tmp_path


# ───────────────────── AC1: Neo4j write scoped to delta ─────────────────
class TestNeo4jDeltaWrite:
    def test_AC1_save_receives_only_delta_nodes_and_edges(self, monkeypatch):
        calls: list[tuple[dict, dict]] = []

        class _FakeConnector:
            def __init__(self, **kwargs):
                pass

            def save(self, nodes, edges):
                calls.append((dict(nodes), dict(edges)))

            def save_chunks(self, chunks_by_node, embed_fn=None):
                return 0

        monkeypatch.setattr("graqle.connectors.neo4j.Neo4jConnector", _FakeConnector)

        new_nodes = [
            {"id": "changed.py", "label": "changed", "type": "PythonModule",
             "description": "changed module"},
        ]
        new_links = [
            {"source": "dirx", "target": "changed.py", "relationship": "CONTAINS"},
        ]
        grow_mod._write_neo4j(
            new_nodes, new_links, {"changed.py"},
            embed=False, config="graqle.yaml", quiet=True,
        )

        assert len(calls) == 1
        nodes, edges = calls[0]
        assert set(nodes.keys()) == {"changed.py"}
        assert len(edges) == 1

    def test_AC1_e2e_one_file_git_change_scopes_connector_delta(
        self, monkeypatch, tmp_path
    ):
        """M-2 (independent_reviewer, PR #378): drive grow_command end to
        end from a real one-file git commit (real _get_changed_files, real
        _incremental_scan, real _write_neo4j) -- only the Neo4jConnector
        class is faked -- and assert the connector received only that
        file's nodes/edges, not simulated via monkeypatched scan helpers.
        """
        repo = _init_repo(tmp_path)
        monkeypatch.chdir(repo)
        _seed_graph_json(repo)

        (repo / "base.py").write_text("base = 1\n", encoding="utf-8")
        _git(["add", "base.py"], repo)
        _git(["commit", "-q", "-m", "base"], repo)

        (repo / "changed.py").write_text(
            "def foo():\n    pass\n", encoding="utf-8",
        )
        _git(["add", "changed.py"], repo)
        _git(["commit", "-q", "-m", "add changed"], repo)

        calls: list[tuple[dict, dict]] = []

        class _FakeConnector:
            def __init__(self, **kwargs):
                pass

            def save(self, nodes, edges):
                calls.append((dict(nodes), dict(edges)))

            def save_chunks(self, chunks_by_node, embed_fn=None):
                return 0

        monkeypatch.setattr("graqle.connectors.neo4j.Neo4jConnector", _FakeConnector)

        grow_mod.grow_command(
            quiet=True, full=False, config="graqle.yaml", embed=False,
            backend="neo4j", since=None, ref=None, cloud_sync=False,
        )

        assert len(calls) == 1, "expected exactly one Neo4j save() for this grow"
        nodes, edges = calls[0]
        assert set(nodes.keys()) == {"changed.py", "changed.py::foo"}, (
            f"expected only changed.py's file+function nodes, got {set(nodes.keys())}"
        )
        assert "base.py" not in nodes, "base.py was not in this commit's diff"
        assert len(edges) == 1




# ───────────────── AC2: unchanged KG sources not re-parsed ──────────────
class TestIncrementalKgIngestion:
    def test_AC2_unchanged_markdown_source_not_parsed(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        (tmp_path / "a.md").write_text("# A\n", encoding="utf-8")
        (tmp_path / "b.md").write_text("# B\n", encoding="utf-8")
        (tmp_path / "graqle.yaml").write_text(
            "departments:\n  - a.md\n  - b.md\n", encoding="utf-8",
        )

        # Only a.md changed in this diff range; b.md is untouched.
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                            lambda since=None, ref=None: ["a.md"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                            lambda since=None, ref=None: [])
        monkeypatch.setattr(grow_mod, "_incremental_scan",
                            lambda root, changed, ref=None: ([], []))

        seen_sources: list = []

        class _FakeEntity:
            """Stand-in with just enough shape for grow_command's
            ``e.to_node_dict()`` call -- id derived from the source name so
            the embed-side assertion below can tell a.md's entity apart
            from a (never-produced) b.md one."""

            def __init__(self, source):
                self._stem = Path(source).stem

            def to_node_dict(self):
                return {
                    "id": f"{self._stem}::entity", "label": self._stem,
                    "type": "Concept", "description": f"entity from {self._stem}",
                }

        def fake_parse_and_infer(sources, verbose=False):
            seen_sources.extend(sources)
            return [_FakeEntity(s) for s in sources], []

        monkeypatch.setattr(
            "graqle.ontology.markdown_parser.parse_and_infer", fake_parse_and_infer,
        )

        # AC2's second half ("not re-embedded"): capture exactly which node
        # ids _embed_local is asked to (re-)embed.
        embed_calls: list[set] = []
        monkeypatch.setattr(
            grow_mod, "_embed_local",
            lambda graph_path, changed_node_ids, quiet: embed_calls.append(
                set(changed_node_ids)
            ),
        )

        grow_mod.grow_command(
            quiet=True, full=False, config="graqle.yaml", embed=True, backend="local",
            since=None, ref=None, cloud_sync=False,
        )

        seen_names = {Path(s).name for s in seen_sources}
        assert seen_names == {"a.md"}, (
            f"expected only the changed source to be parsed, got {seen_names}"
        )

        assert len(embed_calls) == 1, "expected exactly one _embed_local call"
        embedded_ids = embed_calls[0]
        assert "a::entity" in embedded_ids, (
            f"a.md's entity must be (re-)embedded, got {embedded_ids}"
        )
        assert not any(nid.startswith("b::") for nid in embedded_ids), (
            f"b.md's entity must NOT be re-embedded (unchanged source), got {embedded_ids}"
        )


# ────────────── AC3: --since/--ref diff range + deleted-file handling ───
class TestSinceRefDiffRange:
    def test_AC3_since_spans_three_commits(self, monkeypatch, tmp_path):
        repo = _init_repo(tmp_path)
        monkeypatch.chdir(repo)  # _get_changed_files runs git against the CWD
        (repo / "base.py").write_text("base = 1\n", encoding="utf-8")
        _git(["add", "base.py"], repo)
        _git(["commit", "-q", "-m", "base"], repo)
        sha_base = _git(["rev-parse", "HEAD"], repo).stdout.strip()

        for name in ("a.py", "b.py", "c.py"):
            (repo / name).write_text(f"{name} = 1\n", encoding="utf-8")
            _git(["add", name], repo)
            _git(["commit", "-q", "-m", f"add {name}"], repo)

        changed = grow_mod._get_changed_files(since=sha_base, ref="HEAD")
        assert set(changed) == {"a.py", "b.py", "c.py"}

    def test_AC3_deleted_file_in_range_is_handled(self, monkeypatch, tmp_path):
        repo = _init_repo(tmp_path)
        monkeypatch.chdir(repo)  # _get_changed_files runs git against the CWD
        (repo / "d.py").write_text("d = 1\n", encoding="utf-8")
        _git(["add", "d.py"], repo)
        _git(["commit", "-q", "-m", "add d"], repo)
        sha_before_delete = _git(["rev-parse", "HEAD"], repo).stdout.strip()

        (repo / "d.py").unlink()
        _git(["add", "-A"], repo)
        _git(["commit", "-q", "-m", "delete d"], repo)

        changed = grow_mod._get_changed_files(since=sha_before_delete, ref="HEAD")
        assert "d.py" in changed  # git still reports the delete in the range

        # Must not raise, and the deleted file must not produce a node.
        nodes, _edges = grow_mod._incremental_scan(repo, changed, ref="HEAD")
        assert all(n["id"] != "d.py" for n in nodes)

    def test_AC3_ref_reads_from_named_ref_not_working_tree(self, tmp_path):
        repo = _init_repo(tmp_path)
        (repo / "m.py").write_text("on_master = 1\n", encoding="utf-8")
        _git(["add", "m.py"], repo)
        _git(["commit", "-q", "-m", "m1"], repo)
        _git(["branch", "feature"], repo)
        _git(["checkout", "-q", "feature"], repo)
        # Uncommitted change on the checked-out branch's working tree —
        # --ref master must NOT see this.
        (repo / "m.py").write_text("on_feature = 1\n", encoding="utf-8")

        content = grow_mod._read_file_content(repo, "m.py", "master")
        assert content == "on_master = 1\n"


# ───────────── Required change 1 ("plus deletes"): deleted-file detection ─
class TestDeletedFilesDetection:
    def test_deleted_file_is_reported(self, monkeypatch, tmp_path):
        repo = _init_repo(tmp_path)
        monkeypatch.chdir(repo)
        (repo / "keep.py").write_text("keep = 1\n", encoding="utf-8")
        (repo / "gone.py").write_text("gone = 1\n", encoding="utf-8")
        _git(["add", "keep.py", "gone.py"], repo)
        _git(["commit", "-q", "-m", "add both"], repo)
        sha_before = _git(["rev-parse", "HEAD"], repo).stdout.strip()

        (repo / "gone.py").unlink()
        _git(["add", "-A"], repo)
        _git(["commit", "-q", "-m", "delete gone"], repo)

        deleted = grow_mod._get_deleted_files(since=sha_before, ref="HEAD")
        assert deleted == ["gone.py"]

    def test_modified_file_is_not_reported_as_deleted(self, monkeypatch, tmp_path):
        repo = _init_repo(tmp_path)
        monkeypatch.chdir(repo)
        (repo / "edit.py").write_text("edit = 1\n", encoding="utf-8")
        _git(["add", "edit.py"], repo)
        _git(["commit", "-q", "-m", "add"], repo)
        sha_before = _git(["rev-parse", "HEAD"], repo).stdout.strip()

        (repo / "edit.py").write_text("edit = 2\n", encoding="utf-8")
        _git(["add", "edit.py"], repo)
        _git(["commit", "-q", "-m", "modify"], repo)

        assert grow_mod._get_deleted_files(since=sha_before, ref="HEAD") == []
        assert grow_mod._get_changed_files(since=sha_before, ref="HEAD") == ["edit.py"]

    def test_delete_only_grow_still_reaches_neo4j_write(self, monkeypatch, tmp_path):
        """A delete-only diff range must not hit the early 'no changes' return."""
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                             lambda since=None, ref=None: ["gone.py"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                             lambda since=None, ref=None: ["gone.py"])
        monkeypatch.setattr(grow_mod, "_incremental_scan",
                             lambda root, changed, ref=None: ([], []))

        write_calls: list[dict] = []
        monkeypatch.setattr(
            grow_mod, "_write_neo4j",
            lambda *a, **k: write_calls.append(k),
        )

        grow_mod.grow_command(
            quiet=True, full=False, config="graqle.yaml", embed=False, backend="neo4j",
            since=None, ref=None, cloud_sync=False,
        )

        assert len(write_calls) == 1


# ──────────────────────── AC4: --cloud-sync gate ─────────────────────────
# Calls grow_command directly (not via CliRunner/the `graq` app): the real
# app wires in every CLI subcommand including some with heavier optional
# deps, which is unrelated to grow's own behaviour under test here. Typer
# resolves --cloud-sync's default (False) before grow_command ever runs,
# so passing it explicitly is equivalent to the real CLI default.
class TestCloudSyncGate:
    def _run(self, monkeypatch, tmp_path, cloud_sync):
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                            lambda since=None, ref=None: ["new.py"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                            lambda since=None, ref=None: [])
        monkeypatch.setattr(
            grow_mod, "_incremental_scan",
            lambda root, changed, ref=None: (
                [{"id": "new.py", "label": "new", "type": "PythonModule",
                  "description": "new module"}],
                [],
            ),
        )
        calls: list = []
        monkeypatch.setattr(
            "graqle.cli.commands.cloud.auto_cloud_sync",
            lambda *a, **k: calls.append(1),
        )
        grow_mod.grow_command(
            quiet=True, full=False, config="graqle.yaml", embed=False, backend="local",
            since=None, ref=None, cloud_sync=cloud_sync,
        )
        return calls

    def test_AC4_no_cloud_sync_without_flag(self, monkeypatch, tmp_path):
        calls = self._run(monkeypatch, tmp_path, cloud_sync=False)
        assert calls == []

    def test_AC4_cloud_sync_with_flag(self, monkeypatch, tmp_path):
        calls = self._run(monkeypatch, tmp_path, cloud_sync=True)
        assert calls == [1]


# ───────────────── .graqle/grow_last + non-zero exit on write failure ───
class TestGrowLastAndWriteFailure:
    def test_grow_last_recorded_after_successful_write(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                            lambda since=None, ref=None: ["new.py"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                            lambda since=None, ref=None: [])
        monkeypatch.setattr(
            grow_mod, "_incremental_scan",
            lambda root, changed, ref=None: (
                [{"id": "new.py", "label": "new", "type": "PythonModule",
                  "description": "new module"}],
                [],
            ),
        )
        grow_mod.grow_command(
            quiet=True, full=False, config="graqle.yaml", embed=False, backend="local",
            since=None, ref="HEAD", cloud_sync=False,
        )
        grow_last = tmp_path / ".graqle" / "grow_last"
        assert grow_last.exists()
        assert grow_last.read_text(encoding="utf-8").strip()

    def test_failed_write_exits_nonzero(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                            lambda since=None, ref=None: ["new.py"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                            lambda since=None, ref=None: [])
        monkeypatch.setattr(
            grow_mod, "_incremental_scan",
            lambda root, changed, ref=None: (
                [{"id": "new.py", "label": "new", "type": "PythonModule",
                  "description": "new module"}],
                [],
            ),
        )

        def _boom(*a, **k):
            raise OSError("disk full")

        monkeypatch.setattr("graqle.core.graph._write_with_lock", _boom)

        # N-2 (independent_reviewer, PR #378): assert typer.Exit specifically
        # (and its exit_code) rather than a bare Exception, which would also
        # pass if grow_command raised some unrelated earlier exception.
        with pytest.raises(typer.Exit) as exc_info:
            grow_mod.grow_command(
                quiet=True, full=False, config="graqle.yaml", embed=False,
                backend="local", since=None, ref=None, cloud_sync=False,
            )
        assert exc_info.value.exit_code == 1


# ───────── CR-GROW-02 AC2: persistent chunk-embed failure fails closed ─────
class TestChunkEmbedFailCloses:
    def test_persistent_chunk_embed_failure_exits_nonzero_and_skips_grow_last(
        self, monkeypatch, tmp_path
    ):
        """_write_neo4j returning True (CR-GROW-02: a chunk failed to embed
        after retries) must abort the grow before .graqle/grow_last is
        recorded -- a scheduled/hook grow must not report false success."""
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                            lambda since=None, ref=None: ["new.py"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                            lambda since=None, ref=None: [])
        monkeypatch.setattr(
            grow_mod, "_incremental_scan",
            lambda root, changed, ref=None: (
                [{"id": "new.py", "label": "new", "type": "PythonModule",
                  "description": "new module"}],
                [],
            ),
        )
        monkeypatch.setattr(grow_mod, "_write_neo4j", lambda *a, **k: True)
        monkeypatch.setattr(grow_mod, "_embed_local", lambda *a, **k: None)

        with pytest.raises(typer.Exit) as exc_info:
            grow_mod.grow_command(
                quiet=True, full=False, config="graqle.yaml", embed=True,
                backend="neo4j", since=None, ref=None, cloud_sync=False,
            )
        assert exc_info.value.exit_code == 1

        grow_last = tmp_path / ".graqle" / "grow_last"
        assert not grow_last.exists(), (
            "grow_last must not be recorded when chunk embedding failed closed"
        )
        # The graph write itself still landed (work is never lost).
        data = json.loads((tmp_path / "graqle.json").read_text(encoding="utf-8"))
        assert "new.py" in {n["id"] for n in data["nodes"]}

    def test_write_neo4j_failure_other_than_chunk_embed_still_records_grow_last(
        self, monkeypatch, tmp_path
    ):
        """Only a per-chunk embedding failure (True return) fails closed --
        the pre-existing graceful-but-loud paths (Neo4j unreachable, etc.,
        False return) must keep recording grow_last (CR-GROW-01 behaviour)."""
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                            lambda since=None, ref=None: ["new.py"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                            lambda since=None, ref=None: [])
        monkeypatch.setattr(
            grow_mod, "_incremental_scan",
            lambda root, changed, ref=None: (
                [{"id": "new.py", "label": "new", "type": "PythonModule",
                  "description": "new module"}],
                [],
            ),
        )
        monkeypatch.setattr(grow_mod, "_write_neo4j", lambda *a, **k: False)
        monkeypatch.setattr(grow_mod, "_embed_local", lambda *a, **k: None)

        grow_mod.grow_command(
            quiet=True, full=False, config="graqle.yaml", embed=True,
            backend="neo4j", since=None, ref=None, cloud_sync=False,
        )

        grow_last = tmp_path / ".graqle" / "grow_last"
        assert grow_last.exists()


# ───── REL-088-REL B-1: Neo4j connect/save failure must not record grow_last ─
class TestNeo4jUnavailableFailsClosed:
    def test_write_neo4j_returns_true_when_connector_unavailable(self, monkeypatch):
        class _Boom:
            def __init__(self, **kwargs):
                raise RuntimeError("neo4j down")

        monkeypatch.setattr("graqle.connectors.neo4j.Neo4jConnector", _Boom)
        assert grow_mod._write_neo4j(
            [{"id": "a.py"}], [], {"a.py"},
            embed=False, config="graqle.yaml", quiet=True,
        ) is True

    def test_write_neo4j_returns_true_when_save_fails(self, monkeypatch):
        class _SaveBoom:
            def __init__(self, **kwargs):
                pass

            def save(self, nodes, edges):
                raise RuntimeError("write failed")

        monkeypatch.setattr("graqle.connectors.neo4j.Neo4jConnector", _SaveBoom)
        assert grow_mod._write_neo4j(
            [{"id": "a.py"}], [], {"a.py"},
            embed=False, config="graqle.yaml", quiet=True,
        ) is True

    @pytest.mark.parametrize("raise_at", ["embed_fn", "save_chunks"])
    def test_write_neo4j_returns_true_when_embedding_raises(self, monkeypatch, raise_at):
        """REL-089 M-5: an embedding step that raises must not mark the grow complete."""
        class _Conn:
            def __init__(self, **kwargs):
                pass

            def save(self, nodes, edges):
                return None

            def save_chunks(self, chunks_by_node, embed_fn=None, stats_out=None):
                raise RuntimeError("embed crashed")

        def _boom():
            raise RuntimeError("no embedding engine")

        monkeypatch.setattr("graqle.connectors.neo4j.Neo4jConnector", _Conn)
        if raise_at == "embed_fn":
            monkeypatch.setattr(grow_mod, "_make_redacting_embed_fn", _boom)
        else:
            monkeypatch.setattr(grow_mod, "_make_redacting_embed_fn", lambda: (lambda t: [0.0]))
        assert grow_mod._write_neo4j(
            [{"id": "a.py", "description": "d"}], [], {"a.py"},
            embed=True, config="graqle.yaml", quiet=True,
        ) is True

    @pytest.mark.parametrize("fail_at", ["connect", "save"])
    def test_grow_neo4j_unavailable_exits_nonzero_and_skips_grow_last(
        self, monkeypatch, tmp_path, fail_at
    ):
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                            lambda since=None, ref=None: ["new.py"])
        monkeypatch.setattr(grow_mod, "_get_deleted_files",
                            lambda since=None, ref=None: [])
        monkeypatch.setattr(
            grow_mod, "_incremental_scan",
            lambda root, changed, ref=None: (
                [{"id": "new.py", "label": "new", "type": "PythonModule",
                  "description": "new module"}],
                [],
            ),
        )
        monkeypatch.setattr(grow_mod, "_embed_local", lambda *a, **k: None)

        class _Down:
            def __init__(self, **kwargs):
                if fail_at == "connect":
                    raise RuntimeError("neo4j down")

            def save(self, nodes, edges):
                raise RuntimeError("write failed")

        monkeypatch.setattr("graqle.connectors.neo4j.Neo4jConnector", _Down)

        with pytest.raises(typer.Exit) as exc_info:
            grow_mod.grow_command(
                quiet=True, full=False, config="graqle.yaml", embed=False,
                backend="neo4j", since=None, ref=None, cloud_sync=False,
            )
        assert exc_info.value.exit_code == 1
        assert not (tmp_path / ".graqle" / "grow_last").exists()
        # graqle.json is still written (work is never lost).
        data = json.loads((tmp_path / "graqle.json").read_text(encoding="utf-8"))
        assert "new.py" in {n["id"] for n in data["nodes"]}


# ───────── --full cannot be combined with --since/--ref (N-1 coverage) ─────
class TestFullSinceRefConflict:
    def test_full_and_since_raises_bad_parameter(self):
        with pytest.raises(typer.BadParameter):
            grow_mod.grow_command(
                quiet=True, full=True, config="graqle.yaml", embed=False,
                backend="local", since="abc123", ref=None, cloud_sync=False,
            )

    def test_full_and_ref_raises_bad_parameter(self):
        with pytest.raises(typer.BadParameter):
            grow_mod.grow_command(
                quiet=True, full=True, config="graqle.yaml", embed=False,
                backend="local", since=None, ref="HEAD", cloud_sync=False,
            )


# ── M-1 (orchestrator GATE_RESULT, PR #378, 2026-10-05): git-scan failures
# must be fail-closed, not silently treated as "no changes" (exit 0) ───────
class TestGitScanFailClosed:
    def test_get_changed_files_raises_on_nonzero_git_exit(self, tmp_path):
        """A bad ref makes `git diff` exit non-zero -- must raise, not return []."""
        repo = _init_repo(tmp_path)
        (repo / "a.py").write_text("a = 1\n", encoding="utf-8")
        _git(["add", "a.py"], repo)
        _git(["commit", "-q", "-m", "a"], repo)

        with pytest.raises(grow_mod.GitScanError):
            grow_mod._get_changed_files(since="not-a-real-ref", ref="HEAD")

    def test_get_deleted_files_raises_on_nonzero_git_exit(self, tmp_path):
        repo = _init_repo(tmp_path)
        (repo / "a.py").write_text("a = 1\n", encoding="utf-8")
        _git(["add", "a.py"], repo)
        _git(["commit", "-q", "-m", "a"], repo)

        with pytest.raises(grow_mod.GitScanError):
            grow_mod._get_deleted_files(since="not-a-real-ref", ref="HEAD")

    def test_get_changed_files_raises_on_subprocess_exception(self, monkeypatch):
        def _boom(*a, **k):
            raise subprocess.TimeoutExpired(cmd=["git"], timeout=30)

        monkeypatch.setattr(subprocess, "run", _boom)
        with pytest.raises(grow_mod.GitScanError):
            grow_mod._get_changed_files()

    def test_grow_command_exits_nonzero_on_git_scan_failure_not_silent_noop(
        self, monkeypatch, tmp_path
    ):
        """Required change 5 / M-1: a git-scan failure must raise typer.Exit(1),
        never fall through to the "No changes detected" exit-0 path."""
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)

        def _boom(since=None, ref=None):
            raise grow_mod.GitScanError("git diff HEAD~1..HEAD exited 128: fatal: bad revision")

        monkeypatch.setattr(grow_mod, "_get_changed_files", _boom)

        with pytest.raises(typer.Exit) as exc_info:
            grow_mod.grow_command(
                quiet=True, full=False, config="graqle.yaml", embed=False,
                backend="local", since=None, ref=None, cloud_sync=False,
            )
        assert exc_info.value.exit_code == 1

    def test_grow_command_exits_nonzero_on_deleted_files_scan_failure(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.chdir(tmp_path)
        _seed_graph_json(tmp_path)
        monkeypatch.setattr(grow_mod, "_get_changed_files",
                             lambda since=None, ref=None: ["new.py"])
        monkeypatch.setattr(
            grow_mod, "_incremental_scan",
            lambda root, changed, ref=None: (
                [{"id": "new.py", "label": "new", "type": "PythonModule",
                  "description": "new module"}],
                [],
            ),
        )

        def _boom(since=None, ref=None):
            raise grow_mod.GitScanError("git diff --diff-filter=D HEAD~1..HEAD exited 128")

        monkeypatch.setattr(grow_mod, "_get_deleted_files", _boom)

        with pytest.raises(typer.Exit) as exc_info:
            grow_mod.grow_command(
                quiet=True, full=False, config="graqle.yaml", embed=False,
                backend="local", since=None, ref=None, cloud_sync=False,
            )
        assert exc_info.value.exit_code == 1
