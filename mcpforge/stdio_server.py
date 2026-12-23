from __future__ import annotations

import json
import sys
import traceback
from typing import BinaryIO

from .protocol import McpServerCore, error_response


def serve_stdio(
    core: McpServerCore,
    inp: BinaryIO | None = None,
    out: BinaryIO | None = None,
) -> int:
    input_stream = inp if inp is not None else sys.stdin.buffer
    output_stream = out if out is not None else sys.stdout.buffer
    while True:
        try:
            raw_line = input_stream.readline()
        except KeyboardInterrupt:
            return 0
        if not raw_line:
            return 0
        stripped = raw_line.strip()
        if not stripped:
            continue
        reply = None
        try:
            text = stripped.decode("utf-8")
        except UnicodeDecodeError:
            reply = error_response(None, -32700, "Parse error: invalid UTF-8")
        else:
            try:
                message = json.loads(text)
            except json.JSONDecodeError as exc:
                reply = error_response(None, -32700, f"Parse error: {exc.msg}")
            else:
                if isinstance(message, list):
                    reply = error_response(
                        None, -32600, "Invalid Request: batch requests are not supported"
                    )
                else:
                    try:
                        reply, _ = core.dispatch(message)
                    except Exception:
                        print("mcpforge: unexpected stdio dispatch error:", file=sys.stderr)
                        traceback.print_exc(file=sys.stderr)
                        request_id = message.get("id") if isinstance(message, dict) else None
                        if isinstance(request_id, bool) or not isinstance(
                            request_id, (str, int, type(None))
                        ):
                            request_id = None
                        reply = error_response(request_id, -32603, "Internal error")
        if reply is not None:
            payload = (
                json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                + b"\n"
            )
            try:
                output_stream.write(payload)
                output_stream.flush()
            except (BrokenPipeError, OSError):
                return 0
