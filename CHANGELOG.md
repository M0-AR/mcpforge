# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-22

### Added

- OpenAPI 3.x and Swagger 2.0 spec loading with local JSON Pointer `$ref` resolution, configurable size limits, and selection filters.
- One MCP tool per API operation with stable names, annotations, strict `additionalProperties: false` input schemas, and validated structured output schemas.
- MCP protocol `2026-07-28` support for `server/discover`, `tools/list`, `tools/call`, and `ping`, plus compatibility with `2025-11-25`, `2025-06-18`, `2025-03-26`, and `2024-11-05` (including `initialize`).
- Newline-delimited JSON-RPC over stdio and stateless Streamable HTTP with bearer-token protection, origin checks, optional TLS, and non-loopback bind guards.
- Upstream safety controls: HTTPS by default, private/loopback address blocking after DNS resolution, host allowlists, redirect revalidation, credential stripping on cross-origin redirects, timeouts, and response-size limits.
- Credential injection scoped to matching OpenAPI security requirements via environment variables.
- Static and live `doctor` review checks, executable launcher generation (`emit`), and a hash-chained JSONL audit log with optional HMAC-SHA256 and standalone verification.
- Interactive browser showcase in `preview.html` that runs the real Python engine through Pyodide, including five connected demo screens, a Three.js pipeline explainer, the four-mission “Forge the MCP Core” learning game with a fallback, a four-level quiz of 32 questions, and a beginner guide.
- Real browser demo screens for Spec Studio, Tool Explorer, Review Doctor, Protocol Console, and Audit Trail with shared engine state.
- Public repository packaging: MIT license, non-root multi-stage Dockerfile, GitHub Actions CI and tag-driven release workflow, package provenance attestation, gated PyPI publishing, and GHCR image publishing.
- Test suite covering unit, integration, transport, upstream, CLI, property-based, deterministic seed corpus, opt-in live corpus, and static site checks.

### Security

- Strict schema validation before any upstream call; invalid arguments and upstream failures return MCP tool errors without leaking credentials.
- Audit log verification detects modification or removal of existing entries; starting the server with an invalid existing log fails fast.
