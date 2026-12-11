"""GraQle CLI — graq command-line interface."""

# ── graqle:intelligence ──
# module: graqle.cli.main
# risk: MEDIUM (impact radius: 2 modules)
# consumers: test_learned, test_version
# dependencies: __future__, console, os, sys, typer +22 more
# constraints: none
# ── /graqle:intelligence ──

from __future__ import annotations

import os
import sys

import typer
from contextlib import contextmanager

# W3 (ADR-245): the wall itself lives at the SDK primitive; the CLI only needs the
# exception type so it can render an upgrade CTA instead of a traceback.
from graqle.licensing.reasoning_quota import (
    ReasoningQuotaExceeded as _ReasoningQuotaExceeded,
)

from graqle.cli.commands.activate import activate_command
from graqle.cli.commands.audit import audit_command
from graqle.cli.commands.billing import billing_command
from graqle.cli.commands.doctor import doctor_command
from graqle.cli.commands.grow import grow_command
from graqle.cli.commands.ingest import ingest_command
from graqle.cli.commands.init import init_command
from graqle.cli.commands.learn import learn_app as learn_sub_app
from graqle.cli.commands.learned import learned_command
from graqle.cli.commands.link import link_app as link_sub_app
from graqle.cli.commands.login import login_command, logout_command
from graqle.cli.commands.metrics_cmd import metrics_command
from graqle.cli.commands.rebuild import rebuild_command
from graqle.cli.commands.register import register_command
from graqle.cli.commands.scan import scan_app
from graqle.cli.commands.scorch import scorch_app
from graqle.cli.commands.phantom import phantom_app
from graqle.cli.commands.cloud import cloud_app
from graqle.cli.commands.migrate import migrate_command
from graqle.cli.commands.config_show import config_command
from graqle.cli.commands.selfupdate import selfupdate_command
from graqle.cli.commands.setup_guide import setup_guide_command
from graqle.cli.commands.sync import sync_app as sync_sub_app
from graqle.cli.commands.team import team_app as team_sub_app
from graqle.cli.commands.upgrade import upgrade_command
from graqle.cli.commands.trustctl import trustctl_app
from graqle.cli.commands.debate import debate_app
from graqle.cli.commands.calibrate import calibrate_app
from graqle.cli.commands.pr_guardian import pr_guardian_command
from graqle.cli.commands.release_gate import release_gate_command
from graqle.cli.commands.auto import auto_command
from graqle.cli.commands.compliance import compliance_app
from graqle.cli.commands.attest import attest_app
from graqle.cli.commands.pct import pct_app
from graqle.cli.commands.neo4j_import import neo4j_import_cmd, neo4j_learn_indexes_cmd
from graqle.cli.commands.assurance import assurance_app
from graqle.assurance.settings import is_dag_enabled
from graqle.cli.commands.govern_serve import govern_app
from graqle.cli.commands.mcp_install import register_mcp_install_commands
from graqle.cli._edition_guard import requires_package  # WS-C C1: graceful-degrade proprietary cmds

# Universal Unicode fix — MUST be first import (before Rich, before typer)
# This reconfigures sys.stdout/stderr to UTF-8 on ALL platforms,
# preventing the cp1252 UnicodeEncodeError on Windows.
from graqle.cli.console import BRAND_NAME, create_console  # noqa: E402 — intentionally first
from graqle.intelligence.compile import compile_command
from graqle.intelligence.verify import verify_command


def _version_callback(value: bool) -> None:
    if value:
        from graqle.__version__ import __version__
        print(f"graQle v{__version__}")
        raise typer.Exit()


app = typer.Typer(
    name="graq",
    help="graQle — Graphs that think. Turn any KG into a reasoning network.",
    no_args_is_help=True,
)


def _guard_typer_app(sub_app: "typer.Typer", label: str) -> "typer.Typer":
    """WS-C C1: wrap every command in a proprietary sub-app with the edition guard.

    Each registered command's callback is wrapped so that, in the Community wheel
    (which omits the proprietary backend), invoking the command degrades to a
    clean install-hint message instead of a raw ModuleNotFoundError traceback.
    A no-op for sub-apps whose commands never touch a proprietary backend.
    """
    for cmd in sub_app.registered_commands:
        if cmd.callback is not None:
            cmd.callback = requires_package(f"{label} {cmd.name or cmd.callback.__name__}")(
                cmd.callback
            )
    return sub_app


@app.callback()
def main(
    version: bool = typer.Option(
        None, "--version", callback=_version_callback, is_eager=True,
        help="Show version and exit.",
    ),
) -> None:
    """GraQle CLI — graphs that think."""


app.add_typer(scan_app, name="scan")
app.command(name="init")(init_command)
app.command(name="ingest")(ingest_command)
app.command(name="grow")(grow_command)
app.command(name="metrics")(metrics_command)
app.command(name="doctor")(doctor_command)
app.command(name="setup-guide")(setup_guide_command)
app.command(name="register")(requires_package("graq register")(register_command))
app.command(name="activate")(requires_package("graq activate")(activate_command))
app.command(name="billing")(requires_package("graq billing")(billing_command))
app.command(name="rebuild")(rebuild_command)
app.command(name="audit")(audit_command)
app.add_typer(learn_sub_app, name="learn")
app.command(name="learned")(learned_command)
app.add_typer(link_sub_app, name="link")
app.command(name="self-update")(selfupdate_command)
app.command(name="migrate")(migrate_command)
app.command(name="config")(config_command)
app.command(name="login")(requires_package("graq login")(login_command))
app.command(name="logout")(requires_package("graq logout")(logout_command))
app.add_typer(_guard_typer_app(sync_sub_app, "graq sync"), name="sync")
app.add_typer(_guard_typer_app(team_sub_app, "graq team"), name="team")
app.add_typer(_guard_typer_app(cloud_app, "graq cloud"), name="cloud")
app.add_typer(scorch_app, name="scorch")
app.add_typer(phantom_app, name="phantom")
app.add_typer(trustctl_app, name="trustctl")
app.add_typer(debate_app, name="debate")
app.add_typer(calibrate_app, name="calibrate")
app.command(name="pr-guardian")(pr_guardian_command)
app.command(name="release-gate")(release_gate_command)
app.command(name="auto")(auto_command)
app.add_typer(compliance_app, name="compliance")
app.add_typer(pct_app, name="pct")
app.add_typer(attest_app, name="attest")
app.command(name="neo4j-import")(neo4j_import_cmd)
app.command(name="neo4j-learn-indexes")(neo4j_learn_indexes_cmd)
# ALWAYS-9: only register the `assurance` typer app when the feature is
# enabled, so `graq --help` is byte-identical with the flag off. The flag is
# a pure env read (`is_dag_enabled()`), decided once at import time.
if is_dag_enabled():
    app.add_typer(assurance_app, name="assurance")
app.add_typer(compile_command, name="compile")
app.add_typer(verify_command, name="verify")

# Plugin ecosystem
from graqle.cli.commands.plugins import app as plugins_app
app.add_typer(plugins_app, name="plugins")
app.command(name="upgrade")(upgrade_command)
console = create_console()


@contextmanager
def _reasoning_quota_cta():
    """W3 (ADR-245): render the upgrade CTA when the reasoning wall fires.

    This does NOT meter — the wall lives at the SDK primitive (``graph.areason``) so
    that CLI, MCP, chat and api are all covered by one gate (ADR-245 Decision 8; the
    CLI-only placement was the PR #316 bypass). Metering here too would double-charge
    every CLI reasoning call. This wrapper only turns the primitive's exception into a
    friendly CTA + clean exit instead of a traceback.
    """
    try:
        yield
    except _ReasoningQuotaExceeded as exc:
        console.print(
            f"\n[bold red]Reasoning quota reached.[/bold red] {exc}\n"
            "[dim]The free tier includes a monthly reasoning allowance; your graph and "
            "all reads still work.[/dim]\n"
            "  Upgrade for unlimited reasoning: "
            "[bold cyan]https://graqle.com/pricing[/bold cyan]  "
            "(or register free: https://graqle.com/signup)"
        )
        raise typer.Exit(1) from None


# CR-004 PR-004c (sentinel 1C dedup + regex correction):
# ANSI CSI / OSC strip helpers used by the degraded-reasoning warning
# in run() and reason(). Extracted to module scope so the regexes are
# (a) compiled once, (b) testable independently, (c) shared across both
# call sites without per-call re-compile cost.
import re as _re_cr004c

# CSI: ESC [ <param bytes 0-9;:?> <intermediate bytes 0x20-0x2F> <final byte 0x40-0x7E>
# Matches standard SGR (color/style), cursor movement, mode set, etc.
_ANSI_CSI_RE = _re_cr004c.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# OSC: ESC ] <data not containing BEL or ESC> <terminator: BEL=0x07 or ST=ESC \>
# Matches window-title-set, hyperlink-set, etc.
_ANSI_OSC_RE = _re_cr004c.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def _sanitise_for_console(text: str) -> str:
    """Strip raw ANSI CSI + OSC sequences from a text string.

    Used as the FIRST step before Rich markup escape when surfacing
    user-visible warnings derived from internal probe output. The reason
    string is already sanitised by PR-004a (path elision + secret
    redaction + 200-char cap) and additionally Rich-escaped after this
    function returns; this strip handles raw control sequences that
    Rich's markup escape passes through verbatim.

    Type contract (sentinel 1D pass-3 clarification):
      * If ``text`` is a non-empty ``str``, returns the same string with
        all ANSI CSI/OSC sequences removed (regex operations run on str).
      * If ``text`` is ``None``, empty string, or any non-str shape,
        returns the value UNCHANGED — the regex operations are NEVER
        reached. This guarantees no AttributeError on ``.sub`` call
        against non-str inputs. Verified by
        ``test_sanitise_for_console_handles_none_and_non_str``.
    """
    # Type narrowing guard: regex operations below only execute when
    # ``text`` is a non-empty str. Non-str / empty inputs short-circuit.
    if not isinstance(text, str) or not text:
        return text
    # From this point ``text`` is provably a non-empty str — safe for
    # ``_ANSI_CSI_RE.sub(...)`` and ``_ANSI_OSC_RE.sub(...)``.
    cleaned = _ANSI_CSI_RE.sub("", text)
    cleaned = _ANSI_OSC_RE.sub("", cleaned)
    return cleaned


# ---------------------------------------------------------------------------
# graq star — open GitHub repo for starring
# ---------------------------------------------------------------------------

@app.command(name="star")
def star_command() -> None:
    """Open the GraQle GitHub repo to leave a star.

    Every star helps other developers discover GraQle.
    """
    import webbrowser

    url = "https://github.com/quantamixsol/graqle"
    console.print()
    console.print("[bold cyan]Thanks for using GraQle![/bold cyan]")
    console.print(f"Opening [bold]{url}[/bold] in your browser...")
    console.print("[dim]Every star helps other developers find GraQle.[/dim]")
    console.print()
    webbrowser.open(url)


# ---------------------------------------------------------------------------
# MCP subcommand group: graq mcp serve
# ---------------------------------------------------------------------------

mcp_app = typer.Typer(
    name="mcp",
    help="MCP (Model Context Protocol) server for Claude Code integration.",
    no_args_is_help=True,
)
app.add_typer(mcp_app, name="mcp")
register_mcp_install_commands(mcp_app)

# Runtime governance services (ADR-221 §4.4 / R2). Mounts `graqle govern serve` —
# a long-lived process that continuously seals + Sigstore-Rekor-anchors the
# Layer 5 governed-trace trail via the shipped AnchoringWorker scheduler.
app.add_typer(govern_app, name="govern")


@mcp_app.command("serve")
def mcp_serve(
    config: str = typer.Option(
        "graqle.yaml", "--config", "-c", help="Config file path"
    ),
    read_only: bool = typer.Option(
        False, "--read-only", help="Read-only mode: blocks mutation tools (graq_learn, graq_reload)"
    ),
    transport: str = typer.Option(
        "stdio", "--transport", help="Transport: stdio (default) or http (shared server, CR-INFRA-02)"
    ),
    host: str = typer.Option(
        "127.0.0.1", "--host", help="HTTP bind host (non-loopback requires GRAQLE_MCP_HTTP_TOKEN)"
    ),
    port: int = typer.Option(8765, "--port", help="HTTP bind port"),
    projects: str = typer.Option(
        None, "--projects", help="projects.yaml: serve several separate project graphs (http only)"
    ),
    allowed_roots: str = typer.Option(
        None, "--allowed-roots",
        help="http only: comma-separated directories a session's workspace root must lie in "
        "(required for a single shared server and for --projects)",
    ),
) -> None:
    """Start the GraQle MCP development server (stdio transport by default).

    Exposes development intelligence tools over JSON-RPC stdio:
      graq_context, graq_inspect, graq_reason, graq_preflight,
      graq_lessons, graq_impact, graq_learn, graq_runtime,
      graq_route, graq_lifecycle

    Use --read-only to block all mutation tools (graq_learn, graq_reload).

    All tools are free for all users. Works with Claude Code, Cursor,
    VS Code, and Windsurf.

    Add to .mcp.json:
        { "mcpServers": { "graq": { "command": "graq", "args": ["mcp", "serve"] } } }
    """
    import asyncio
    import atexit
    from pathlib import Path

    from graqle.__version__ import __version__
    from graqle.plugins.mcp_dev_server import KogniDevServer

    if transport not in ("stdio", "http"):
        console.print(f"[red]Unknown --transport {transport!r}; use stdio or http.[/red]")
        raise typer.Exit(2)
    if projects is not None and transport != "http":
        console.print("[red]--projects requires --transport http.[/red]")
        raise typer.Exit(2)
    if transport == "http":
        # Validate bind/auth BEFORE loading the graph; refuse unsafe config (fail closed).
        from graqle.plugins.mcp_http_transport import (
            HttpTransportConfigError,
            resolve_auth_token,
            run_http,
        )

        try:
            resolve_auth_token(host)
        except HttpTransportConfigError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(2)
        if projects is not None:
            from graqle.licensing.manager import has_feature

            if not has_feature("multi_project_hub"):
                console.print(
                    "[red]--projects (several project graphs in one server) needs the Team or "
                    "Enterprise edition. Community edition serves one graph: use "
                    "--transport http without --projects. Run 'graq doctor' to see your edition.[/red]"
                )
                raise typer.Exit(2)
            from graqle.plugins.mcp_project_hub import (
                HubConfigError,
                ProjectHub,
                load_projects_file,
            )

            try:
                hub = ProjectHub(
                    load_projects_file(projects),
                    lambda spec: KogniDevServer(config_path=spec.config, read_only=read_only),
                )
            except HubConfigError as exc:
                console.print(f"[red]{exc}[/red]")
                raise typer.Exit(2)
        from graqle.plugins.mcp_workspace import WorkspaceError, parse_allowed_roots

        # CR-INFRA-02g: hub mode needs --allowed-roots exactly like single-server mode.
        if not allowed_roots:
            console.print("[red]--transport http needs --allowed-roots PATH[,PATH...] (CR-INFRA-02e).[/red]")
            raise typer.Exit(2)
        try:
            roots = parse_allowed_roots(allowed_roots)
        except WorkspaceError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(2)
        if projects is not None:
            run_http(host=host, port=port, hub=hub, allowed_roots=roots)
            return
        os.environ.setdefault("GRAQLE_SERVE_CWD", str(Path.cwd()))
        run_http(
            KogniDevServer(config_path=config, read_only=read_only),
            host=host, port=port, allowed_roots=roots,
        )
        return

    # Anchor CWD so _graph_file resolves against project root, not IDE spawn dir.
    # serve() already does this via GRAQLE_SERVE_CWD — mcp_serve must match.
    # Use setdefault to preserve user/container overrides.
    os.environ.setdefault("GRAQLE_SERVE_CWD", str(Path.cwd()))

    # Write PID + version so self-update and other tools can detect running server
    graqle_dir = Path(".graqle")
    graqle_dir.mkdir(exist_ok=True)
    pid_file = graqle_dir / "mcp.pid"
    version_file = graqle_dir / "mcp.version"

    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    version_file.write_text(__version__, encoding="utf-8")

    def _cleanup_pid():
        try:
            pid_file.unlink(missing_ok=True)
        except Exception:
            pass

    atexit.register(_cleanup_pid)

    # Version mismatch detection: warn if a previous server was running a different version
    # (This helps catch the case where pip upgrade happened but MCP wasn't restarted)

    server = KogniDevServer(config_path=config, read_only=read_only)
    # S-003: Self-healing crash wrapper — structured error + diagnosis
    try:
        asyncio.run(server.run_stdio())
    except KeyboardInterrupt:
        pass  # clean shutdown
    except Exception as exc:
        import sys
        import traceback
        err_msg = f"MCP server crashed: {type(exc).__name__}: {exc}"
        console.print(f"[red]{err_msg}[/red]", file=sys.stderr)
        console.print("[dim]Stack trace:[/dim]", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        # Self-diagnosis hints
        console.print("\n[yellow]Diagnosis:[/yellow]", file=sys.stderr)
        if "Address already in use" in str(exc):
            console.print("  → Another MCP server is running. Use 'graq mcp restart'.", file=sys.stderr)
        elif "ModuleNotFoundError" in type(exc).__name__ or "ImportError" in type(exc).__name__:
            console.print("  → Missing dependency. Run 'pip install graqle[api]'.", file=sys.stderr)
        else:
            console.print("  → Run 'graq doctor' to diagnose. Check graqle.yaml config.", file=sys.stderr)
        raise SystemExit(1)


@mcp_app.command("relay")
def mcp_relay(
    url: str = typer.Option(
        ..., "--url", help="Shared GraQle MCP HTTP server, e.g. http://127.0.0.1:8765 (CR-INFRA-02)"
    ),
    project: str = typer.Option(
        None, "--project", help="Project name on a multi-project hub (graq mcp serve --projects)"
    ),
    workspace_root: str = typer.Option(
        None, "--workspace-root",
        help="Workspace root the server confines this session to (default: current directory)",
    ),
    local_tools: bool = typer.Option(
        None, "--local-tools/--no-local-tools",
        help="Run file/git/bash/test tools on THIS machine's workspace (CR-INFRA-02f); "
        "default: on when the server is not on this machine's loopback",
    ),
) -> None:
    """Thin stdio MCP relay to a shared server (no graph is loaded here).

    Replace the command in .mcp.json:
        { "mcpServers": { "graq": { "command": "graq", "args": ["mcp", "relay", "--url", "http://127.0.0.1:8765"] } } }
    """
    from graqle.plugins.mcp_relay import RelayConfigError, run_relay

    try:
        run_relay(url, project=project, workspace_root=workspace_root, local_tools=local_tools)
    except RelayConfigError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2)
    except KeyboardInterrupt:
        pass


