from __future__ import annotations

import hashlib
import hmac as hmac_lib
import json
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .errors import AuditError

GENESIS_HASH = "0" * 64
ALG_PLAIN = "sha256"
ALG_HMAC = "hmac-sha256"


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def _entry_hash(entry: dict, hmac_key: bytes | None, algorithm: str) -> str:
    payload = {key: value for key, value in entry.items() if key != "hash"}
    encoded = _canonical_bytes(payload)
    if algorithm == ALG_HMAC:
        if not hmac_key:
            raise AuditError("log entry uses HMAC but no HMAC key was provided")
        return hmac_lib.new(hmac_key, encoded, hashlib.sha256).hexdigest()
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class VerifyResult:
    valid: bool
    entries: int
    errors: list[str] = field(default_factory=list)
    last_hash: str = GENESIS_HASH
    algorithm: str = ALG_PLAIN
    path: str = ""

    def to_dict(self) -> dict:
        return {
            "valid": self.valid,
            "entries": self.entries,
            "errors": self.errors,
            "last_hash": self.last_hash,
            "algorithm": self.algorithm,
            "path": self.path,
        }


def verify_file(path: str, hmac_key: bytes | None = None) -> VerifyResult:
    hmac_algorithm = bool(hmac_key)
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError as exc:
        raise AuditError(f"could not read audit log {path!r}: {exc}") from exc
    errors: list[str] = []
    previous = GENESIS_HASH
    entries = 0
    seen_hmac = False
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {line_number}: invalid JSON: {exc}")
            continue
        if not isinstance(entry, dict):
            errors.append(f"line {line_number}: entry is not a JSON object")
            continue
        entries += 1
        algorithm = entry.get("alg")
        if algorithm not in (ALG_PLAIN, ALG_HMAC):
            errors.append(f"line {line_number}: unknown hash algorithm {algorithm!r}")
            continue
        if algorithm == ALG_HMAC:
            seen_hmac = True
        if hmac_algorithm and algorithm != ALG_HMAC:
            errors.append(
                f"line {line_number}: entry is not HMAC-protected but an HMAC key was provided"
            )
            continue
        if not hmac_algorithm and algorithm == ALG_HMAC:
            errors.append(
                f"line {line_number}: entry uses HMAC-SHA256; provide the audit HMAC key to verify"
            )
            continue
        if entry.get("prev") != previous:
            errors.append(
                f"line {line_number}: prev hash mismatch (chain broken before or at this entry)"
            )
        hash_value = entry.get("hash")
        if not isinstance(hash_value, str) or not hash_value:
            errors.append(f"line {line_number}: missing hash")
            previous = str(hash_value or "")
            continue
        try:
            computed = _entry_hash(entry, hmac_key, algorithm)
        except AuditError as exc:
            errors.append(f"line {line_number}: {exc}")
            previous = hash_value
            continue
        if computed != hash_value:
            errors.append(f"line {line_number}: hash mismatch (entry was modified)")
        previous = hash_value
    algorithm_name = ALG_HMAC if (seen_hmac or hmac_algorithm) else ALG_PLAIN
    return VerifyResult(
        valid=not errors,
        entries=entries,
        errors=errors,
        last_hash=previous,
        algorithm=algorithm_name,
        path=path,
    )


class AuditLog:
    def __init__(self, path: str | None = None, hmac_key: bytes | None = None):
        self.path = path or None
        self.enabled = bool(self.path)
        self._hmac_key = hmac_key
        self._algorithm = ALG_HMAC if hmac_key else ALG_PLAIN
        self._lock = threading.Lock()
        self._prev = GENESIS_HASH
        self._seq = 0
        if not self.enabled:
            return
        parent = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(parent, exist_ok=True)
        except OSError as exc:
            raise AuditError(f"could not create audit log directory: {exc}") from exc
        if os.path.exists(self.path):
            result = verify_file(self.path, hmac_key)
            if not result.valid:
                detail = "; ".join(result.errors[:5])
                raise AuditError(f"existing audit log failed verification: {detail}")
            self._prev = result.last_hash
            self._seq = result.entries
        else:
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                os.close(fd)
            except OSError as exc:
                raise AuditError(f"could not create audit log {self.path!r}: {exc}") from exc

    def record(
        self,
        *,
        tool: str,
        ok: bool,
        duration_ms: float,
        arguments: dict,
        error: str | None = None,
    ) -> dict | None:
        if not self.enabled:
            return None
        with self._lock:
            entry: dict[str, Any] = {
                "seq": self._seq,
                "ts": datetime.now(timezone.utc)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z"),
                "event": "tools/call",
                "tool": tool,
                "ok": bool(ok),
                "duration_ms": round(float(duration_ms), 3),
                "arguments_sha256": hashlib.sha256(_canonical_bytes(arguments)).hexdigest(),
                "prev": self._prev,
                "alg": self._algorithm,
            }
            if error:
                entry["error"] = str(error)[:500]
            digest = _entry_hash(entry, self._hmac_key, self._algorithm)
            entry["hash"] = digest
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as handle:
                    handle.write(line)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:
                raise AuditError(f"could not append to audit log: {exc}") from exc
            self._prev = digest
            self._seq += 1
        return entry
