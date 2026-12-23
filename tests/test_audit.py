import hashlib
import json
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from mcpforge.audit import (
    ALG_HMAC,
    ALG_PLAIN,
    GENESIS_HASH,
    AuditLog,
    verify_file,
)
from mcpforge.errors import AuditError


def test_disabled_log_does_nothing():
    log = AuditLog(None)
    assert log.enabled is False
    assert (
        log.record(tool="t", ok=True, duration_ms=1, arguments={})
        is None
    )


def test_record_and_verify_chain(tmp_path):
    path = tmp_path / "nested" / "audit.jsonl"
    log = AuditLog(str(path))
    assert log.enabled is True
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    first = log.record(tool="list_widgets", ok=True, duration_ms=1.23456, arguments={"b": 1, "a": "x"})
    assert first["seq"] == 0
    assert first["prev"] == GENESIS_HASH
    assert first["alg"] == ALG_PLAIN
    assert first["event"] == "tools/call"
    assert first["tool"] == "list_widgets"
    assert first["ok"] is True
    assert first["duration_ms"] == 1.235
    assert first["ts"].endswith("Z")
    assert first["arguments_sha256"] == hashlib.sha256(b'{"a":"x","b":1}').hexdigest()
    assert "error" not in first

    second = log.record(tool="delete_widget", ok=False, duration_ms=2, arguments={}, error="e" * 600)
    assert second["seq"] == 1
    assert second["prev"] == first["hash"]
    assert second["ok"] is False
    assert len(second["error"]) == 500

    result = verify_file(str(path))
    assert result.valid is True
    assert result.entries == 2
    assert result.last_hash == second["hash"]
    assert result.algorithm == ALG_PLAIN
    assert result.path == str(path)
    assert result.to_dict()["valid"] is True

    reopened = AuditLog(str(path))
    third = reopened.record(tool="get_widget", ok=True, duration_ms=0.1, arguments={"id": "w1"})
    assert third["seq"] == 2
    assert third["prev"] == second["hash"]
    assert verify_file(str(path)).entries == 3