@mcp_app.command("restart")
def mcp_restart() -> None:
    """Restart the MCP server (kills running instance, starts new one).

    Use after `pip install --upgrade graqle` to pick up the new version.
    Reads .graqle/mcp.pid to find and stop the running server.
    """
    import signal
    from pathlib import Path

    pid_file = Path(".graqle/mcp.pid")
    version_file = Path(".graqle/mcp.version")

    if pid_file.exists():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            old_version = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else "?"
            os.kill(pid, signal.SIGTERM)
            console.print(f"[yellow]Stopped MCP server (PID {pid}, v{old_version})[/yellow]")
            pid_file.unlink(missing_ok=True)
        except ProcessLookupError:
            console.print("[dim]No running MCP server found (stale PID file removed)[/dim]")
            pid_file.unlink(missing_ok=True)
        except (ValueError, OSError) as e:
            console.print(f"[yellow]Could not stop MCP server: {e}[/yellow]")
    else:
        console.print("[dim]No .graqle/mcp.pid found — MCP server may not be running[/dim]")

    from graqle.__version__ import __version__
    console.print(f"[cyan]Starting MCP server v{__version__}...[/cyan]")
    console.print("[dim]Tip: Your IDE (Claude Code/Cursor) will auto-reconnect.[/dim]")

    # Start new server in background
    import subprocess
    try:
        if sys.platform == "win32":
            subprocess.Popen(
                [sys.executable, "-m", "graqle.cli.main", "mcp", "serve"],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen(
                ["graq", "mcp", "serve"],
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        console.print(f"[green]MCP server v{__version__} started.[/green]")
    except Exception as e:
        console.print(f"[red]Failed to start: {e}[/red]")
        console.print("[yellow]Run 'graq mcp serve' manually.[/yellow]")


@app.command()
def run(
    query: str = typer.Argument(..., help="The reasoning query"),
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    max_rounds: int = typer.Option(5, "--max-rounds", "-r", help="Max message-passing rounds"),
    strategy: str = typer.Option(None, "--strategy", "-s", help="Activation strategy (default: from config, usually 'chunk')"),
    protocol: str = typer.Option(
        "consensus", "--protocol", "-p",
        help="Reasoning protocol: consensus (default) or debate",
    ),
    explain: bool = typer.Option(
        False, "--explain", "-e", help="Output full explanation trace with provenance",
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Verbose output"),
    coordinator: bool = typer.Option(
        False, "--coordinator", help="Use ReasoningCoordinator (S6 multi-agent path)",
    ),
) -> None:
    """Run a reasoning query on the GraQle.

    \b
    Protocols:
        consensus — standard message-passing with convergence (default)
        debate    -- adversarial debate: opening -> challenge -> rebuttal -> synthesis

    \b
    Examples:
        graq run "what calls the auth service?"
        graq run "CORS issue?" --protocol debate --explain
    """
    import asyncio
    import logging

    if verbose:
        logging.basicConfig(level=logging.DEBUG)
    else:
        logging.basicConfig(level=logging.INFO)

    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig

    # CR-002 PR-002c-2b: migrate Pattern A typer --config site to the
    # resolver-compat helper. When GRAQLE_USE_RESOLVER is on (default
    # after this PR), the helper walks ancestor dirs for graqle.yaml;
    # when off it falls back to the legacy Path(config).exists() check.
    _resolved = load_via_resolver_or_legacy(config)
    if _resolved is None:
        cfg = GraqleConfig.default()
        if verbose:
            console.print("[yellow]No config file found, using defaults[/yellow]")
    else:
        cfg = _resolved

    # Use config strategy if not overridden by CLI flag
    strategy = strategy or cfg.activation.strategy

    console.print(f"{BRAND_NAME} -- Graphs that think")
    console.print(f"Query: [green]{query}[/green]")
    console.print(f"Strategy: {strategy} | Protocol: {protocol} | Max rounds: {max_rounds}")

    # Try to load graph from config
    graph = _load_graph(cfg)
    if graph is None:
        console.print("[yellow]No graph source configured. Use 'graq init' to set up.[/yellow]")
        return

    # Create real backend from config (Anthropic, Bedrock, OpenAI, Ollama)
    backend = _create_backend_from_config(cfg, verbose=verbose)
    graph.set_default_backend(backend)

    # S9: Enable coordinator if --coordinator flag is set
    if coordinator:
        graph.config.coordinator.enabled = True

    # W3 (ADR-245): the quota wall fires inside graph.areason(); this only turns it
    # into an upgrade CTA + clean exit instead of a traceback.
    with _reasoning_quota_cta():
        # Run reasoning with selected protocol
        result = asyncio.run(
            graph.areason(query, max_rounds=max_rounds, strategy=strategy)
        )

    # CR-004 PR-004c: probe + degraded-reasoning yellow warning.
    # The probe never raises (PR-004a 3-deep defence); outer try is
    # belt-and-braces. Layered defence on _gh.reason output:
    #   1) GraphHealth construction caps reason at 200 chars (PR-004a)
    #   2) _redact_secrets + _sanitise_reason in health_probe.py
    #      (PR-004a: path elision + secret redaction)
    #   3) _sanitise_for_console (this module): ANSI CSI + OSC strip
    #   4) Rich markup escape: '[bold]...' rendered as literal text
    try:
        from rich.markup import escape as _rich_escape
        from graqle.activation.health_probe import graph_health_probe
        _gh = graph_health_probe(graph)
        result.graph_health = _gh
        if _gh.degraded and _gh.reason:
            _clean = _sanitise_for_console(_gh.reason)
            console.print(
                f"[yellow]⚠ degraded reasoning: "
                f"{_rich_escape(_clean)}[/yellow]"
            )
    except (ImportError, AttributeError, RuntimeError, ValueError, KeyError, TypeError):
        # Narrow catch (sentinel-feedback BLOCKER + 1B): same failure
        # classes as the mcp_server.py helper. Advisory warning failure
        # must never block the user's answer print below.
        pass

    # If debate protocol, run debate on active nodes
    if protocol == "debate" and result.active_nodes:
        console.print(f"\n[bold yellow]Debate Protocol[/bold yellow] — {len(result.active_nodes)} nodes")
        try:
            from graqle.orchestration.debate import DebateProtocol
            debate = DebateProtocol(challenge_rounds=1, parallel=True)
            debate_messages = asyncio.run(
                debate.run(graph, query, result.active_nodes)
            )
            total_exchanges = sum(len(msgs) for msgs in debate_messages.values())
            console.print(f"  Debate: {total_exchanges} exchanges across {len(debate_messages)} nodes")
        except Exception as e:
            console.print(f"  [yellow]Debate skipped: {e}[/yellow]")

    # Display results
    console.print("\n[bold green]Answer:[/bold green]")
    console.print(result.answer)
    # A placeholder answer must never carry a confidence figure. The fallback
    # backend labels its text "NO LLM CONFIGURED", but printing a percentage
    # underneath made an unconfigured install read like a governed answer.
    # backend_status is NOT usable here: it is only ever set to "failed" on an
    # exception (core/graph.py), so the fallback path leaves it at "ok".
    _conf_display = (
        "not reported (no LLM configured)"
        if getattr(backend, "is_fallback", False)
        else f"{result.confidence:.0%}"
    )
    console.print(f"\n[dim]Confidence: {_conf_display} | "
                  f"Rounds: {result.rounds_completed} | "
                  f"Nodes: {result.node_count} | "
                  f"Cost: ${result.cost_usd:.4f} | "
                  f"Latency: {result.latency_ms:.0f}ms[/dim]")

    # Track usage + check milestones (non-blocking)
    try:
        from graqle.leads.collector import (
            check_milestone,
            get_milestone_nudge,
            get_registration_nudge,
            track_usage,
        )
        track_usage("reason_query")
        milestone = check_milestone()
        if milestone:
            console.print(f"\n{get_milestone_nudge(milestone)}")
        else:
            nudge = get_registration_nudge()
            if nudge:
                console.print(f"\n{nudge}")
    except Exception:
        pass  # Never fail on telemetry

    # Explanation trace
    if explain:
        console.print("\n[bold]Explanation Trace[/bold]")
        try:
            from graqle.orchestration.explanation import ExplanationTrace
            trace = ExplanationTrace(query=query)
            # Build trace from message trace in result
            if result.message_trace:
                for i, msg_dict in enumerate(result.message_trace):
                    round_num = msg_dict.get("round", i)
                    node_id = msg_dict.get("source_node_id", f"node-{i}")
                    content = msg_dict.get("content", "")
                    confidence = msg_dict.get("confidence", 0.5)
                    from graqle.orchestration.explanation import NodeClaim
                    trace.claims.append(NodeClaim(
                        node_id=node_id,
                        round_num=round_num,
                        content=content[:300],
                        confidence=confidence,
                        reasoning_type=msg_dict.get("reasoning_type", "INITIAL"),
                    ))
                trace.final_answer = result.answer
            console.print(trace.to_summary())
        except Exception as e:
            console.print(f"  [yellow]Trace error: {e}[/yellow]")


@app.command()
def context(
    service: str = typer.Argument(None, help="Service/entity to get context for"),
    config: str = typer.Option("graqle.yaml", "--config", "-c"),
    format: str = typer.Option("text", "--format", "-f", help="Output format: text, json, yaml"),
    json_output: bool = typer.Option(False, "--json", help="Output clean JSON (no ANSI, no embeddings). Overrides --format."),
    task: str = typer.Option(None, "--task", "-t", help="Get task-based context (matches MCP graq_context). Overrides service arg."),
) -> None:
    """Get structured context for a service or task.

    Two modes:
      graq context auth_service           # node-focused context
      graq context --task "fix CORS bug"  # task-based context (MCP-style)

    Returns focused, 500-token context instead of loading 20-60K tokens
    of raw files. Use --json for machine-readable output.
    """
    from pathlib import Path

    from graqle.config.settings import GraqleConfig

    # --json overrides --format
    if json_output:
        format = "json"

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    graph = _load_graph(cfg)

    if graph is None:
        if format == "json":
            import json
            print(json.dumps({"error": "No graph loaded. Run 'graq scan --repo .' first."}, indent=2))
        else:
            console.print(f"# Context for: {task or service}")
            console.print("No graph loaded. Run 'graq scan --repo .' first.")
        return

    # Task-based context mode (matches MCP graq_context behavior)
    if task:
        import difflib
        task_lower = task.lower()
        scored = []
        for nid, n in graph.nodes.items():
            text = f"{n.id} {n.label} {n.entity_type} {n.description}".lower()
            # Simple keyword matching
            score = sum(1 for word in task_lower.split() if word in text)
            if score > 0:
                scored.append((score, n))
        scored.sort(key=lambda x: -x[0])
        matches = [n for _, n in scored[:10]]

        if format == "json":
            import json
            print(json.dumps({
                "task": task,
                "nodes_matched": len(matches),
                "nodes": [
                    {"id": m.id, "label": m.label, "type": m.entity_type, "description": m.description[:200]}
                    for m in matches
                ],
            }, indent=2, default=str))
        else:
            console.print(f"[bold cyan]Context for task:[/bold cyan] {task}")
            if matches:
                for m in matches:
                    console.print(f"  [bold]{m.label}[/bold] ({m.entity_type}): {m.description[:120]}")
            else:
                console.print("  No matching nodes found.")
        return

    if not service:
        console.print("[red]Provide a service name or use --task 'description'[/red]")
        raise typer.Exit(1)

    # Find the service node
    node = graph.nodes.get(service)
    if node is None:
        # Substring match
        matches = [
            nid for nid in graph.nodes
            if service.lower() in nid.lower()
        ]
        if matches:
            node = graph.nodes[matches[0]]
        else:
            # Fuzzy match using difflib
            import difflib
            close = difflib.get_close_matches(
                service.lower(),
                [nid.lower() for nid in graph.nodes],
                n=3,
                cutoff=0.4,
            )
            if close:
                # Map lowered IDs back to original IDs
                lower_to_orig = {nid.lower(): nid for nid in graph.nodes}
                suggestions = [lower_to_orig[c] for c in close]
                if format == "json":
                    import json
                    print(json.dumps({"error": f"Service '{service}' not found", "suggestions": suggestions}, indent=2))
                else:
                    console.print(f"Service '{service}' not found in graph.")
                    console.print(f"Did you mean: {', '.join(suggestions)}")
            else:
                if format == "json":
                    import json
                    print(json.dumps({"error": f"Service '{service}' not found in graph."}, indent=2))
                else:
                    console.print(f"Service '{service}' not found in graph.")
            return

    # Build neighbor and relationship data
    neighbors = graph.get_neighbors(node.id)
    relationships = []
    for nid in neighbors[:10]:
        n = graph.nodes[nid]
        edges = graph.get_edges_between(node.id, nid)
        rel = edges[0].relationship if edges else "RELATED_TO"
        relationships.append({
            "target": nid,
            "target_label": n.label,
            "target_type": n.entity_type,
            "relationship": rel,
            "target_description": n.description[:200] if n.description else "",
        })

    # Filter properties: remove embeddings, chunks, and other large/binary data
    _HIDDEN_PROPS = {"_embedding_cache", "chunks", "_chunks", "_embeddings",
                     "embedding", "embeddings", "vector", "vectors"}
    filtered_props = {}
    if node.properties:
        for k, v in node.properties.items():
            if k in _HIDDEN_PROPS:
                continue
            # Skip large list/dict values that are likely embeddings
            if isinstance(v, list) and len(v) > 50:
                continue
            v_str = str(v)
            if len(v_str) > 500:
                v_str = v_str[:500] + "..."
            filtered_props[k] = v_str if len(str(v)) > 500 else v

    if format == "json":
        import json
        json_data = {
            "name": node.id,
            "label": node.label,
            "entity_type": node.entity_type,
            "description": node.description,
            "properties": filtered_props,
            "relationships": relationships,
        }
        # Use print() not console.print() to avoid ANSI codes
        print(json.dumps(json_data, indent=2, default=str))
    else:
        # Text output (original behavior)
        context_parts = [
            f"# {node.label} ({node.entity_type})",
            f"Description: {node.description}",
        ]

        if filtered_props:
            context_parts.append("Properties:")
            for k, v in filtered_props.items():
                v_str = str(v)
                if len(v_str) > 200:
                    v_str = v_str[:200] + "..."
                context_parts.append(f"  {k}: {v_str}")

        if neighbors:
            context_parts.append(f"Connected to: {', '.join(neighbors)}")
            for rel_info in relationships[:5]:
                context_parts.append(
                    f"  -> {rel_info['relationship']} -> {rel_info['target_label']}: "
                    f"{rel_info['target_description'][:100]}"
                )

        console.print("\n".join(context_parts))


@app.command()
def inspect(
    config: str = typer.Option("graqle.yaml", "--config", "-c"),
    stats: bool = typer.Option(False, "--stats", help="Show graph statistics"),
) -> None:
    """Inspect the GraQle — show nodes, edges, stats."""
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    graph = _load_graph(cfg)
    if graph is None:
        console.print("[yellow]No graph loaded.[/yellow]")
        return

    if stats:
        s = graph.stats
        console.print(f"{BRAND_NAME} Stats")
        console.print(f"  Nodes: {s.total_nodes}")
        console.print(f"  Edges: {s.total_edges}")
        console.print(f"  Avg degree: {s.avg_degree:.1f}")
        console.print(f"  Density: {s.density:.3f}")
        console.print(f"  Components: {s.connected_components}")
        console.print(f"  Hub nodes: {', '.join(s.hub_nodes)}")
    else:
        console.print(f"{BRAND_NAME}: {graph}")
        for nid, node in list(graph.nodes.items())[:20]:
            console.print(f"  [{node.entity_type}] {nid}: {node.label} (degree={node.degree})")
        if len(graph.nodes) > 20:
            console.print(f"  ... and {len(graph.nodes) - 20} more nodes")


@app.command()
@requires_package("graq serve")
def serve(
    config: str = typer.Option("graqle.yaml", "--config", "-c"),
    host: str = typer.Option("0.0.0.0", "--host", "-h", help="Bind host"),
    port: int = typer.Option(8000, "--port", "-p", help="Bind port"),
    workers: int = typer.Option(1, "--workers", "-w", help="Number of workers"),
    reload: bool = typer.Option(False, "--reload", help="Auto-reload on changes"),
    read_only: bool = typer.Option(False, "--read-only", help="Read-only mode: disables /learn and /reload endpoints"),
) -> None:
    """Start the GraQle API server.

    Use --read-only to disable mutation endpoints (/learn, /reload).
    This is useful for multi-agent setups where only one agent should write.
    """
    missing = []
    try:
        import uvicorn  # noqa: F401
    except ImportError:
        missing.append("uvicorn")
    try:
        import fastapi  # noqa: F401
    except ImportError:
        missing.append("fastapi")
    if missing:
        console.print(
            f"[red]Missing server dependencies: {', '.join(missing)}[/red]\n"
            "\n"
            "  Install with:\n"
            "    [cyan]pip install 'graqle\\[server]'[/cyan]\n"
            "\n"
            "  This installs: uvicorn, fastapi, httptools, uvloop (unix)\n"
        )
        raise typer.Exit(1)

    # The API server is a proprietary backend, excluded from the Community wheel.
    # Resolve it up front so a missing backend reaches the edition guard with a clean
    # message, even under --reload/--workers where uvicorn imports it in a subprocess.
    import importlib.util

    if importlib.util.find_spec("graqle.server.app") is None:
        raise ModuleNotFoundError(
            "No module named 'graqle.server.app'", name="graqle.server.app"
        )

    # Forward config path and CWD to uvicorn factory subprocess via env vars
    import pathlib
    os.environ["GRAQLE_CONFIG_PATH"] = str(pathlib.Path(config).resolve())
    os.environ["GRAQLE_SERVE_CWD"] = str(pathlib.Path.cwd())
    os.environ["GRAQLE_SERVE_HOST"] = host
    if read_only:
        os.environ["GRAQLE_READ_ONLY"] = "1"

    console.print(f"{BRAND_NAME} Server starting on {host}:{port}")
    if read_only:
        console.print("[yellow]  Read-only mode: /learn and /reload endpoints disabled[/yellow]")
    uvicorn.run(
        "graqle.server.app:create_app",
        host=host,
        port=port,
        workers=workers,
        reload=reload,
        factory=True,
    )


@app.command()
def studio(
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host"),
    port: int = typer.Option(8888, "--port", "-p", help="Bind port"),
    no_browser: bool = typer.Option(False, "--no-browser", help="Don't auto-open browser"),
) -> None:
    """Launch GraQle Studio — local visual dashboard.

    \b
    Opens an interactive dashboard at http://127.0.0.1:8888/studio/ with:
      - Graph explorer (D3 force-directed visualization)
      - Live reasoning view (SSE streaming)
      - Metrics dashboard (tokens, cost, ROI)
      - Settings & Neo4j status

    \b
    Examples:
        graq studio
        graq studio --port 9000
        graq studio --no-browser
    """
    try:
        import uvicorn
    except ImportError:
        console.print(
            "[red]Server dependencies not installed.[/red]\n"
            "\n"
            "  Install with:\n"
            "    [cyan]pip install 'graqle\\[studio]'[/cyan]\n"
            "\n"
            "  This installs: uvicorn, fastapi, jinja2\n"
        )
        raise typer.Exit(1)

    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    # Load graph
    graph = _load_graph(cfg)

    # Load metrics engine if available
    metrics = None
    try:
        from graqle.metrics.engine import MetricsEngine
        metrics = MetricsEngine()
    except Exception:
        pass

    console.print(f"{BRAND_NAME} Studio — Graphs that think")
    console.print()
    console.print("  [yellow]⚠  This is the lightweight built-in Studio (Jinja2/HTMX).[/yellow]")
    console.print("  [yellow]   For the full Studio experience with Intelligence, Governance,[/yellow]")
    console.print("  [yellow]   DRACE radar, and rich graph filters, use:[/yellow]")
    console.print()
    console.print("     [cyan]graq serve --port 8077[/cyan]   ← start the API backend")
    console.print("     [cyan]graqle.com/dashboard[/cyan]     ← open the modern Studio")
    console.print("     [dim]Or run npm run dev in the studio frontend/ for local development[/dim]")
    console.print()
    if graph:
        console.print(f"  Graph: {len(graph.nodes)} nodes, {len(graph.edges)} edges")
    else:
        console.print("  [yellow]No graph loaded — dashboard will show empty state[/yellow]")

    # Build FastAPI app with studio mounted
    from fastapi import FastAPI

    # WS-C C1: the Studio dashboard is a proprietary backend, excluded from the
    # Community wheel. Degrade gracefully instead of a raw ModuleNotFoundError.
    try:
        from graqle.studio.app import mount_studio
    except ModuleNotFoundError as exc:
        from graqle.cli._edition_guard import _is_proprietary_absence, _degrade_message

        if _is_proprietary_absence(exc) is not None:
            console.print(_degrade_message(exc.name or "graqle.studio", "graq studio"))
            raise typer.Exit(code=2) from None
        raise

    app_instance = FastAPI(title="GraQle Studio", version="0.11.0")

    state = {
        "graph": graph,
        "config": cfg,
        "metrics": metrics,
    }
    mount_studio(app_instance, state)

    url = f"http://{host}:{port}/studio/"
    console.print(f"  URL: [bold]{url}[/bold]")

    # Auto-open browser
    if not no_browser:
        import threading
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    uvicorn.run(app_instance, host=host, port=port, log_level="info")


@app.command()
def bench(
    config: str = typer.Option("graqle.yaml", "--config", "-c"),
    queries: int = typer.Option(5, "--queries", "-n", help="Number of test queries"),
    max_rounds: int = typer.Option(3, "--max-rounds", "-r", help="Max rounds per query"),
) -> None:
    """Run a performance benchmark on sample queries."""
    import asyncio
    import time
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    graph = _load_graph(cfg)
    if graph is None:
        console.print("[yellow]No graph loaded. Run 'graq scan --repo .' first.[/yellow]")
        return

    backend = _create_backend_from_config(cfg)

    # Fail fast: verify backend can actually respond before running N queries
    if hasattr(backend, "is_fallback") and backend.is_fallback:
        console.print(f"[red]Backend unavailable: {getattr(backend, 'fallback_reason', 'unknown')}[/red]")
        console.print("[yellow]Fix the backend configuration before running benchmarks.[/yellow]")
        raise typer.Exit(1)

    graph.set_default_backend(backend)

    # Quick smoke test — one query to catch errors early
    try:
        smoke = asyncio.run(graph.areason("smoke test", max_rounds=1))
    except Exception as e:
        console.print(f"[red]Backend error: {e}[/red]")
        console.print("[yellow]Fix the backend before running benchmarks. Run 'graq doctor' for help.[/yellow]")
        raise typer.Exit(1)

    test_queries = [
        f"Test query {i}: analyze the relationships in this graph"
        for i in range(queries)
    ]

    console.print(f"[cyan]Benchmarking {queries} queries, {max_rounds} max rounds...[/cyan]")

    # W3 (ADR-245): benchmarking is tooling, not user reasoning — internal=True so a
    # 50-query bench never burns (or hard-blocks on) a free contributor's quota.
    # Run queries sequentially with fail-fast: stop on first backend error
    start = time.perf_counter()
    results = []
    for i, q in enumerate(test_queries):
        try:
            r = asyncio.run(graph.areason(q, max_rounds=max_rounds, internal=True))
            results.append(r)
        except Exception as e:
            console.print(f"\n[red]Query {i + 1}/{queries} failed: {e}[/red]")
            console.print(
                "[yellow]Stopping benchmark early — backend is misconfigured or unavailable.[/yellow]"
            )
            console.print("[yellow]Run 'graq doctor' to diagnose the issue.[/yellow]")
            raise typer.Exit(1)
    elapsed = time.perf_counter() - start

    if not results:
        console.print("[yellow]No results returned. Backend may have failed silently.[/yellow]")
        raise typer.Exit(1)

    # Report
    avg_conf = sum(r.confidence for r in results) / len(results)
    avg_rounds = sum(r.rounds_completed for r in results) / len(results)
    total_cost = sum(r.cost_usd for r in results)

    console.print("\n[bold green]Benchmark Results[/bold green]")
    console.print(f"  Queries: {queries}")
    console.print(f"  Total time: {elapsed:.2f}s")
    console.print(f"  Avg per query: {elapsed / queries * 1000:.0f}ms")
    console.print(f"  Avg confidence: {avg_conf:.0%}")
    console.print(f"  Avg rounds: {avg_rounds:.1f}")
    console.print(f"  Total cost: ${total_cost:.4f}")
    console.print(f"  Nodes in graph: {len(graph)}")


@app.command()
def validate(
    config: str = typer.Option("graqle.yaml", "--config", "-c"),
    graph_path: str = typer.Option(None, "--graph", "-g", help="Path to JSON graph file"),
    fix: bool = typer.Option(False, "--fix", help="Auto-enrich empty descriptions from metadata"),
) -> None:
    """Validate knowledge graph quality for reasoning.

    Checks that nodes have descriptions so agents can reason effectively.
    Use --fix to auto-enrich empty nodes from their metadata/properties.

    \b
    Examples:
        graq validate
        graq validate --graph my_kg.json --fix
    """
    from pathlib import Path

    from graqle.config.settings import GraqleConfig
    from graqle.core.graph import Graqle

    if graph_path and Path(graph_path).exists():
        graph = Graqle.from_json(graph_path)
    else:
        # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
        from graqle.config._resolver_compat import load_via_resolver_or_legacy
        cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()
        graph = _load_graph(cfg)

    if graph is None:
        console.print("[red]No graph found. Provide --graph or set up graqle.yaml[/red]")
        raise typer.Exit(1)

    report = graph.validate()

    # Display report
    score = report["quality_score"]
    color = "green" if score >= 70 else "yellow" if score >= 40 else "red"
    console.print("\n[bold]KG Quality Report[/bold]")
    console.print(f"  Nodes: {report['total_nodes']} | Edges: {report['total_edges']}")
    console.print(f"  With descriptions: {report['nodes_with_descriptions']}")
    console.print(f"  Without descriptions: {report['nodes_without_descriptions']}")
    console.print(f"  Avg description length: {report['avg_description_length']} chars")

    # Chunk coverage (if available from updated validate())
    if "nodes_with_chunks" in report:
        chunk_pct = report.get("chunk_coverage_pct", 0)
        cc = "green" if chunk_pct >= 80 else "yellow" if chunk_pct >= 50 else "red"
        console.print(f"  With chunks: {report['nodes_with_chunks']} | "
                      f"Without chunks: {report['nodes_without_chunks']}")
        console.print(f"  Total chunks: {report['total_chunks']} | "
                      f"Chunk coverage: [{cc}]{chunk_pct}%[/{cc}]")

    console.print(f"  Quality score: [{color}]{score}/100[/{color}]")

    if report["warnings"]:
        console.print("\n[yellow]Warnings:[/yellow]")
        for w in report["warnings"]:
            console.print(f"  ! {w}")

    if fix and report["nodes_without_descriptions"] > 0:
        console.print("\n[cyan]Auto-enrichment already applied during load.[/cyan]")
        console.print("To improve quality further, add rich descriptions to your KG nodes.")

    if score >= 70:
        console.print("\n[green]KG is ready for reasoning.[/green]")
    elif score >= 40:
        console.print("\n[yellow]KG quality is moderate. Consider enriching node descriptions.[/yellow]")
    else:
        console.print("\n[red]KG quality is low. Agents will produce poor reasoning.[/red]")
        console.print("[red]Add descriptions to your nodes before running queries.[/red]")


@app.command()
def version() -> None:
    """Show GraQle version."""
    from graqle.__version__ import __version__
    console.print(f"{BRAND_NAME} v{__version__}")


# ---------------------------------------------------------------------------
# Ontology subcommand group: graq ontology generate / detect
# ---------------------------------------------------------------------------

ontology_app = typer.Typer(
    name="ontology",
    help="Ontology tools — detect domain, generate schema, validate graph.",
    no_args_is_help=True,
)
app.add_typer(ontology_app, name="ontology")


@ontology_app.command("detect")
def ontology_detect(
    path: str = typer.Argument(".", help="Project root to analyze"),
) -> None:
    """Detect the domain of a codebase and show domain profile."""
    from pathlib import Path

    from graqle.ontology.domain_detector import detect_domain

    root = Path(path).resolve()
    profile = detect_domain(root)

    console.print("[bold cyan]Domain Profile[/bold cyan]")
    console.print(f"  Primary: [bold]{profile.primary_domain}[/bold] ({profile.confidence:.0%})")
    console.print(f"  Secondary: {', '.join(profile.secondary_domains[:5])}")
    console.print(f"  Language: {profile.language} | Frameworks: {', '.join(profile.frameworks[:5])}")
    console.print(f"  Frontend: {'yes' if profile.has_frontend else 'no'} | "
                  f"Backend: {'yes' if profile.has_backend else 'no'} | "
                  f"ML: {'yes' if profile.has_ml else 'no'} | "
                  f"CI/CD: {'yes' if profile.has_ci_cd else 'no'}")
    console.print(f"  Docker: {'yes' if profile.has_docker else 'no'} | "
                  f"K8s: {'yes' if profile.has_kubernetes else 'no'} | "
                  f"Serverless: {'yes' if profile.has_serverless else 'no'} | "
                  f"Tests: {'yes' if profile.has_tests else 'no'}")


@ontology_app.command("generate")
def ontology_generate(
    path: str = typer.Argument(".", help="Project root to analyze"),
    api_key: str = typer.Option(
        None, "--api-key", help="API key for LLM ontology generation",
    ),
    model: str = typer.Option(
        "claude-sonnet-4-6", "--model", "-m",
        help="Model for ontology generation (best LLM recommended)",
    ),
    output: str = typer.Option(
        None, "--output", "-o", help="Save ontology to JSON file",
    ),
) -> None:
    """Generate a domain-specific ontology using LLM analysis.

    Detects the project domain and uses Claude Sonnet (or specified model)
    to generate comprehensive node types and edge types.

    \b
    Examples:
        graq ontology generate
        graq ontology generate --api-key sk-... --output ontology.json
    """
    import json as json_lib
    import os
    from pathlib import Path

    from graqle.ontology.domain_detector import auto_ontology
    from graqle.ontology.schema import get_all_edge_types, get_all_node_types

    root = Path(path).resolve()
    ont_key = api_key or os.environ.get("ANTHROPIC_API_KEY")

    console.print("[bold cyan]Generating Domain Ontology[/bold cyan]")

    node_shapes, edge_shapes = auto_ontology(root, api_key=ont_key, register=True)

    console.print(f"  Generated [green]{len(node_shapes)}[/green] node types, "
                  f"[green]{len(edge_shapes)}[/green] edge types")
    console.print(f"  Total registered: {len(get_all_node_types())} node types, "
                  f"{len(get_all_edge_types())} edge types")

    if output:
        out_data = {
            "node_types": [
                {"type": s.node_type, "description": s.description,
                 "properties": [p.name for p in s.properties]}
                for s in node_shapes
            ],
            "edge_types": [
                {"type": s.edge_type, "description": s.description,
                 "sources": s.valid_source_types, "targets": s.valid_target_types}
                for s in edge_shapes
            ],
        }
        Path(output).write_text(
            json_lib.dumps(out_data, indent=2), encoding="utf-8",
        )
        console.print(f"  Saved to [bold]{output}[/bold]")


@ontology_app.command("from-text")
def ontology_from_text(
    file: str = typer.Argument(..., help="Text/regulation file to generate ontology from"),
    domain: str = typer.Option("auto", "--domain", "-d", help="Domain name"),
    output: str = typer.Option(None, "--output", "-o", help="Save to JSON"),
) -> None:
    """Generate OWL + SHACL ontology from a regulatory/governance text file.

    Uses Innovation #8 (OntologyGenerator) — reads a document once with a
    high-end LLM and generates structured semantic constraints.

    \b
    Example:
        graq ontology from-text regulations/eu_ai_act.txt --domain eu_ai_act
    """
    import asyncio
    import json as json_lib
    import os
    from pathlib import Path

    file_path = Path(file)
    if not file_path.exists():
        console.print(f"[red]File not found: {file}[/red]")
        raise typer.Exit(1)

    text = file_path.read_text(encoding="utf-8", errors="ignore")
    domain_name = domain if domain != "auto" else file_path.stem

    console.print("[bold cyan]OntologyGenerator[/bold cyan] — Innovation #8")
    console.print(f"  Document: {file_path.name} ({len(text):,} chars)")
    console.print(f"  Domain: {domain_name}")

    # Try to use Anthropic backend
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        console.print("[red]ANTHROPIC_API_KEY required for ontology generation[/red]")
        raise typer.Exit(1)

    try:
        from graqle.backends.anthropic_backend import AnthropicBackend
        backend = AnthropicBackend(model="claude-sonnet-4-6", api_key=api_key)
    except ImportError:
        # Fallback to mock for structure demo
        from graqle.backends.mock import MockBackend
        backend = MockBackend()

    from graqle.ontology.ontology_generator import OntologyGenerator
    generator = OntologyGenerator(backend=backend)

    console.print("  Generating... (one-time LLM call)")
    owl, constraints = asyncio.run(
        generator.generate_from_text(text, domain_name)
    )

    console.print(f"  [green]Generated: {len(owl)} types, {len(constraints)} constraints[/green]")
    console.print(f"  Cost: ${generator.generation_cost:.4f}")

    if output:
        out_data = {
            "owl_hierarchy": owl,
            "semantic_constraints": OntologyGenerator.constraints_to_dict(constraints),
        }
        Path(output).write_text(
            json_lib.dumps(out_data, indent=2), encoding="utf-8",
        )
        console.print(f"  Saved to [bold]{output}[/bold]")
    else:
        for etype, parent in list(owl.items())[:10]:
            console.print(f"    {etype} -> {parent}")
        if len(owl) > 10:
            console.print(f"    ... and {len(owl) - 10} more")


@app.command("impact")
def impact_command(
    component: str = typer.Argument(..., help="Component/node to analyze impact for"),
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    change_type: str = typer.Option("modify", "--change-type", "-t", help="Type of change: modify, add, remove, deploy"),
    depth: int = typer.Option(3, "--depth", "-d", help="Max BFS depth for impact traversal"),
    code_only: bool = typer.Option(False, "--code-only", help="Filter out non-code nodes (DOCUMENT, SECTION, CHUNK, Directory, etc.)"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Trace downstream impact of changing a component.

    Shows which components are affected and their risk level.
    CLI equivalent of the graq_impact MCP tool.

    \b
    Examples:
        graq impact handler.py
        graq impact auth_service --change-type remove
        graq impact "graqle.core.graph" --json
    """
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    graph = _load_graph(cfg)
    if graph is None:
        console.print("[red]No graph found. Run 'graq scan repo .' first.[/red]")
        raise typer.Exit(1)

    # Find the component node (exact, substring, fuzzy)
    node = graph.nodes.get(component)
    if node is None:
        matches = [nid for nid in graph.nodes if component.lower() in nid.lower()]
        if matches:
            node = graph.nodes[matches[0]]
        else:
            import difflib
            close = difflib.get_close_matches(
                component.lower(), [nid.lower() for nid in graph.nodes], n=3, cutoff=0.4
            )
            if close:
                lower_to_orig = {nid.lower(): nid for nid in graph.nodes}
                suggestions = [lower_to_orig[c] for c in close]
                console.print(f"[yellow]'{component}' not found. Did you mean: {', '.join(suggestions)}[/yellow]")
            else:
                console.print(f"[red]Component '{component}' not found in graph.[/red]")
            raise typer.Exit(1)

    # BFS impact traversal
    visited: dict[str, int] = {node.id: 0}
    queue = [node.id]
    impact_nodes: list[dict] = []

    while queue:
        current_id = queue.pop(0)
        current_depth = visited[current_id]
        if current_depth >= depth:
            continue
        neighbors = graph.get_neighbors(current_id)
        for nid in neighbors:
            if nid not in visited:
                visited[nid] = current_depth + 1
                queue.append(nid)
                n = graph.nodes[nid]
                impact_nodes.append({
                    "id": nid, "label": n.label, "type": n.entity_type,
                    "depth": current_depth + 1,
                })

    # Filter non-code nodes if --code-only
    _NON_CODE_TYPES = frozenset({
        "Document", "DOCUMENT", "Section", "SECTION", "Chunk", "CHUNK",
        "Paragraph", "PARAGRAPH", "Directory", "Config", "EnvVar",
        "DatabaseModel", "DockerService", "CIPipeline",
    })
    total_before_filter = len(impact_nodes)
    if code_only:
        impact_nodes = [n for n in impact_nodes if n["type"] not in _NON_CODE_TYPES]

    # Risk assessment
    risk_scores = {"remove": 3, "deploy": 2, "modify": 1, "add": 0.5}
    base_risk = risk_scores.get(change_type, 1)
    risk_level = "low"
    if len(impact_nodes) > 10 or base_risk >= 2:
        risk_level = "high"
    elif len(impact_nodes) > 5 or base_risk >= 1.5:
        risk_level = "medium"

    if json_output:
        import json
        result = {
            "component": node.id,
            "change_type": change_type,
            "risk_level": risk_level,
            "impacted_count": len(impact_nodes),
            "impacted": impact_nodes,
        }
        if code_only:
            result["filtered_out"] = total_before_filter - len(impact_nodes)
        print(json.dumps(result, indent=2, default=str))
    else:
        risk_color = {"low": "green", "medium": "yellow", "high": "red"}[risk_level]
        console.print(f"[bold cyan]Impact Analysis[/bold cyan] — {node.label}")
        console.print(f"  Change type: {change_type} | Risk: [{risk_color}]{risk_level}[/{risk_color}]")
        console.print(f"  Affected components: {len(impact_nodes)}")
        if code_only and total_before_filter != len(impact_nodes):
            console.print(f"  [dim](filtered {total_before_filter - len(impact_nodes)} non-code nodes)[/dim]")
        if impact_nodes:
            console.print()
            for imp in impact_nodes[:20]:
                indent = "  " * imp["depth"]
                console.print(f"  {indent}{imp['label']} ({imp['type']}) — depth {imp['depth']}")
            if len(impact_nodes) > 20:
                console.print(f"  ... and {len(impact_nodes) - 20} more")


@app.command("preflight")
def preflight_command(
    action: str = typer.Argument(..., help="What you're about to do"),
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    files: list[str] = typer.Option(None, "--file", "-f", help="Files being changed (repeatable)"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Run a governance preflight check before making changes.

    Returns relevant lessons, past mistakes, and safety warnings.
    CLI equivalent of the graq_preflight MCP tool.

    \b
    Examples:
        graq preflight "modify auth middleware"
        graq preflight "deploy to production" --file handler.py --file config.py
        graq preflight "database migration" --json
    """
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    graph = _load_graph(cfg)

    report: dict = {
        "action": action,
        "files": files or [],
        "warnings": [],
        "lessons": [],
        "safety_boundaries": [],
        "risk_level": "low",
    }

    if graph is None:
        report["warnings"].append("No knowledge graph loaded — preflight is limited.")
    else:
        # Search for related lessons/safety nodes
        search_text = action + " " + " ".join(files or [])
        for node in graph.nodes.values():
            if node.entity_type not in ("LESSON", "MISTAKE", "SAFETY", "SAFETY_BOUNDARY", "ADR", "DECISION"):
                continue
            node_text = f"{node.id} {node.label} {node.description}".lower()
            if any(word in node_text for word in search_text.lower().split() if len(word) > 3):
                severity = node.properties.get("severity", "medium") if node.properties else "medium"
                hit_count = node.properties.get("hit_count", 0) if node.properties else 0
                entry = {
                    "id": node.id,
                    "label": node.label,
                    "type": node.entity_type,
                    "severity": severity,
                    "description": node.description[:200],
                    "hit_count": hit_count,
                }
                if node.entity_type in ("SAFETY", "SAFETY_BOUNDARY"):
                    report["safety_boundaries"].append(entry)
                elif node.entity_type in ("ADR", "DECISION"):
                    if "adrs" not in report:
                        report["adrs"] = []
                    report["adrs"].append(entry)
                else:
                    report["lessons"].append(entry)

        # Check changed files against graph nodes
        for fpath in (files or []):
            fname = Path(fpath).stem.lower()
            for n in graph.nodes.values():
                node_text = f"{n.id} {n.label}".lower()
                if fname in node_text:
                    neighbors = graph.get_neighbors(n.id)
                    if neighbors:
                        report["warnings"].append(
                            f"'{fpath}' relates to '{n.label}' ({len(neighbors)} connections)"
                        )
                    break

        # Risk level
        n_critical = sum(1 for l in report["lessons"] if l.get("severity") in ("CRITICAL", "critical"))
        n_safety = len(report["safety_boundaries"])
        if n_critical > 0 or n_safety > 0:
            report["risk_level"] = "high"
        elif len(report["lessons"]) > 2 or len(report["warnings"]) > 2:
            report["risk_level"] = "medium"

    if json_output:
        import json
        print(json.dumps(report, indent=2, default=str))
    else:
        risk_color = {"low": "green", "medium": "yellow", "high": "red"}[report["risk_level"]]
        console.print(f"[bold cyan]Preflight Check[/bold cyan] — {action}")
        console.print(f"  Risk level: [{risk_color}]{report['risk_level']}[/{risk_color}]")

        if report["safety_boundaries"]:
            console.print("\n  [bold red]Safety Boundaries:[/bold red]")
            for s in report["safety_boundaries"]:
                hit_info = f" (hit {s['hit_count']}x)" if s.get("hit_count") else ""
                console.print(f"    ! {s['label']}{hit_info}: {s['description']}")

        if report.get("adrs"):
            console.print("\n  [bold magenta]Relevant ADRs/Decisions:[/bold magenta]")
            for a in report["adrs"]:
                console.print(f"    [{a.get('severity', 'medium')}] {a['id']}: {a['label']}")
                if a.get("description"):
                    console.print(f"      {a['description']}")

        if report["lessons"]:
            console.print("\n  [bold yellow]Relevant Lessons:[/bold yellow]")
            for l in report["lessons"]:
                sev = l.get("severity", "medium")
                hit_info = f" (hit {l['hit_count']}x)" if l.get("hit_count") else ""
                sev_color = {"CRITICAL": "red", "HIGH": "red", "MEDIUM": "yellow"}.get(sev.upper(), "dim")
                console.print(f"    [{sev_color}]{sev}[/{sev_color}] {l['id']}: {l['label']}{hit_info}")
                if l.get("description"):
                    console.print(f"      {l['description']}")

        if report["warnings"]:
            console.print("\n  [bold]Warnings:[/bold]")
            for w in report["warnings"]:
                console.print(f"    {w}")

        if not report["lessons"] and not report["warnings"] and not report["safety_boundaries"] and not report.get("adrs"):
            console.print("  [green]No issues found. Proceed with caution.[/green]")


@app.command("gate")
def gate_command(
    file_path: str = typer.Argument(..., help="File path being changed"),
    diff: str = typer.Option("", "--diff", "-d", help="Unified diff content to check"),
    content: str = typer.Option("", "--content", help="Full file content to check"),
    risk_level: str = typer.Option("LOW", "--risk", "-r", help="Risk level: LOW | MEDIUM | HIGH | CRITICAL"),
    impact_radius: int = typer.Option(0, "--impact-radius", "-i", help="Number of downstream consumers"),
    approved_by: str = typer.Option("", "--approved-by", help="Explicit approver (required for T3)"),
    justification: str = typer.Option("", "--justification", "-j", help="Reason for the change"),
    actor: str = typer.Option("", "--actor", help="Who is requesting this change"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    fail_on_block: bool = typer.Option(True, "--fail/--no-fail", help="Exit code 1 if gate blocks (default: True)"),
    sarif: bool = typer.Option(False, "--sarif", help="Output SARIF v2.1 format for GitHub Advanced Security"),
) -> None:
    """Run the governance gate on a diff or file content.

    Returns exit code 0 if the change passes, exit code 1 if blocked.
    Use in CI/CD to enforce governance before merging AI-generated code.

    \b
    Examples:
        graq gate src/auth.py --diff "$(git diff HEAD src/auth.py)"
        graq gate src/api.py --risk HIGH --impact-radius 12 --approved-by "lead-dev"
        graq gate src/core.py --content "$(cat src/core.py)" --json
        graq gate src/mod.py --sarif > results.sarif  # GitHub Advanced Security
    """
    import json as _json

    from graqle.core.governance import GovernanceConfig, GovernanceMiddleware

    cfg = GovernanceConfig()
    middleware = GovernanceMiddleware(cfg)
    gate = middleware.check(
        diff=diff,
        content=content,
        file_path=file_path,
        risk_level=risk_level.upper(),
        impact_radius=impact_radius,
        approved_by=approved_by,
        justification=justification,
        action="cli_gate",
        actor=actor,
    )

    if sarif:
        sarif_level = "error" if gate.blocked else ("warning" if gate.tier in ("T2", "T3") else "note")
        sarif_output = {
            "version": "2.1.0",
            "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
            "runs": [{
                "tool": {
                    "driver": {
                        "name": "graq-gate",
                        "version": "0.38.0",
                        "rules": [{
                            "id": f"GRAQ-GATE-{gate.tier}",
                            "name": f"GovernanceGate{gate.tier}",
                            "shortDescription": {"text": f"Governance gate tier {gate.tier}"},
                            "helpUri": "https://graqle.com/docs/governance",
                        }],
                    }
                },
                "results": [{
                    "ruleId": f"GRAQ-GATE-{gate.tier}",
                    "level": sarif_level,
                    "message": {"text": gate.reason},
                    "locations": [{"physicalLocation": {"artifactLocation": {"uri": file_path}}}],
                    "properties": {
                        "gate_score": gate.gate_score,
                        "tier": gate.tier,
                        "blocked": gate.blocked,
                        "requires_approval": gate.requires_approval,
                    },
                }],
            }],
        }
        console.print(_json.dumps(sarif_output, indent=2))
        if gate.blocked and fail_on_block:
            raise typer.Exit(code=1)
        return

    if json_output:
        console.print(_json.dumps(gate.to_dict(), indent=2))
        if gate.blocked and fail_on_block:
            raise typer.Exit(code=1)
        return

    tier_colors = {"TS-BLOCK": "red", "T3": "red", "T2": "yellow", "T1": "green"}
    tier_color = tier_colors.get(gate.tier, "white")

    if gate.blocked:
        console.print(f"\n  [bold red]BLOCKED[/bold red] [{tier_color}]{gate.tier}[/{tier_color}] gate_score={gate.gate_score:.2f}")
        console.print(f"  {gate.reason}")
        for w in gate.warnings:
            console.print(f"  [yellow]⚠[/yellow] {w}")
        if gate.requires_approval:
            console.print("\n  [bold]To proceed:[/bold] re-run with --approved-by <approver> --justification <reason>")
    else:
        console.print(f"\n  [bold green]PASS[/bold green] [{tier_color}]{gate.tier}[/{tier_color}] gate_score={gate.gate_score:.2f}")
        console.print(f"  {gate.reason}")
        for w in gate.warnings:
            console.print(f"  [yellow]⚠[/yellow] {w}")
        if gate.bypass_allowed:
            console.print("  [dim]Bypass recorded in audit trail.[/dim]")

    if gate.blocked and fail_on_block:
        raise typer.Exit(code=1)


def _probe_python_interpreter() -> str:
    """Return a working Python 3 interpreter command string for the gate hook.

    Tries, in order:
      1. ``sys.executable`` — the Python currently running the SDK
      2. ``python3``
      3. ``python``
      4. ``py -3``

    Each candidate is probed with ``<cmd> -c "import sys; print(sys.version_info[0])"``.
    A 5-second timeout is applied per probe. Only candidates whose probe
    returns exit 0 AND stdout "3" are accepted. This skips the Windows Store
    Python stub (which prints a message to stderr and exits 106 when launched
    without a real installation).

    Fail-safe: if every candidate fails, returns ``sys.executable`` so the
    gate-install output is still a writable string. The caller should still
    run ``_gate_self_test()`` to confirm the gate actually enforces.
    """
    import subprocess
    candidates = [sys.executable, "python3", "python", "py -3"]
    for cand in candidates:
        if not cand:
            continue
        try:
            result = subprocess.run(
                cand.split() + ["-c", "import sys; print(sys.version_info[0])"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0 and result.stdout.strip() == "3":
                return cand
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            continue
    return sys.executable  # last-resort fallback


_VALID_GATE_TARGETS: tuple[str, ...] = ("claude", "vscode-extension", "all")


@app.command("gate-install")
def gate_install_command(
    path: str = typer.Argument(".", help="Project root directory"),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing gate files"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview without writing"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    fix_interpreter: bool = typer.Option(
        False,
        "--fix-interpreter",
        help="Re-probe the Python interpreter and rewrite the gate hook command in settings.json only (no other changes).",
    ),
    target: str = typer.Option(
        "claude",
        "--target",
        help="Gate target: claude (default) | vscode-extension | all. "
             "G5 Wave 2 Phase 7: vscode-extension scaffolds .vscode/ + .mcp.json.",
    ),
) -> None:
    """Install the GraQle governance gate for Claude Code and/or VS Code.

    Default target ``claude`` creates .claude/hooks/graqle-gate.py and
    .claude/settings.json so that Claude Code native tools (Read, Write,
    Edit, Bash, etc.) are blocked in favour of governed graq_* equivalents.

    G5 (Wave 2 Phase 7) adds ``--target=vscode-extension`` which scaffolds
    .vscode/{settings,tasks,extensions}.json and workspace-root .mcp.json
    for a GraQle-integrated VS Code workspace. Use ``--target=all`` to
    install both in one command.

    Safe to re-run: existing settings are merged, not overwritten. User
    keys always win on collision.
    The GraQle VS Code extension is never blocked (GRAQLE_CLIENT_MODE=vscode).

    \b
    Examples:
        graq gate-install                           # install Claude hooks
        graq gate-install --target=vscode-extension # scaffold .vscode/
        graq gate-install --target=all --force      # both, overwrite
        graq gate-install --dry-run                 # preview only
    """
    # G5: validate --target enum early
    if target not in _VALID_GATE_TARGETS:
        console.print(
            f"[red]Invalid --target value: {target!r}. "
            f"Must be one of: {', '.join(_VALID_GATE_TARGETS)}[/red]"
        )
        raise typer.Exit(1)

    # G5: vscode-extension target runs via helper and returns early.
    # (target="all" falls through; we run it at the end after Claude install.)
    if target == "vscode-extension":
        from pathlib import Path as _P
        _root = _P(path).resolve()
        if not _root.exists():
            console.print(f"[red]Path not found: {_root}[/red]")
            raise typer.Exit(1)
        from graqle.cli.commands.vscode_gate import install_vscode_extension_target
        _pkg_data = _P(__file__).parent.parent / "data" / "vscode_gate"
        _result = install_vscode_extension_target(
            _root, _pkg_data, force=force, dry_run=dry_run,
            interpreter_cmd=_probe_python_interpreter(),
        )
        if json_output:
            import json as _j
            console.print(_j.dumps(_result, indent=2))
        else:
            console.print(
                f"[bold]G5 vscode-extension {'(dry-run)' if dry_run else ''}[/bold]"
            )
            for action in _result.get("actions", []):
                status = action.get("status", "?")
                color = {
                    "ok": "green", "created": "green", "merged": "green",
                    "would-write": "yellow", "skipped": "dim",
                    "error": "red",
                }.get(status, "white")
                console.print(
                    f"  [{color}]{status:12s}[/{color}] {action.get('file', '?'):30s} "
                    f"{action.get('reason', '')}"
                )
        any_error = any(
            a.get("status") == "error" for a in _result.get("actions", [])
        )
        raise typer.Exit(1 if any_error else 0)

    import json as _json_mod
    import shutil
    from pathlib import Path

    root = Path(path).resolve()
    if not root.exists():
        console.print(f"[red]Path not found: {root}[/red]")
        raise typer.Exit(1)

    claude_dir = root / ".claude"
    hooks_dir = claude_dir / "hooks"
    gate_dst = hooks_dir / "graqle-gate.py"
    settings_dst = claude_dir / "settings.json"

    # Locate package data
    pkg_data = Path(__file__).parent.parent / "data" / "claude_gate"
    gate_src = pkg_data / "graqle-gate.py"
    settings_src = pkg_data / "settings.json"

    if not gate_src.exists():
        console.print("[red]Gate script not found in SDK package data.[/red]")
        console.print(f"[dim]Expected: {gate_src}[/dim]")
        raise typer.Exit(1)

    if not settings_src.exists():
        console.print("[red]Settings template not found in SDK package data.[/red]")
        console.print(f"[dim]Expected: {settings_src}[/dim]")
        raise typer.Exit(1)

    # ── Probe Python interpreter for the gate hook command ───────────
    interpreter_cmd = _probe_python_interpreter()

    # ── Read all inputs once (no TOCTOU) ──────────────────────────
    try:
        new_hook_config = _json_mod.loads(settings_src.read_text(encoding="utf-8"))
    except _json_mod.JSONDecodeError:
        console.print("[red]Corrupt settings template in SDK package data.[/red]")
        raise typer.Exit(1)

    # Substitute {{PYTHON_INTERPRETER}} inside the parsed dict so we never
    # have to worry about JSON-escaping backslashes in Windows interpreter
    # paths. Applies to any command string in the PreToolUse hooks.
    def _substitute_interpreter(cfg: dict) -> None:
        pre = cfg.get("hooks", {}).get("PreToolUse", [])
        for entry in pre if isinstance(pre, list) else []:
            if not isinstance(entry, dict):
                continue
            for h in entry.get("hooks", []) or []:
                if isinstance(h, dict) and isinstance(h.get("command"), str):
                    h["command"] = h["command"].replace(
                        "{{PYTHON_INTERPRETER}}", interpreter_cmd
                    )

    _substitute_interpreter(new_hook_config)

    existing_settings: dict = {}
    corrupt_existing = False
    if settings_dst.exists():
        try:
            existing_settings = _json_mod.loads(
                settings_dst.read_text(encoding="utf-8")
            )
        except _json_mod.JSONDecodeError:
            corrupt_existing = True

    # Structured field check (not fragile JSON-dump substring search)
    def _has_graqle_gate(hook_entry: object) -> bool:
        if not isinstance(hook_entry, dict):
            return False
        for h in hook_entry.get("hooks", []):
            if isinstance(h, dict) and "graqle-gate" in (h.get("command") or ""):
                return True
        return False

    existing_pre = existing_settings.get("hooks", {}).get("PreToolUse", [])
    already_installed = any(_has_graqle_gate(h) for h in existing_pre)

    # ── --fix-interpreter: rewrite only the hook command, leave the rest ──
    if fix_interpreter:
        if not settings_dst.exists():
            console.print(
                "[red]Cannot --fix-interpreter: no .claude/settings.json exists. "
                "Run 'graq gate-install' first.[/red]"
            )
            raise typer.Exit(1)
        rewritten = 0
        for entry in existing_settings.get("hooks", {}).get("PreToolUse", []):
            if not isinstance(entry, dict):
                continue
            for h in entry.get("hooks", []) or []:
                if isinstance(h, dict) and "graqle-gate" in (h.get("command") or ""):
                    h["command"] = f"{interpreter_cmd} .claude/hooks/graqle-gate.py"
                    rewritten += 1
        if rewritten == 0:
            console.print(
                "[yellow]No graqle-gate hooks found in settings.json to fix.[/yellow]"
            )
            raise typer.Exit(1)
        if dry_run:
            console.print(
                f"[yellow]DRY RUN[/yellow] would rewrite {rewritten} hook command(s) to: "
                f"[cyan]{interpreter_cmd}[/cyan]"
            )
            return
        tmp_path = settings_dst.with_suffix(".json.tmp")
        tmp_path.write_text(
            _json_mod.dumps(existing_settings, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(str(tmp_path), str(settings_dst))
        console.print(
            f"[green]Rewrote {rewritten} hook command(s) to use interpreter: "
            f"[cyan]{interpreter_cmd}[/cyan][/green]"
        )
        return

    # ── Compute actions ───────────────────────────────────────────
    actions: list[str] = []

    if gate_dst.exists() and not force:
        actions.append(f"SKIP {gate_dst.relative_to(root)} (exists, use --force)")
    else:
        verb = "OVERWRITE" if gate_dst.exists() else "CREATE"
        actions.append(f"{verb} {hooks_dir.relative_to(root)}/graqle-gate.py")

    if corrupt_existing:
        actions.append(f"BACKUP {settings_dst.relative_to(root)} (corrupt JSON)")

    if already_installed and not force:
        actions.append(f"SKIP {settings_dst.relative_to(root)} (gate already registered)")
    else:
        actions.append(f"MERGE {settings_dst.relative_to(root)} (add PreToolUse hook)")

    # ── Output (unified dry-run guard) ────────────────────────────
    if json_output:
        console.print(_json_mod.dumps({"actions": actions, "dry_run": dry_run}, indent=2))
    else:
        if dry_run:
            console.print("[bold yellow]DRY RUN[/bold yellow] — no files written\n")
        for a in actions:
            if a.startswith("CREATE") or a.startswith("MERGE"):
                icon = "[green]+[/green]"
            elif a.startswith("OVERWRITE"):
                icon = "[yellow]~[/yellow]"
            else:
                icon = "[dim]-[/dim]"
            console.print(f"  {icon} {a}")

    if dry_run:
        return

    # ── Write gate script ─────────────────────────────────────────
    hooks_dir.mkdir(parents=True, exist_ok=True)

    if not gate_dst.exists() or force:
        shutil.copy2(gate_src, gate_dst)
        try:
            gate_dst.chmod(0o755)
        except NotImplementedError:
            pass  # Windows
        except Exception as exc:
            console.print(
                f"[yellow]Warning: could not set executable bit: {exc}. "
                "The hook may not execute on Unix systems.[/yellow]"
            )

    # ── Write settings.json (atomic) ──────────────────────────────
    if not already_installed or force:
        # Backup valid existing file before overwrite
        if settings_dst.exists() and not corrupt_existing:
            backup = settings_dst.with_suffix(".json.bak")
            shutil.copy2(settings_dst, backup)

        if corrupt_existing:
            backup = settings_dst.with_suffix(".json.bak")
            shutil.copy2(settings_dst, backup)
            existing_settings = {}

        # Deep merge: preserve existing hooks, append ours
        existing_settings.setdefault("hooks", {}).setdefault("PreToolUse", [])

        # Remove old graqle-gate entries (for --force upgrades)
        existing_settings["hooks"]["PreToolUse"] = [
            h for h in existing_settings["hooks"]["PreToolUse"]
            if not _has_graqle_gate(h)
        ]

        # Append new config
        new_pre = new_hook_config.get("hooks", {}).get("PreToolUse", [])
        existing_settings["hooks"]["PreToolUse"].extend(new_pre)

        # Non-destructively merge the governance permission wall.
        # The template ships permissions.deny (hard block on native
        # write/exec tools) + permissions.allow (every graq_*/kogni_*).
        # User entries are preserved; ours are union-added (dedup, order
        # stable). This makes deny+allow the structural enforcement layer
        # behind the PreToolUse hook so first-time installs get 100% of
        # the GraQle governance behaviour, not just hook-level blocking.
        template_perms = new_hook_config.get("permissions", {})
        if isinstance(template_perms, dict) and template_perms:
            existing_perms = existing_settings.setdefault("permissions", {})
            if not isinstance(existing_perms, dict):
                existing_perms = {}
                existing_settings["permissions"] = existing_perms
            for bucket in ("deny", "allow", "ask"):
                tmpl_list = template_perms.get(bucket)
                if not isinstance(tmpl_list, list) or not tmpl_list:
                    continue
                cur = existing_perms.get(bucket)
                if not isinstance(cur, list):
                    cur = []
                seen = {x for x in cur if isinstance(x, str)}
                for item in tmpl_list:
                    if isinstance(item, str) and item not in seen:
                        cur.append(item)
                        seen.add(item)
                existing_perms[bucket] = cur

        # Atomic write via temp file + os.replace
        tmp_path = settings_dst.with_suffix(".json.tmp")
        tmp_path.write_text(
            _json_mod.dumps(existing_settings, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(str(tmp_path), str(settings_dst))

    # ── Gate self-test: synthesize a known-blocked Bash payload ─────
    # Verifies the installed hook actually fail-closes under the probed
    # interpreter. Catches broken installs (Windows Store Python stub,
    # missing dependencies, etc.) before the user runs Claude Code.
    import subprocess as _subprocess_mod
    test_payload = _json_mod.dumps({
        "tool_name": "Bash",
        "tool_input": {"command": "echo test"},
        "cwd": str(root),
    })
    try:
        self_test_result = _subprocess_mod.run(
            interpreter_cmd.split() + [str(gate_dst)],
            input=test_payload,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (_subprocess_mod.TimeoutExpired, FileNotFoundError, OSError) as exc:
        console.print(
            "[bold red]Gate install SELF-TEST FAILED[/bold red] "
            f"— could not run hook: {exc}"
        )
        console.print(
            "[yellow]The gate is installed but may not be enforcing. "
            "Try 'graq gate-install --fix-interpreter'.[/yellow]"
        )
        raise typer.Exit(1)

    if self_test_result.returncode != 2 or "GATE BLOCKED" not in (self_test_result.stderr or ""):
        console.print("[bold red]Gate install SELF-TEST FAILED[/bold red]")
        console.print(
            f"[dim]Expected exit=2 with 'GATE BLOCKED' on stderr. "
            f"Got exit={self_test_result.returncode}. "
            f"Stderr snippet: {(self_test_result.stderr or '')[:200]!r}[/dim]"
        )
        console.print(
            "[yellow]The gate is installed but is not enforcing. "
            "Try 'graq gate-install --fix-interpreter' or "
            "'graq gate-install --force'.[/yellow]"
        )
        raise typer.Exit(1)

    console.print(
        "\n[bold green]Governance gate installed.[/bold green] "
        "Claude Code native tools are now routed through GraQle.\n"
        f"[dim]Interpreter: {interpreter_cmd}  |  self-test: exit=2 GATE BLOCKED[/dim]\n"
        "[dim]Run 'graq gate-install --dry-run' to verify. "
        "Remove .claude/hooks/graqle-gate.py to disable.[/dim]"
    )

    # G5 (Wave 2 Phase 7): --target=all also runs the vscode-extension
    # scaffolder after the Claude hooks succeed.
    if target == "all":
        from graqle.cli.commands.vscode_gate import install_vscode_extension_target
        _vs_pkg = Path(__file__).parent.parent / "data" / "vscode_gate"
        _vs_result = install_vscode_extension_target(
            root, _vs_pkg, force=force, dry_run=dry_run,
            interpreter_cmd=interpreter_cmd,
        )
        console.print(
            f"\n[bold]G5 vscode-extension {'(dry-run)' if dry_run else ''}[/bold]"
        )
        for action in _vs_result.get("actions", []):
            status = action.get("status", "?")
            color = {
                "ok": "green", "created": "green", "merged": "green",
                "would-write": "yellow", "skipped": "dim",
                "error": "red",
            }.get(status, "white")
            console.print(
                f"  [{color}]{status:12s}[/{color}] {action.get('file', '?'):30s} "
                f"{action.get('reason', '')}"
            )


@app.command("gate-status")
def gate_status_command(
    path: str = typer.Argument(".", help="Project root directory"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    run_self_test: bool = typer.Option(True, "--self-test/--no-self-test", help="Run self-test"),
) -> None:
    """Check the health of the installed governance gate.

    Reports whether the Claude Code governance gate hook is installed,
    the interpreter is valid, and the self-test passes.

    \b
    Examples:
        graq gate-status
        graq gate-status --json
        graq gate-status --no-self-test
    """
    import json as _json_mod
    import subprocess as _subprocess_mod
    from datetime import datetime, timezone
    from pathlib import Path

    root = Path(path).resolve()
    gate_path = root / ".claude" / "hooks" / "graqle-gate.py"
    settings_path = root / ".claude" / "settings.json"

    result: dict = {
        "installed": False, "enforcing": False, "interpreter": "",
        "interpreter_valid": False,
        "self_test": {"exit_code": -1, "stderr_snippet": "", "passed": False, "ran_at": ""},
        "hook_path": str(gate_path), "settings_path": str(settings_path),
    }

    if not gate_path.exists():
        if json_output:
            console.print(_json_mod.dumps(result, indent=2))
        else:
            console.print("[red]Gate NOT installed.[/red] Run 'graq gate-install' first.")
        raise typer.Exit(1)
    result["installed"] = True

    interpreter_cmd = ""
    if settings_path.exists():
        try:
            settings = _json_mod.loads(settings_path.read_text(encoding="utf-8"))
            for entry in settings.get("hooks", {}).get("PreToolUse", []):
                if not isinstance(entry, dict):
                    continue
                for h in entry.get("hooks", []) or []:
                    if isinstance(h, dict) and "graqle-gate" in (h.get("command") or ""):
                        interpreter_cmd = h["command"].split()[0]
                        break
                if interpreter_cmd:
                    break
        except Exception:
            pass
    if not interpreter_cmd:
        interpreter_cmd = _probe_python_interpreter()
    result["interpreter"] = interpreter_cmd

    try:
        r = _subprocess_mod.run(
            interpreter_cmd.split() + ["-c", "import sys; print(sys.version_info[0])"],
            capture_output=True, text=True, timeout=5,
        )
        result["interpreter_valid"] = r.returncode == 0 and r.stdout.strip() == "3"
    except Exception:
        result["interpreter_valid"] = False

    if run_self_test and result["interpreter_valid"]:
        test_payload = _json_mod.dumps({
            "tool_name": "Bash", "tool_input": {"command": "echo test"}, "cwd": str(root),
        })
        try:
            st = _subprocess_mod.run(
                interpreter_cmd.split() + [str(gate_path)],
                input=test_payload, capture_output=True, text=True, timeout=5,
            )
            result["self_test"] = {
                "exit_code": st.returncode,
                "stderr_snippet": (st.stderr or "")[:200],
                "passed": st.returncode == 2 and "GATE BLOCKED" in (st.stderr or ""),
                "ran_at": datetime.now(timezone.utc).isoformat(),
            }
        except Exception as exc:
            result["self_test"]["stderr_snippet"] = str(exc)[:200]

    result["enforcing"] = (
        result["installed"] and result["interpreter_valid"]
        and result["self_test"].get("passed", False)
    )

    if json_output:
        console.print(_json_mod.dumps(result, indent=2))
        raise typer.Exit(0 if result["enforcing"] else 1)

    if result["enforcing"]:
        console.print("[bold green]ENFORCING[/bold green] — gate installed and self-test passes.")
    elif result["installed"] and not result["interpreter_valid"]:
        console.print("[bold yellow]INSTALLED but interpreter invalid.[/bold yellow]")
        console.print("[yellow]Run 'graq gate-install --fix-interpreter' to fix.[/yellow]")
    elif result["installed"] and not result["self_test"].get("passed"):
        console.print("[bold yellow]INSTALLED but self-test FAILED.[/bold yellow]")
        console.print("[yellow]Run 'graq gate-install --force' to reinstall.[/yellow]")
    else:
        console.print("[red]NOT INSTALLED.[/red] Run 'graq gate-install'.")
    console.print(f"[dim]Interpreter: {interpreter_cmd} (valid={result['interpreter_valid']})[/dim]")
    raise typer.Exit(0 if result["enforcing"] else 1)


@app.command("lint-public")
def lint_public_command(
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Scan shipped files for forbidden internal references.

    \b
    Examples:
        graq lint-public
        graq lint-public --json
    """
    import json as _json_mod
    import re
    from pathlib import Path

    pkg = Path(__file__).resolve().parent.parent
    repo_root = pkg.parent
    exts = {".py", ".md", ".json", ".yaml", ".yml", ".toml"}
    # Build the pattern from fragments so the regex source code in this file
    # does not contain any of the literal tokens as contiguous strings (which
    # would cause the scanner to match itself — the self-reference trap).
    _frags = [
        r"\bTS-[1-4]\b", r"\bcrawlq\b", r"\btracegov\b",
        r"\bgraqle-studio\b", r"\bgraqle-vscode\b",
        r"\bADR-[0-9]+\b", r"\bTB-[A-Z][0-9]+\b", r"\bOT-[0-9]{3}\b",
        r"\bCG-[A-Z]+(?:-[0-9]+)?\b", r"\bBLOCKER-[0-9]+\b",
        "\\" + "$10/mo" + "nth", "pytest-xdist wor" + "kers",
    ]
    combined = re.compile("|".join(_frags))
    violations: list[dict] = []
    for p in sorted(pkg.rglob("*")):
        if not p.is_file() or p.suffix not in exts:
            continue
        try:
            content = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for match in combined.finditer(content):
            line_num = content[: match.start()].count("\n") + 1
            rel = p.relative_to(repo_root).as_posix()
            violations.append({"file": rel, "line": line_num, "match": match.group()})

    if json_output:
        console.print(_json_mod.dumps({"violations": violations, "count": len(violations)}, indent=2))
    else:
        if violations:
            console.print(f"[red]Found {len(violations)} forbidden strings:[/red]")
            for v in violations[:30]:
                console.print(f"  {v['file']}:{v['line']}: [yellow]{v['match']}[/yellow]")
        else:
            console.print("[green]Clean: 0 forbidden strings in shipped files.[/green]")
    raise typer.Exit(1 if violations else 0)


@app.command("safety-check")
def safety_check_command(
    component: str = typer.Argument(..., help="Component or file to safety-check"),
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    change_type: str = typer.Option("modify", "--change-type", "-t", help="Type of change"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    skip_reasoning: bool = typer.Option(False, "--skip-reasoning", help="Skip the reasoning step (faster, cheaper)"),
) -> None:
    """Combined safety check: impact → preflight → reasoning (if risk warrants).

    Chains three GraQle tools into a single pipeline to give a complete
    safety picture before making a change. Reasoning is only triggered
    if the preflight risk level is medium or high.

    \b
    Examples:
        graq safety-check graqle.cli.main
        graq safety-check handler.py --change-type remove
        graq safety-check "auth_middleware" --json
    """
    import asyncio
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    graph = _load_graph(cfg)
    if graph is None:
        console.print("[red]No graph found. Run 'graq scan repo .' first.[/red]")
        raise typer.Exit(1)

    combined: dict = {"component": component, "change_type": change_type}

    # ── Step 1: Impact Analysis ───────────────────────────────────────
    if not json_output:
        console.print("[bold cyan]Step 1/3:[/bold cyan] Impact Analysis...")

    node = graph.nodes.get(component)
    if node is None:
        matches = [nid for nid in graph.nodes if component.lower() in nid.lower()]
        if matches:
            node = graph.nodes[matches[0]]
    if node is None:
        console.print(f"[yellow]Component '{component}' not found in graph — skipping impact.[/yellow]")
        combined["impact"] = {"error": "component not found"}
    else:
        # BFS impact (code-only by default in safety-check)
        _NON_CODE = frozenset({
            "Document", "DOCUMENT", "Section", "SECTION", "Chunk", "CHUNK",
            "Paragraph", "PARAGRAPH", "Directory", "Config", "EnvVar",
            "DatabaseModel", "DockerService", "CIPipeline",
        })
        visited: dict[str, int] = {node.id: 0}
        queue = [node.id]
        impact_nodes: list[dict] = []
        while queue:
            current_id = queue.pop(0)
            current_depth = visited[current_id]
            if current_depth >= 3:
                continue
            neighbors = graph.get_neighbors(current_id)
            for nid in neighbors:
                if nid not in visited:
                    visited[nid] = current_depth + 1
                    queue.append(nid)
                    n = graph.nodes.get(nid)
                    if n and n.entity_type not in _NON_CODE:
                        impact_nodes.append({
                            "id": nid, "label": n.label, "type": n.entity_type,
                            "depth": current_depth + 1,
                        })
        combined["impact"] = {
            "affected_count": len(impact_nodes),
            "top_affected": impact_nodes[:10],
        }
        if not json_output:
            console.print(f"  Affected: {len(impact_nodes)} code components")

    # ── Step 2: Preflight Check ───────────────────────────────────────
    if not json_output:
        console.print("[bold cyan]Step 2/3:[/bold cyan] Preflight Check...")

    search_text = component
    lessons = []
    safety = []
    adrs = []
    for n in graph.nodes.values():
        if n.entity_type not in ("LESSON", "MISTAKE", "SAFETY", "SAFETY_BOUNDARY", "ADR", "DECISION"):
            continue
        node_text = f"{n.id} {n.label} {n.description}".lower()
        if any(word in node_text for word in search_text.lower().split() if len(word) > 3):
            entry = {
                "id": n.id, "label": n.label, "type": n.entity_type,
                "severity": n.properties.get("severity", "MEDIUM") if n.properties else "MEDIUM",
                "description": n.description[:200],
            }
            if n.entity_type in ("SAFETY", "SAFETY_BOUNDARY"):
                safety.append(entry)
            elif n.entity_type in ("ADR", "DECISION"):
                adrs.append(entry)
            else:
                lessons.append(entry)

    n_critical = sum(1 for l in lessons if l.get("severity", "").upper() in ("CRITICAL", "HIGH"))
    risk_level = "high" if n_critical > 0 or safety else "medium" if len(lessons) > 2 else "low"

    combined["preflight"] = {
        "risk_level": risk_level,
        "lessons": lessons[:5],
        "safety_boundaries": safety,
        "adrs": adrs[:3],
    }
    if not json_output:
        risk_color = {"low": "green", "medium": "yellow", "high": "red"}[risk_level]
        console.print(f"  Risk: [{risk_color}]{risk_level}[/{risk_color}] "
                      f"({len(lessons)} lessons, {len(safety)} safety, {len(adrs)} ADRs)")

    # ── Step 3: Reasoning (only if risk warrants it) ──────────────────
    combined["reasoning"] = None
    if not skip_reasoning and risk_level in ("medium", "high"):
        if not json_output:
            console.print("[bold cyan]Step 3/3:[/bold cyan] Reasoning (risk warrants deeper analysis)...")
        try:
            backend = _create_backend_from_config(cfg)
            graph.set_default_backend(backend)
            affected_labels = [n["label"] for n in impact_nodes[:5]] if "impact_nodes" in dir() else []
            question = (
                f"What are the risks of {change_type}ing {component}? "
                f"Affected components: {', '.join(affected_labels[:3]) if affected_labels else 'unknown'}. "
                f"Risk level: {risk_level}."
            )
            result = asyncio.run(graph.areason(question, max_rounds=2))
            combined["reasoning"] = {
                "answer": result.answer,
                "confidence": result.confidence,
                "cost_usd": result.cost_usd,
            }
            if not json_output:
                from rich.markup import escape as rich_escape
                console.print(f"  {rich_escape(result.answer[:300])}")
                # Same rule as `graq run`: no confidence figure on placeholder
                # output from the silent no-backend-configured fallback.
                _sc_conf = (
                    "not reported (no LLM configured)"
                    if getattr(backend, "is_fallback", False)
                    else f"{result.confidence:.0%}"
                )
                console.print(f"  [dim]Confidence: {_sc_conf} | Cost: ${result.cost_usd:.4f}[/dim]")
        except Exception as exc:
            combined["reasoning"] = {"error": str(exc)[:200]}
            if not json_output:
                console.print(f"  [yellow]Reasoning skipped: {exc}[/yellow]")
    elif not json_output:
        if skip_reasoning:
            console.print("[bold cyan]Step 3/3:[/bold cyan] Reasoning [dim](skipped by --skip-reasoning)[/dim]")
        else:
            console.print("[bold cyan]Step 3/3:[/bold cyan] Reasoning [green](skipped — low risk)[/green]")

    # ── Summary ───────────────────────────────────────────────────────
    combined["overall_risk"] = risk_level
    if json_output:
        import json
        print(json.dumps(combined, indent=2, default=str))
    else:
        risk_color = {"low": "green", "medium": "yellow", "high": "red"}[risk_level]
        console.print(f"\n[bold]Overall:[/bold] [{risk_color}]{risk_level.upper()}[/{risk_color}] risk")


@app.command("runtime")
def runtime_command(
    query: str = typer.Argument("", help="What to investigate (e.g., 'errors in BAMR-API')"),
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    source: str = typer.Option("auto", "--source", "-s", help="Log source: auto, cloudwatch, azure_monitor, cloud_logging, docker, file"),
    service: str = typer.Option(None, "--service", help="Filter to a specific service/Lambda name"),
    hours: float = typer.Option(6, "--hours", "-H", help="How far back to look"),
    severity: str = typer.Option("high", "--severity", help="Minimum severity: all, low, medium, high, critical"),
    ingest: bool = typer.Option(False, "--ingest", "-i", help="Ingest runtime events into the KG as RUNTIME_EVENT nodes"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
    env_only: bool = typer.Option(False, "--detect", help="Only detect environment, don't fetch logs"),
) -> None:
    """Fetch and classify runtime logs from your cloud environment.

    Auto-detects AWS CloudWatch, Azure Monitor, GCP Cloud Logging,
    or local Docker/file logs. Classifies errors, timeouts, throttles,
    and auth failures with severity levels.

    \b
    Examples:
        graq runtime                               # auto-detect, last 6h, high+ severity
        graq runtime --service BAMR-API --hours 2  # specific Lambda, last 2 hours
        graq runtime --source cloudwatch --ingest  # fetch + add to KG
        graq runtime --detect                      # just show detected environment
        graq runtime "auth failures" --severity all
    """
    import asyncio
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig
    from graqle.runtime.detector import detect_environment

    env = detect_environment()

    # Load config for region overrides and log group settings
    log_groups: list[str] = []
    log_paths: list[str] = []
    config_region: str | None = None
    config_region_source: str | None = None
    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    # Helper returns None on miss, preserving the prior cfg=None semantic when
    # neither the explicit config path nor the resolver discovers a yaml.
    cfg = load_via_resolver_or_legacy(config)
    if cfg is not None:
        if hasattr(cfg, "runtime"):
            for src in cfg.runtime.sources:
                if src.log_group:
                    log_groups.append(src.log_group)
                if src.log_path:
                    log_paths.append(src.log_path)
                if src.region:
                    config_region = src.region
                    config_region_source = "runtime.sources[].region"
        # Fall back to model.region from graqle.yaml (user's configured region)
        if not config_region and cfg.model.region:
            config_region = cfg.model.region
            config_region_source = "model.region"

    # Region priority: runtime source config > model config > boto3 auto-detect
    effective_region = config_region or env.region
    region_source = config_region_source or "boto3_session"

    if env_only:
        console.print("[bold cyan]Runtime Environment Detection[/bold cyan]")
        console.print(f"  Provider: [bold]{env.provider}[/bold] (confidence: {env.confidence:.0%})")
        console.print(f"  Detected region: {env.region or 'N/A'} (boto3_session)")
        if config_region and config_region != env.region:
            console.print(f"  Config region: [bold]{config_region}[/bold] ({config_region_source})")
        console.print(f"  [bold]Effective region: {effective_region}[/bold] (source: {region_source})")
        console.print(f"  Log sources: {', '.join(env.log_sources) or 'none'}")
        if env.details:
            for k, v in env.details.items():
                console.print(f"  {k}: {v}")
        if config_region and env.region and config_region != env.region:
            console.print(f"\n  [yellow]Note: boto3 detected {env.region} but config says {config_region}. "
                          f"Using {config_region} from {config_region_source}.[/yellow]")
        return

    from graqle.runtime.fetcher import create_fetcher
    from graqle.runtime.kg_builder import RuntimeKGBuilder

    if config_region and env.region and config_region != env.region:
        console.print(f"[yellow]  Note: auto-detected region ({env.region}) differs from configured region ({config_region}). Using configured.[/yellow]")

    provider = source if source != "auto" else env.provider
    fetcher = create_fetcher(
        provider,
        region=effective_region,
        log_groups=log_groups or None,
        log_paths=log_paths or None,
    )

    # Health check
    health = fetcher.health_check()
    if health.get("status") == "error":
        console.print(f"[red]Runtime source unavailable: {health.get('error', 'unknown')}[/red]")
        if health.get("hint"):
            console.print(f"[yellow]  Hint: {health['hint']}[/yellow]")
        raise typer.Exit(1)

    console.print(f"[bold cyan]GraQle Runtime[/bold cyan] — {env.provider} ({env.region or 'local'})")
    console.print(f"  Fetching last {hours}h | severity >= {severity} | service: {service or 'all'}")

    result = asyncio.run(
        fetcher.fetch(hours=hours, service=service, severity_filter=severity, max_events=100)
    )

    summary = RuntimeKGBuilder.summary(result)

    if json_output:
        import json as json_lib
        print(json_lib.dumps(summary, indent=2, default=str))
        return

    # Display results
    status_color = {"critical": "red", "warning": "yellow", "info": "cyan", "clean": "green"}
    color = status_color.get(summary["status"], "white")
    console.print(f"\n  Status: [{color}]{summary['status'].upper()}[/{color}]")
    console.print(f"  Events: {summary['total_events']} | Fetch: {summary['fetch_duration_ms']:.0f}ms")

    if summary.get("by_severity"):
        sev_parts = [f"{k}: {v}" for k, v in summary["by_severity"].items()]
        console.print(f"  Severity: {' | '.join(sev_parts)}")

    if summary.get("by_category"):
        console.print("\n  [bold]Categories:[/bold]")
        for cat, count in sorted(summary["by_category"].items(), key=lambda x: -x[1]):
            console.print(f"    {cat}: {count}")

    if summary.get("top_events"):
        console.print("\n  [bold]Top Events:[/bold]")
        for evt in summary["top_events"]:
            sev_c = "red" if evt["severity"] == "CRITICAL" else "yellow" if evt["severity"] == "HIGH" else "white"
            console.print(f"    [{sev_c}][{evt['severity']}][/{sev_c}] {evt['category']} in {evt['service']} ({evt['hits']}x)")
            console.print(f"      {evt['message'][:120]}")

    if result.errors:
        console.print("\n  [yellow]Errors during fetch:[/yellow]")
        for err in result.errors:
            console.print(f"    ! {err}")

    # Ingest into KG if requested
    if ingest and result.events:
        graph_path = "graqle.json"
        builder = RuntimeKGBuilder(graph_path=graph_path)
        ingest_result = builder.ingest_into_graph(result)
        if "error" in ingest_result:
            console.print(f"\n  [red]Ingest failed: {ingest_result['error']}[/red]")
        else:
            console.print(f"\n  [green]Ingested: {ingest_result['nodes_added']} nodes, {ingest_result['edges_added']} edges into {graph_path}[/green]")


@app.command("route")
def route_command(
    question: str = typer.Argument(..., help="The question to route"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Classify a question and recommend GraQle vs external tools.

    Smart router that tells you whether to use graq_reason, graq_impact,
    CloudWatch logs, grep, or git for a given investigation.

    \b
    Examples:
        graq route "what depends on handler.py?"
        graq route "why is the Lambda timing out?"
        graq route "when did we add CORS headers?"
    """
    from graqle.runtime.router import route_question

    rec = route_question(question, has_runtime=True)

    if json_output:
        import json as json_lib
        # ADR-154 shape B: recommended_tool + fallback_tools + rationale
        # merged with existing shape A for full compatibility
        out = rec.to_dict()
        out["recommended_tool"] = rec.graqle_tools[0] if rec.graqle_tools else ""
        out["fallback_tools"] = (
            rec.graqle_tools[1:] + (rec.external_tools or [])
            if rec.graqle_tools else rec.external_tools or []
        )
        out["rationale"] = rec.reasoning
        print(json_lib.dumps(out, indent=2))
        return

    priority_color = {"HIGH": "green", "MEDIUM": "yellow", "LOW": "red"}
    p_color = priority_color.get(rec.graqle_priority, "white")

    console.print("[bold cyan]Query Router[/bold cyan]")
    console.print(f"  Category: [bold]{rec.category}[/bold]")
    console.print(f"  GraQle priority: [{p_color}]{rec.graqle_priority}[/{p_color}]")
    console.print(f"  Strategy: [bold]{rec.recommendation}[/bold] (confidence: {rec.confidence:.0%})")

    if rec.graqle_tools:
        console.print(f"  GraQle tools: {', '.join(rec.graqle_tools)}")
    if rec.external_tools:
        console.print(f"  External tools: {', '.join(rec.external_tools)}")

    console.print(f"\n  [dim]{rec.reasoning}[/dim]")


@app.command()
def reason(
    query: str = typer.Argument("", help="The reasoning query (or use --batch with queries file)"),
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    graph_path: str = typer.Option(None, "--graph", "-g", help="Path to JSON graph file"),
    backend_name: str = typer.Option(None, "--backend", "-b", help="Backend: anthropic, bedrock, openai, ollama (default: from graqle.yaml)"),
    model: str = typer.Option(None, "--model", "-m", help="Model name (default: from graqle.yaml or qwen2.5:3b for ollama)"),
    region: str = typer.Option(None, "--region", help="AWS region for Bedrock (default: from graqle.yaml)"),
    host: str = typer.Option(None, "--host", help="Ollama/vLLM host URL"),
    max_rounds: int = typer.Option(3, "--max-rounds", "-r", help="Max message-passing rounds"),
    strategy: str = typer.Option(None, "--strategy", "-s", help="Activation strategy (default: from config, usually 'chunk')"),
    output_format: str = typer.Option("text", "--format", "-f", help="Output format: text, json"),
    batch: str = typer.Option(None, "--batch", help="Path to queries file (one query per line) for parallel batch reasoning"),
    max_concurrent: int = typer.Option(5, "--max-concurrent", help="Max concurrent queries in batch mode"),
) -> None:
    """Run reasoning query on the knowledge graph.

    \b
    Uses the backend configured in graqle.yaml by default.
    Override with --backend to test a specific provider.

    \b
    Examples:
        graq reason "what calls auth?"                     # uses graqle.yaml backend
        graq reason "query" --backend bedrock --region eu-central-1
        graq reason --batch queries.txt --max-concurrent 3  # parallel batch mode
    """
    import asyncio
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig
    from graqle.core.graph import Graqle

    if not query and not batch:
        console.print("[red]Provide a query argument or --batch <file>[/red]")
        raise typer.Exit(1)

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    # Load graph
    if graph_path and Path(graph_path).exists():
        graph = Graqle.from_json(graph_path, config=cfg)
    else:
        graph = _load_graph(cfg)
        if graph is None:
            console.print("[red]No graph found. Provide --graph path/to/graph.json[/red]")
            raise typer.Exit(1)

    # Use config strategy if not overridden by CLI flag
    strategy = strategy or cfg.activation.strategy

    # Resolve backend: CLI flags override graqle.yaml
    effective_backend = backend_name or cfg.model.backend
    effective_model = model or cfg.model.model
    effective_region = region or cfg.model.region

    if effective_backend == "ollama":
        effective_model = effective_model or "qwen2.5:3b"
        effective_host = host or cfg.model.host or "http://localhost:11434"

    # Create backend
    if effective_backend == "ollama":
        from graqle.backends.api import OllamaBackend
        backend = OllamaBackend(model=effective_model, host=effective_host)
    else:
        # Use the unified _create_backend_from_config with overrides
        if backend_name:
            cfg.model.backend = backend_name
        if model:
            cfg.model.model = model
        if region:
            cfg.model.region = region
        backend = _create_backend_from_config(cfg, verbose=True)

    graph.set_default_backend(backend)

    backend_label = getattr(backend, "name", effective_backend)
    console.print(f"{BRAND_NAME} reasoning with {backend_label}")
    console.print(f"Graph: {len(graph.nodes)} nodes, {len(graph.edges)} edges")

    # ── Batch mode ────────────────────────────────────────────────────
    if batch:
        batch_path = Path(batch)
        if not batch_path.exists():
            console.print(f"[red]Batch file not found: {batch}[/red]")
            raise typer.Exit(1)
        queries = [line.strip() for line in batch_path.read_text().splitlines() if line.strip()]
        if not queries:
            console.print("[red]Batch file is empty.[/red]")
            raise typer.Exit(1)

        console.print(f"Batch: [green]{len(queries)} queries[/green] (max_concurrent={max_concurrent})")
        # W3 (ADR-245): areason_batch fans out to areason once per query, so an
        # N-query batch costs N quota units — it consumes N LLM invocations, exactly
        # like N separate calls. The CTA wrapper renders the wall if it fires mid-batch.
        with _reasoning_quota_cta():
            results = asyncio.run(
                graph.areason_batch(
                    queries, max_rounds=max_rounds, strategy=strategy,
                    max_concurrent=max_concurrent,
                )
            )

        total_cost = sum(r.cost_usd for r in results)
        total_latency = sum(r.latency_ms for r in results)
        avg_confidence = sum(r.confidence for r in results) / len(results) if results else 0

        if output_format == "json":
            import json
            console.print(json.dumps({
                "batch_size": len(queries),
                "total_cost_usd": total_cost,
                "total_latency_ms": total_latency,
                "avg_confidence": round(avg_confidence, 3),
                "results": [
                    {
                        "question": q,
                        "answer": r.answer,
                        "confidence": r.confidence,
                        "rounds": r.rounds_completed,
                        "nodes": r.node_count,
                        "cost_usd": r.cost_usd,
                        "latency_ms": r.latency_ms,
                        "reasoning_mode": r.reasoning_mode,
                    }
                    for q, r in zip(queries, results)
                ],
            }, indent=2))
        else:
            from rich.markup import escape as rich_escape
            for i, (q, r) in enumerate(zip(queries, results), 1):
                console.print(f"\n[bold cyan]── Query {i}/{len(queries)} ──[/bold cyan]")
                console.print(f"Q: [green]{rich_escape(q)}[/green]")
                console.print(f"A: {rich_escape(r.answer[:500])}")
                mode_color = "green" if r.reasoning_mode == "full" else "yellow"
                # Same rule as the single-query path: no confidence figure
                # on placeholder output from the fallback backend.
                _conf = ("not reported (no LLM configured)"
                         if getattr(backend, "is_fallback", False)
                         else f"{r.confidence:.0%}")
                console.print(f"[dim]Confidence: {_conf} | Cost: ${r.cost_usd:.4f} | "
                              f"Mode: [{mode_color}]{r.reasoning_mode}[/{mode_color}][/dim]")
            _avg = ("not reported (no LLM configured)"
                    if getattr(backend, "is_fallback", False)
                    else f"{avg_confidence:.0%}")
            console.print(f"\n[bold]Batch Summary:[/bold] {len(queries)} queries | "
                          f"Avg confidence: {_avg} | "
                          f"Total cost: ${total_cost:.4f} | "
                          f"Total latency: {total_latency:.0f}ms")
        return

    # ── Single query mode ─────────────────────────────────────────────
    console.print(f"Query: [green]{query}[/green]")

    # W3 (ADR-245): the quota wall fires inside graph.areason(); this only turns it
    # into an upgrade CTA + clean exit instead of a traceback.
    with _reasoning_quota_cta():
        result = asyncio.run(
            graph.areason(query, max_rounds=max_rounds, strategy=strategy)
        )

    # CR-004 PR-004c: probe + degraded-reasoning yellow warning. Same
    # pattern as the run() command above. Skipped silently in JSON
    # output mode (the snapshot is already returned via the JSON body
    # below for programmatic callers). Layered defence on _gh.reason
    # via the module-level _sanitise_for_console helper.
    try:
        from rich.markup import escape as _rich_escape
        from graqle.activation.health_probe import graph_health_probe
        _gh = graph_health_probe(graph)
        result.graph_health = _gh
        if output_format != "json" and _gh.degraded and _gh.reason:
            _clean = _sanitise_for_console(_gh.reason)
            console.print(
                f"[yellow]⚠ degraded reasoning: "
                f"{_rich_escape(_clean)}[/yellow]"
            )
    except (ImportError, AttributeError, RuntimeError, ValueError, KeyError, TypeError):
        # Narrow catch (sentinel-feedback BLOCKER + 1B): advisory
        # warning failure must never block the user's answer print
        # below.
        pass

    if output_format == "json":
        import json
        console.print(json.dumps({
            "answer": result.answer,
            "confidence": result.confidence,
            "rounds": result.rounds_completed,
            "nodes": result.node_count,
            "cost_usd": result.cost_usd,
            "latency_ms": result.latency_ms,
            "active_nodes": result.active_nodes,
            "backend_status": result.backend_status,
            "reasoning_mode": result.reasoning_mode,
        }, indent=2))
    else:
        from rich.markup import escape as rich_escape
        console.print(f"\n[bold green]Answer:[/bold green] {rich_escape(result.answer)}")
        mode_color = "green" if result.reasoning_mode == "full" else "yellow"
        # A placeholder answer must never carry a confidence figure. The
        # fallback backend already labels its text as "NO LLM CONFIGURED",
        # but printing "Confidence: 62%" underneath made an unconfigured
        # install read like a governed answer at a glance. backend_status
        # is NOT usable here — it is only ever set to "failed" on an
        # exception, so the fallback path leaves it "ok".
        if getattr(backend, "is_fallback", False):
            console.print(f"[dim]Confidence: not reported (no LLM configured) | "
                          f"Rounds: {result.rounds_completed} | "
                          f"Nodes: {result.node_count} | Cost: ${result.cost_usd:.4f} | "
                          f"Latency: {result.latency_ms:.0f}ms | "
                          f"Mode: [{mode_color}]{result.reasoning_mode}[/{mode_color}][/dim]")
        else:
            console.print(f"[dim]Confidence: {result.confidence:.0%} | Rounds: {result.rounds_completed} | "
                          f"Nodes: {result.node_count} | Cost: ${result.cost_usd:.4f} | "
                          f"Latency: {result.latency_ms:.0f}ms | "
                          f"Mode: [{mode_color}]{result.reasoning_mode}[/{mode_color}][/dim]")


@app.command()
def predict(
    query: str = typer.Argument(..., help="The prediction query"),
    config: str = typer.Option("graqle.yaml", "--config", "-c", help="Config file path"),
    graph_path: str = typer.Option(None, "--graph", "-g", help="Path to JSON graph file"),
    backend_name: str = typer.Option(None, "--backend", "-b", help="Backend: anthropic, bedrock, openai, ollama"),
    model: str = typer.Option(None, "--model", "-m", help="Model name"),
    region: str = typer.Option(None, "--region", help="AWS region for Bedrock"),
    confidence_threshold: float = typer.Option(0.80, "--confidence-threshold", help="Min confidence to pass (0.0-1.0)"),
    fold_back: bool = typer.Option(True, "--fold-back/--no-fold-back", help="Write prediction to graph if confidence >= threshold (default: True). Use --no-fold-back for dry-run."),
    fail_below_threshold: bool = typer.Option(False, "--fail-below-threshold", help="Exit code 1 if answer_confidence < threshold (for CI gate use)"),
    max_rounds: int = typer.Option(3, "--max-rounds", "-r", help="Max message-passing rounds"),
    output_format: str = typer.Option("text", "--format", "-f", help="Output format: text, json"),
) -> None:
    """Run governed prediction with confidence-gated graph write-back.

    \b
    Reasons over the graph and — if answer_confidence >= threshold — writes
    the prediction as a new subgraph for future queries to activate directly.
    Use --no-fold-back for a safe dry-run that reasons but never writes.

    \b
    CI gate usage (fail PR if confidence < 0.80):
        graq predict "$(git diff HEAD~1 --stat)" --no-fold-back --fail-below-threshold

    \b
    Examples:
        graq predict "what breaks if I change auth middleware?"
        graq predict "query" --no-fold-back                    # dry-run, never writes
        graq predict "query" --confidence-threshold 0.85       # stricter gate
    """
    import asyncio
    import json as _json
    from pathlib import Path

    from graqle.config._resolver_compat import load_via_resolver_or_legacy
    from graqle.config.settings import GraqleConfig
    from graqle.core.graph import Graqle

    # CR-002 PR-002c-2b: typer --config site migrated to resolver-compat helper.
    cfg = load_via_resolver_or_legacy(config) or GraqleConfig.default()

    # Load graph
    if graph_path and Path(graph_path).exists():
        graph = Graqle.from_json(graph_path, config=cfg)
    else:
        graph = _load_graph(cfg)
        if graph is None:
            console.print("[red]No graph found. Provide --graph path/to/graph.json[/red]")
            raise typer.Exit(1)

    # Resolve backend
    if backend_name:
        cfg.model.backend = backend_name
    if model:
        cfg.model.model = model
    if region:
        cfg.model.region = region
    backend = _create_backend_from_config(cfg, verbose=False)
    graph.set_default_backend(backend)

    console.print(f"{BRAND_NAME} predict | graph: {len(graph.nodes)} nodes | fold_back: {fold_back}")
    console.print(f"Query: [green]{query}[/green]")

    # Run prediction via MCP server's graq_predict handler
    # This keeps identical logic to the MCP tool — no code duplication.
    # _handle_predict expects a dict of args (same as MCP tool call protocol).
    try:
        from graqle.plugins.mcp_server import MCPServer
        # FRAGILE(B7): sync with MCPServer.__init__ — S1 will replace with from_graph() classmethod
        server = MCPServer.__new__(MCPServer)
        server._graph = graph
        server._config = cfg
        server._graph_file = graph_path or getattr(cfg, "_graph_file", None)
        server._embedder = None  # will be created on demand inside _handle_predict

        mcp_result = asyncio.run(
            server._handle_predict({
                "query": query,
                "fold_back": fold_back,
                "confidence_threshold": confidence_threshold,
                "max_rounds": max_rounds,
            })
        )
        # MCPToolResult.content is a JSON string
        import json as _json2
        result = _json2.loads(mcp_result.content) if hasattr(mcp_result, "content") else {}
    except Exception as exc:
        console.print(f"[red]Predict failed: {exc}[/red]")
        raise typer.Exit(2)

    answer_confidence = result.get("answer_confidence", 0.0)
    activation_confidence = result.get("activation_confidence", 0.0)
    prediction_status = result.get("prediction", {}).get("status", "UNKNOWN")

    if output_format == "json":
        console.print(_json.dumps(result, indent=2))
    else:
        from rich.markup import escape as rich_escape
        console.print(f"\n[bold green]Answer:[/bold green] {rich_escape(str(result.get('answer', '')))[:1000]}")
        status_color = "green" if prediction_status.startswith("WRITTEN") else "yellow"
        console.print(
            f"[dim]answer_confidence: {answer_confidence:.3f} | "
            f"activation_confidence: {activation_confidence:.3f} | "
            f"threshold: {confidence_threshold} | "
            f"prediction: [{status_color}]{prediction_status}[/{status_color}][/dim]"
        )

    if fail_below_threshold and answer_confidence < confidence_threshold:
        console.print(
            f"[red]GATE FAILED:[/red] answer_confidence {answer_confidence:.3f} "
            f"< threshold {confidence_threshold}"
        )
        raise typer.Exit(1)


def _load_graph(cfg):
    """Load graph from config or auto-discover. Returns GraQle or None."""
    from pathlib import Path

    from graqle.core.graph import Graqle

    # 1. Neo4j backend — primary production path (with JSON fallback)
    if cfg.graph.connector == "neo4j":
        try:
            return Graqle.from_neo4j(
                uri=cfg.graph.uri or "bolt://localhost:7687",
                username=cfg.graph.username or "neo4j",
                password=cfg.graph.password or "",
                database=cfg.graph.database or "neo4j",
                config=cfg,
            )
        except Exception as e:
            # Neo4j unavailable — fall through to JSON fallback
            json_fallback = Path(cfg.graph.path or "graqle.json")
            if json_fallback.exists():
                console.print(
                    f"[yellow]Neo4j unavailable ({type(e).__name__}), "
                    f"falling back to {json_fallback}[/yellow]"
                )
                return Graqle.from_json(str(json_fallback), config=cfg)
            # No JSON fallback available — re-raise with helpful message
            console.print(
                f"[red]Neo4j unavailable ({type(e).__name__}) and no JSON "
                f"fallback found. Run 'graq scan repo .' to build one.[/red]"
            )
            return None

    # 2. JSON/NetworkX fallback — local development / quick testing
    if cfg.graph.connector == "networkx":
        json_path = Path(cfg.graph.path or "graqle.json")
        if json_path.exists():
            return Graqle.from_json(str(json_path), config=cfg)

    # 3. Auto-discover: look for any .json graph file
    for candidate in ["graqle.json", "knowledge_graph.json", "graph.json"]:
        if Path(candidate).exists():
            return Graqle.from_json(candidate, config=cfg)

    return None


def _create_backend_from_config(cfg, verbose: bool = False):
    """Create a real model backend from graqle.yaml config.

    Tries to instantiate the configured backend (Anthropic, OpenAI, Bedrock,
    Ollama). Falls back to MockBackend with LOUD warning if all real backends fail.
    """
    import os

    from graqle.backends.mock import MockBackend

    backend_name = cfg.model.backend
    model_name = cfg.model.model
    api_key = cfg.model.api_key

    # Resolve env var references like ${ANTHROPIC_API_KEY}
    if api_key and api_key.startswith("${") and api_key.endswith("}"):
        env_var = api_key[2:-1]
        api_key = os.environ.get(env_var)

    def _mock_fallback(reason: str) -> MockBackend:
        console.print(f"[bold yellow]WARNING: {reason}[/bold yellow]")
        console.print("[yellow]  Falling back to mock backend — results will NOT be real LLM reasoning.[/yellow]")
        console.print("[yellow]  Run 'graq doctor' to diagnose and fix.[/yellow]")
        return MockBackend(is_fallback=True, fallback_reason=reason)

    try:
        if backend_name == "anthropic":
            from graqle.backends.api import AnthropicBackend
            if not api_key:
                api_key = os.environ.get("ANTHROPIC_API_KEY")
            if not api_key:
                return _mock_fallback("ANTHROPIC_API_KEY not set")
            backend = AnthropicBackend(model=model_name, api_key=api_key)
            if verbose:
                console.print(f"[green]Backend: Anthropic ({model_name})[/green]")
            return backend

        elif backend_name == "openai":
            from graqle.backends.api import OpenAIBackend
            if not api_key:
                api_key = os.environ.get("OPENAI_API_KEY")
            if not api_key:
                return _mock_fallback("OPENAI_API_KEY not set")
            backend = OpenAIBackend(model=model_name, api_key=api_key)
            if verbose:
                console.print(f"[green]Backend: OpenAI ({model_name})[/green]")
            return backend

        elif backend_name == "bedrock":
            from graqle.backends.api import BedrockBackend
            region = getattr(cfg.model, "region", None) or os.environ.get("AWS_DEFAULT_REGION") or os.environ.get("AWS_REGION")
            if not region:
                console.print("[yellow]No AWS region configured. Set 'region' in graqle.yaml or AWS_DEFAULT_REGION env var.[/yellow]")
                console.print("[yellow]Defaulting to us-east-1. Run 'graq init' to configure.[/yellow]")
                region = "us-east-1"
            backend = BedrockBackend(model=model_name, region=region)
            if verbose:
                console.print(f"[green]Backend: Bedrock ({model_name} in {region})[/green]")
            return backend

        elif backend_name == "ollama":
            from graqle.backends.api import OllamaBackend
            host = getattr(cfg.model, "host", None) or "http://localhost:11434"
            backend = OllamaBackend(model=model_name, host=host)
            if verbose:
                console.print(f"[green]Backend: Ollama ({model_name})[/green]")
            return backend

        elif backend_name == "local":
            return _mock_fallback("Local backend not yet supported in CLI")

        else:
            return _mock_fallback(f"Unknown backend '{backend_name}'")

    except ImportError as e:
        return _mock_fallback(f"Missing package: {e}. Install with: pip install graqle[api]")
    except Exception as e:
        return _mock_fallback(f"Backend init failed: {e}")


# ---------------------------------------------------------------------------
# ADR-154 Layer 6: chat-trace, cgi-task, cgi-checkpoint (v0.51.0 closure)
# ---------------------------------------------------------------------------


@app.command("chat-trace")
def chat_trace_command(
    session_id: str = typer.Argument("", help="Session ID (default: most recent)"),
    list_sessions: bool = typer.Option(False, "--list", "-l", help="List available sessions"),
    lines: int = typer.Option(20, "--lines", "-n", help="Max entries to show (recency cap)"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """View chat session trace (recency-first, compact).

    Shows what happened in AI chat sessions: tools called, cost, reasoning.
    Default: most recent session, last 20 entries. Respects recency to
    protect the context window — use --lines to see more if needed.

    \b
    Examples:
        graq chat-trace                    # most recent, compact
        graq chat-trace --list             # browse sessions
        graq chat-trace --lines 50         # more detail
        graq chat-trace <session-id>       # specific session
    """
    import json as _json_mod
    from pathlib import Path

    ledger_dir = Path(".graqle") / "chat" / "ledger"
    if not ledger_dir.exists():
        console.print("[yellow]No chat sessions found.[/yellow]")
        raise typer.Exit(1)

    sessions = sorted(ledger_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not sessions:
        console.print("[yellow]No session files in .graqle/chat/ledger/[/yellow]")
        raise typer.Exit(1)

    if list_sessions:
        listing = []
        for s in sessions[:20]:
            stat = s.stat()
            entry_count = sum(1 for _ in open(s, encoding="utf-8", errors="replace"))
            from datetime import datetime
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            listing.append({"id": s.stem, "entries": entry_count, "modified": mtime, "bytes": stat.st_size})
        if json_output:
            console.print(_json_mod.dumps({"sessions": listing, "count": len(listing)}, indent=2))
        else:
            console.print(f"[bold]Sessions[/bold] ({len(sessions)} total, showing {len(listing)}):\n")
            for item in listing:
                console.print(f"  {item['modified']}  {item['entries']:4d} entries  {item['id']}")
        return

    target = None
    if session_id:
        matches = [s for s in sessions if session_id in s.stem]
        if not matches:
            console.print(f"[red]No session matching '{session_id}'.[/red] Use --list.")
            raise typer.Exit(1)
        target = matches[0]
    else:
        target = sessions[0]

    all_lines = target.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    recent = all_lines[-lines:] if len(all_lines) > lines else all_lines
    entries = []
    for raw in recent:
        try:
            entries.append(_json_mod.loads(raw))
        except _json_mod.JSONDecodeError:
            continue

    if json_output:
        console.print(_json_mod.dumps({
            "session_id": target.stem, "total_entries": len(all_lines),
            "showing": len(entries), "entries": entries,
        }, indent=2, default=str))
        return

    console.print(f"[bold]Session:[/bold] {target.stem}")
    console.print(f"[dim]{len(all_lines)} total, showing last {len(entries)}[/dim]\n")
    for e in entries:
        ev = e.get("event", e.get("type", "?"))
        tool = e.get("tool", e.get("tool_name", ""))
        cost = e.get("cost_usd", e.get("cost", ""))
        ts = str(e.get("timestamp", e.get("ts", "")))[:19]
        summary = str(e.get("summary", e.get("message", e.get("action", ""))))[:80]
        line = f"  {ts}  [{ev}]"
        if tool:
            line += f"  {tool}"
        if cost:
            line += f"  ${cost}"
        if summary:
            line += f"  {summary}"
        console.print(line)


@app.command("cgi-task")
def cgi_task_command(
    op: str = typer.Argument("list", help="Operation: list, show, create, update"),
    task_id: str = typer.Argument("", help="Task ID (for show/update)"),
    status: str = typer.Option("", "--status", "-s", help="Filter/set status"),
    description: str = typer.Option("", "--desc", "-d", help="Description (create)"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Manage CGI project self-memory tasks (.graqle/cgi.json).

    \b
    Examples:
        graq cgi-task list
        graq cgi-task list --status pending
        graq cgi-task show <id>
        graq cgi-task create --desc "Fix X" --status pending
        graq cgi-task update <id> --status completed
    """
    import json as _json_mod
    from datetime import datetime, timezone
    from pathlib import Path

    cgi_path = Path(".graqle") / "cgi.json"
    cgi_path.parent.mkdir(parents=True, exist_ok=True)
    if cgi_path.exists():
        try:
            data = _json_mod.loads(cgi_path.read_text(encoding="utf-8"))
        except _json_mod.JSONDecodeError:
            data = {"tasks": [], "checkpoints": []}
    else:
        data = {"tasks": [], "checkpoints": []}
    tasks = data.get("tasks", [])

    if op == "list":
        filtered = [t for t in tasks if t.get("status") == status] if status else tasks
        if json_output:
            console.print(_json_mod.dumps({"tasks": filtered, "count": len(filtered)}, indent=2))
        else:
            if not filtered:
                console.print("[dim]No tasks.[/dim]")
            else:
                console.print(f"[bold]CGI Tasks[/bold] ({len(filtered)}):\n")
                for t in filtered:
                    sc = {"pending": "yellow", "in_progress": "cyan", "completed": "green",
                          "blocked": "red", "shipped": "bold green"}.get(t.get("status", ""), "white")
                    console.print(f"  [{sc}]{t.get('status','?'):12s}[/{sc}]  {t.get('id','?')}  {t.get('description','')[:60]}")
    elif op == "show":
        if not task_id:
            console.print("[red]Task ID required.[/red]"); raise typer.Exit(1)
        match = [t for t in tasks if t.get("id") == task_id]
        if not match:
            console.print(f"[red]'{task_id}' not found.[/red]"); raise typer.Exit(1)
        t = match[0]
        if json_output:
            console.print(_json_mod.dumps(t, indent=2))
        else:
            console.print(f"[bold]{t.get('id')}[/bold]  [{t.get('status')}]")
            console.print(f"  {t.get('description', '')}")
            console.print(f"  Created: {t.get('created_at', '?')}  Updated: {t.get('updated_at', '?')}")
            if t.get("blocked_by"):
                console.print(f"  Blocked by: {', '.join(t['blocked_by'])}")
    elif op == "create":
        if not description:
            console.print("[red]--desc required.[/red]"); raise typer.Exit(1)
        import hashlib
        now = datetime.now(timezone.utc).isoformat()
        new_id = f"cgi_{hashlib.sha256(f'{now}{description}'.encode()).hexdigest()[:8]}"
        new_task = {"id": new_id, "description": description, "status": status or "pending",
                    "created_at": now, "updated_at": now, "blocked_by": [], "artifacts": [], "sessions": []}
        tasks.append(new_task)
        data["tasks"] = tasks
        cgi_path.write_text(_json_mod.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
        if json_output:
            console.print(_json_mod.dumps(new_task, indent=2))
        else:
            console.print(f"[green]Created {new_id}[/green]: {description}")
    elif op == "update":
        if not task_id:
            console.print("[red]Task ID required.[/red]"); raise typer.Exit(1)
        match = [t for t in tasks if t.get("id") == task_id]
        if not match:
            console.print(f"[red]'{task_id}' not found.[/red]"); raise typer.Exit(1)
        t = match[0]
        if status:
            t["status"] = status
        t["updated_at"] = datetime.now(timezone.utc).isoformat()
        cgi_path.write_text(_json_mod.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
        if json_output:
            console.print(_json_mod.dumps(t, indent=2))
        else:
            console.print(f"[green]Updated {task_id}[/green] -> {t['status']}")
    else:
        console.print(f"[red]Unknown op '{op}'. Use: list, show, create, update.[/red]")
        raise typer.Exit(1)


@app.command("cgi-checkpoint")
def cgi_checkpoint_command(
    op: str = typer.Argument("show", help="Operation: show or create"),
    session_id: str = typer.Option("", "--session", help="Session ID (create)"),
    brief: str = typer.Option("", "--brief", "-b", help="Continuation brief (create)"),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON"),
) -> None:
    """Manage CGI checkpoints (session handoff snapshots in .graqle/cgi.json).

    \b
    Examples:
        graq cgi-checkpoint show
        graq cgi-checkpoint create --brief "Next: ship v0.51.0"
    """
    import json as _json_mod
    from datetime import datetime, timezone
    from pathlib import Path

    cgi_path = Path(".graqle") / "cgi.json"
    cgi_path.parent.mkdir(parents=True, exist_ok=True)
    if cgi_path.exists():
        try:
            data = _json_mod.loads(cgi_path.read_text(encoding="utf-8"))
        except _json_mod.JSONDecodeError:
            data = {"tasks": [], "checkpoints": []}
    else:
        data = {"tasks": [], "checkpoints": []}
    checkpoints = data.setdefault("checkpoints", [])

    if op == "show":
        if not checkpoints:
            console.print("[dim]No checkpoints yet.[/dim]"); raise typer.Exit(1)
        latest = checkpoints[-1]
        if json_output:
            console.print(_json_mod.dumps(latest, indent=2))
        else:
            console.print(f"[bold]Latest checkpoint[/bold]  {latest.get('created_at', '?')}")
            console.print(f"  Session: {latest.get('session_id', '?')}")
            console.print(f"  Version: {latest.get('sdk_version', '?')}")
            console.print(f"  Brief: {latest.get('brief', '(none)')}")
            if latest.get("next_task_id"):
                console.print(f"  Next task: {latest['next_task_id']}")
    elif op == "create":
        from graqle import __version__
        import hashlib
        now = datetime.now(timezone.utc).isoformat()
        cp_id = f"cp_{hashlib.sha256(now.encode()).hexdigest()[:8]}"
        tasks = data.get("tasks", [])
        pending = [t for t in tasks if t.get("status") in ("pending", "in_progress")]
        checkpoint = {
            "checkpoint_id": cp_id, "session_id": session_id or "unknown",
            "created_at": now, "sdk_version": __version__,
            "brief": brief or "No brief provided.",
            "next_task_id": pending[0]["id"] if pending else "",
            "tasks_pending": len([t for t in tasks if t.get("status") == "pending"]),
            "tasks_completed": len([t for t in tasks if t.get("status") in ("completed", "shipped")]),
        }
        checkpoints.append(checkpoint)
        cgi_path.write_text(_json_mod.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
        if json_output:
            console.print(_json_mod.dumps(checkpoint, indent=2))
        else:
            console.print(f"[green]Checkpoint {cp_id} created.[/green]  Brief: {checkpoint['brief']}")
    else:
        console.print(f"[red]Unknown op '{op}'. Use: show, create.[/red]")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
