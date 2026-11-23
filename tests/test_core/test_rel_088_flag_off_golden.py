"""REL-088-REL B-3: flag-off output equals the true public 0.87.1 output.

The digest below was produced by running ``scripts/rel_088_flag_off_golden.py``
unchanged against the 0.87.1 tree (commit 623c693) and printed by that script;
the same script on the release/0.88.0 tree printed the identical digest.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

from graqle.config.settings import GraphConfig

# Output of scripts/rel_088_flag_off_golden.py on 623c693 (public 0.87.1).
GOLDEN_SHA256_0871 = "dd5b00ad20cf6e73d51fdd8283a1ae959bc0299bf9ffd081770c136705f7e655"

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "rel_088_flag_off_golden.py"


def _run_script() -> str:
    spec = importlib.util.spec_from_file_location("rel_088_flag_off_golden", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    buf = io.StringIO()
    with redirect_stdout(buf):
        mod.main()
    return buf.getvalue()


def test_flag_off_output_matches_0871_golden():
    out = _run_script()
    body = out.rsplit("sha256:", 1)[0].rstrip("\n")
    json.loads(body)  # still valid canonical JSON
    assert hashlib.sha256(body.encode("utf-8")).hexdigest() == GOLDEN_SHA256_0871


def test_lazy_flags_default_off():
    cfg = GraphConfig()
    assert cfg.lazy_chunks is False
    assert cfg.lazy_topology is False
