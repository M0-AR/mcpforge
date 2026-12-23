from __future__ import annotations


class McpForgeError(Exception):
    pass


class SpecError(McpForgeError):
    pass


class UpstreamError(McpForgeError):
    pass


class AuditError(McpForgeError):
    pass


class ProtocolVersionError(McpForgeError):
    def __init__(self, requested: str, supported: list[str]):
        self.requested = requested
        self.supported = list(supported)
        super().__init__(f"Unsupported protocol version: {requested}")

    def data(self) -> dict:
        return {"supported": self.supported, "requested": self.requested}
