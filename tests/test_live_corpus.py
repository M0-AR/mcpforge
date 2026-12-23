from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest

from mcpforge.doctor import run_static
from mcpforge.errors import SpecError
from mcpforge.protocol import McpServerCore
from mcpforge.spec import load_spec, normalize_spec
from mcpforge.tools import build_catalog

pytestmark = pytest.mark.live

MAX_SPEC_BYTES = 50 * 1024 * 1024
BASE_URL_FAILURE_CODES = {"BASE_URL_INVALID", "BASE_URL_MISSING"}


def _unexpected_upstream_call(binding, arguments):
    raise AssertionError(f"unexpected upstream call: {binding.name}")


def _summarize_issues(issues: list[str], limit: int = 12) -> str:
    if len(issues) <= limit:
        return "\n".join(issues)
    return "\n".join(issues[:limit]) + f"\n... and {len(issues) - limit} more"


def _spec_files(raw: str) -> list[Path]:
    candidate = Path(raw).expanduser()
    if candidate.is_file():
        return [candidate]
    if not candidate.is_dir():
        pytest.fail(f"MCPFORGE_SPEC_CORPUS is not a file or directory: {candidate}")
    return sorted(
        path
        for path in candidate.rglob("*")
        if path.is_file() and path.suffix.lower() in {".json", ".yaml", ".yml"}
    )


def _protocol_issues(catalog) -> list[str]:
    issues: list[str] = []
    core = McpServerCore(catalog, _unexpected_upstream_call)
    expected_names = [tool.name for tool in catalog.tools]
    seen_names: list[str] = []
    cursor = None
    for _ in range(max(1, len(expected_names)) + 2):
        params = {} if cursor is None else {"cursor": cursor}
        reply, version_error = core.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": params}
        )
        if version_error or reply is None or "result" not in reply:
            return [f"tools/list failed: {reply!r}"]
        try:
            json.dumps(reply, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            issues.append(f"tools/list result is not JSON serializable: {exc}")
            break
        result = reply["result"]
        tools = result.get("tools")
        if not isinstance(tools, list):
            issues.append(f"tools/list result missing tools list: {result!r}")
            break
        seen_names.extend(tool.get("name") for tool in tools if isinstance(tool, dict))
        cursor = result.get("nextCursor")
        if cursor is None:
            break
    else:
        issues.append("tools/list pagination did not terminate")
    if seen_names != expected_names:
        issues.append(
            f"tools/list returned {len(seen_names)} tools, expected {len(expected_names)}"
        )
    unknown, version_error = core.dispatch(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "__mcpforge_live_corpus_missing_tool__", "arguments": {}},
        }
    )
    if (
        version_error
        or unknown is None
        or unknown.get("error", {}).get("code") != -32602
    ):
        issues.append(f"unknown tool did not return JSON-RPC -32602: {unknown!r}")
    return issues


@pytest.fixture(scope="session")
def corpus_report() -> dict:
    raw = os.environ.get("MCPFORGE_SPEC_CORPUS")
    if not raw:
        pytest.skip("set MCPFORGE_SPEC_CORPUS to run the opt-in live spec corpus tier")
    paths = _spec_files(raw)
    if not paths:
        pytest.fail(f"no .json/.yaml/.yml spec files found under {raw}")

    report = {
        "files": len(paths),
        "valid": 0,
        "tools": 0,
        "rejected": [],
        "issues": [],
    }
    for path in paths:
        label = path.name
        try:
            document = load_spec(str(path), max_bytes=MAX_SPEC_BYTES)
        except SpecError as exc:
            report["rejected"].append(f"{label}: load rejected: {exc}")
            continue
        except Exception as exc:
            report["issues"].append(f"{label}: load crashed with {type(exc).__name__}: {exc}")
            continue
        try:
            normalized, base_url = normalize_spec(document)
        except SpecError as exc:
            report["rejected"].append(f"{label}: normalize rejected: {exc}")
            continue
        except Exception as exc:
            report["issues"].append(
                f"{label}: normalize crashed with {type(exc).__name__}: {exc}"
            )
            continue
        try:
            catalog = build_catalog(normalized, base_url)
        except Exception as exc:
            report["issues"].append(
                f"{label}: build_catalog crashed with {type(exc).__name__}: {exc}"
            )
            continue

        try:
            findings = run_static(catalog)
            failures = [
                finding
                for finding in findings
                if finding.level == "FAIL" and finding.code not in BASE_URL_FAILURE_CODES
            ]
            for finding in failures:
                report["issues"].append(
                    f"{label}: static check {finding.code}: {finding.message[:500]}"
                )
        except Exception as exc:
            report["issues"].append(
                f"{label}: run_static crashed with {type(exc).__name__}: {exc}"
            )

        for issue in _protocol_issues(catalog):
            report["issues"].append(f"{label}: protocol smoke: {issue}")

        report["valid"] += 1
        report["tools"] += len(catalog.tools)
    return report


def test_corpus_contains_loadable_specs(corpus_report):
    assert corpus_report["files"] > 0
    assert corpus_report["valid"] > 0
    assert corpus_report["tools"] > 0


def test_corpus_has_no_processing_or_protocol_failures(corpus_report):
    assert corpus_report["issues"] == [], _summarize_issues(corpus_report["issues"])


def test_corpus_normalizes_most_specs(corpus_report):
    minimum = math.ceil(corpus_report["files"] * 0.9)
    rejected = corpus_report["rejected"][:5]
    assert corpus_report["valid"] >= minimum, (
        f"only {corpus_report['valid']}/{corpus_report['files']} corpus specs normalized; "
        f"first rejections: {rejected}"
    )