def test_empty_log_is_valid(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_text("", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is True
    assert result.entries == 0
    assert result.last_hash == GENESIS_HASH
    log = AuditLog(str(path))
    assert log.record(tool="t", ok=True, duration_ms=0, arguments={})["seq"] == 0


def test_verify_ignores_blank_lines(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(str(path))
    log.record(tool="a", ok=True, duration_ms=0, arguments={})
    raw = path.read_text(encoding="utf-8")
    path.write_text("\n" + raw + "\n   \n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is True
    assert result.entries == 1


def test_verify_detects_tampering(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(str(path))
    log.record(tool="a", ok=True, duration_ms=1, arguments={"x": 1})
    log.record(tool="b", ok=True, duration_ms=2, arguments={"x": 2})
    log.record(tool="c", ok=False, duration_ms=3, arguments={"x": 3}, error="boom")
    lines = path.read_text(encoding="utf-8").splitlines()

    tampered = json.loads(lines[1])
    tampered["ok"] = False
    modified = [lines[0], json.dumps(tampered), lines[2]]
    path.write_text("\n".join(modified) + "\n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is False
    assert any("line 2" in error and "hash mismatch" in error for error in result.errors)

    tampered["hash"] = "0" * 64
    path.write_text("\n".join([lines[0], json.dumps(tampered), lines[2]]) + "\n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is False
    assert any("line 2" in error and "hash mismatch" in error for error in result.errors)
    assert any("line 3" in error and "prev hash mismatch" in error for error in result.errors)


def test_verify_detects_deleted_entry(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(str(path))
    for index in range(3):
        log.record(tool="t", ok=True, duration_ms=index, arguments={"i": index})
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is False
    assert any("prev hash mismatch" in error for error in result.errors)


def test_verify_detects_malformed_entries(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(str(path))
    log.record(tool="t", ok=True, duration_ms=0, arguments={})
    first_line = path.read_text(encoding="utf-8").strip()

    path.write_text(first_line + "\nnot json\n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is False
    assert any("line 2" in error and "invalid JSON" in error for error in result.errors)

    path.write_text(first_line + "\n[1,2]\n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is False
    assert any("line 2" in error and "not a JSON object" in error for error in result.errors)

    bad_alg = json.loads(first_line)
    bad_alg["alg"] = "md5"
    path.write_text(json.dumps(bad_alg) + "\n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is False
    assert any("unknown hash algorithm" in error for error in result.errors)

    no_hash = json.loads(first_line)
    del no_hash["hash"]
    path.write_text(json.dumps(no_hash) + "\n", encoding="utf-8")
    result = verify_file(str(path))
    assert result.valid is False
    assert any("missing hash" in error for error in result.errors)


def test_verify_missing_file_raises(tmp_path):
    with pytest.raises(AuditError):
        verify_file(str(tmp_path / "missing.jsonl"))


def test_existing_corrupt_log_is_refused(tmp_path):
    path = tmp_path / "audit.jsonl"
    path.write_text("garbage\n", encoding="utf-8")
    with pytest.raises(AuditError, match="failed verification"):
        AuditLog(str(path))

    log = AuditLog(str(tmp_path / "good.jsonl"))
    log.record(tool="a", ok=True, duration_ms=0, arguments={})
    good_path = tmp_path / "good.jsonl"
    text = good_path.read_text(encoding="utf-8")
    good_path.write_text(text.replace('"a"', '"b"'), encoding="utf-8")
    with pytest.raises(AuditError, match="failed verification"):
        AuditLog(str(good_path))


def test_hmac_log_requires_key_and_verifies(tmp_path):
    path = tmp_path / "hmac.jsonl"
    log = AuditLog(str(path), b"super-secret-key")
    entry = log.record(tool="t", ok=True, duration_ms=0.5, arguments={"a": 1})
    assert entry["alg"] == ALG_HMAC

    valid = verify_file(str(path), b"super-secret-key")
    assert valid.valid is True
    assert valid.algorithm == ALG_HMAC
    assert valid.entries == 1

    wrong = verify_file(str(path), b"wrong-key")
    assert wrong.valid is False
    assert any("hash mismatch" in error for error in wrong.errors)

    missing = verify_file(str(path))
    assert missing.valid is False
    assert any("provide the audit HMAC key" in error for error in missing.errors)
    assert missing.algorithm == ALG_HMAC

    with pytest.raises(AuditError, match="failed verification"):
        AuditLog(str(path), b"wrong-key")
    reopened = AuditLog(str(path), b"super-secret-key")
    second = reopened.record(tool="u", ok=False, duration_ms=1, arguments={}, error="bad")
    assert second["seq"] == 1
    assert verify_file(str(path), b"super-secret-key").entries == 2


def test_hmac_key_rejects_plain_log(tmp_path):
    path = tmp_path / "plain.jsonl"
    log = AuditLog(str(path))
    log.record(tool="t", ok=True, duration_ms=0, arguments={})
    result = verify_file(str(path), b"some-key")
    assert result.valid is False
    assert any("not HMAC-protected" in error for error in result.errors)
    with pytest.raises(AuditError):
        AuditLog(str(path), b"some-key")


def test_concurrent_records_keep_chain_valid(tmp_path):
    path = tmp_path / "concurrent.jsonl"
    log = AuditLog(str(path))

    def write(index):
        return log.record(tool="t", ok=True, duration_ms=index, arguments={"i": index})

    with ThreadPoolExecutor(max_workers=6) as pool:
        entries = list(pool.map(write, range(48)))
    ordered = sorted(entries, key=lambda entry: entry["seq"])
    assert [entry["seq"] for entry in ordered] == list(range(48))
    result = verify_file(str(path))
    assert result.valid is True
    assert result.entries == 48
    assert result.last_hash == ordered[-1]["hash"]
