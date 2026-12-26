<div align="center">

<h1>mcpforge</h1>

**Turn any OpenAPI 3.x or Swagger 2.0 spec into a ready-to-run MCP server — with zero required runtime dependencies.**

For platform and backend engineers, security reviewers, and anyone learning how a REST API becomes a set of safe, auditable MCP tools.

[![Live demo](https://img.shields.io/badge/live%20demo-try%20it%20now-c8f169?style=flat-square)](https://m0-ar.github.io/mcpforge/)
[![Checks](https://img.shields.io/badge/checks-252%20passed%20%C2%B7%2093%25%20branches-13b89a?style=flat-square)](https://github.com/M0-AR/mcpforge/actions)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776ab?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Code licence](https://img.shields.io/badge/code%20licence-MIT-c8f169?style=flat-square)](LICENSE)
[![Data licence](https://img.shields.io/badge/data%20licence-CC--BY--4.0-13b89a?style=flat-square)](LICENSE-DATA.md)
[![Languages](https://img.shields.io/badge/docs-English%20%7C%20%D8%A7%D9%84%D8%B9%D8%B1%D8%A8%D9%8A%D8%A9-08705f?style=flat-square)](https://m0-ar.github.io/mcpforge/preview.html?lang=ar)

**New to MCP?** [Read 🌱 Beginner guide](#-beginner-guide--read-this-and-you-are-a-professional) — a plain-language walkthrough from zero to a running server.

</div>

## In one minute

**The problem.** Every API already has a contract, usually an OpenAPI or Swagger document. MCP clients need a different contract: named tools with strict schemas, honest safety annotations, validated results, and evidence of what was called. Rebuilding that by hand for every API is slow, repetitive, and easy to get wrong.

**What this does.** `mcpforge` reads an OpenAPI or Swagger spec and serves a working MCP server. Every API operation becomes one predictable tool. Arguments are validated before any upstream request; JSON responses are checked against declared output schemas; upstream access is HTTPS-first with private-address blocking, redirect revalidation, timeouts, and size caps; credentials are scoped to matching security requirements; and every tool call can be written to a hash-chained audit log. It runs over stdio or Streamable HTTP with no required third-party runtime dependencies.

**Why it is credible.** The repository ships the real engine, not a slide deck. The Python suite has **252 passing tests** (3 optional live-corpus tests skipped) with **93% branch coverage** and a 90% gate. The live browser showcase runs the real Python package in your browser through Pyodide; only the upstream API is an in-memory simulation built from repository fixtures. The static site verifier checks links, anchors, metadata, media contracts, and required assets.

**Who it is for.** Platform and backend teams exposing existing services to MCP clients; security reviewers who want scoped credentials, safer upstream calls, and review checks; maintainers who want a transparent, dependency-free implementation; and learners who want to understand the whole path from HTTP API to protocol call.

## Demo

![Animated capture of the mcpforge showcase: live product screens, mission game and quiz](assets/demo.gif)

The silent video version is [`assets/demo.mp4`](assets/demo.mp4).

## Try it

| What | Open it |
| --- | --- |
| Interactive showcase (starts here) | [m0-ar.github.io/mcpforge](https://m0-ar.github.io/mcpforge/) |
| Showcase page with live tour, video, game and quiz | [preview.html](https://m0-ar.github.io/mcpforge/preview.html) |
| Demo hub for all five product screens | [demo/index.html](https://m0-ar.github.io/mcpforge/demo/index.html) |
| Spec Studio — edit a spec and forge tools | [demo/studio.html](https://m0-ar.github.io/mcpforge/demo/studio.html) |
| Tool Explorer — search the generated catalog | [demo/catalog.html](https://m0-ar.github.io/mcpforge/demo/catalog.html) |
| Review Doctor — run the static review checks | [demo/doctor.html](https://m0-ar.github.io/mcpforge/demo/doctor.html) |
| Protocol Console — send real JSON-RPC messages | [demo/console.html](https://m0-ar.github.io/mcpforge/demo/console.html) |
| Audit Trail — verify, tamper and restore the chain | [demo/audit.html](https://m0-ar.github.io/mcpforge/demo/audit.html) |
| Arabic RTL showcase | [preview.html?lang=ar](https://m0-ar.github.io/mcpforge/preview.html?lang=ar) |
| Source code | [github.com/M0-AR/mcpforge](https://github.com/M0-AR/mcpforge) |

### Quick start in three steps

**1. Get the code** (Python 3.10 or newer):

```bash
git clone https://github.com/M0-AR/mcpforge.git
cd mcpforge
```

**2. Install it.** JSON specs need no extra packages; add `yaml` for YAML specs:

```bash
python -m pip install -e ".[yaml]"
```

**3. Inspect a spec and start a server:**

```bash
mcpforge doctor examples/widgets.json
mcpforge tools examples/widgets.json
mcpforge serve examples/widgets.json --http 127.0.0.1:8765
```

Then send a request to `http://127.0.0.1:8765/mcp` (see the [Beginner guide](#-beginner-guide--read-this-and-you-are-a-professional) for a ready-to-paste `curl` command).

## Screenshots

All captures come from the running product. The full English and Arabic galleries live in [`assets/screenshots/`](assets/screenshots/).

| Spec Studio | Tool Explorer |
| --- | --- |
| ![Spec Studio editing an OpenAPI spec beside forged tool results](assets/screenshots/demo-studio-en.png) | ![Tool Explorer showing 13 generated Seed Supply tools, charts and filters](assets/screenshots/demo-catalog-en.png) |
| **Review Doctor** | **Protocol Console** |
| ![Review Doctor showing static findings, scenario switcher and health summary](assets/screenshots/demo-doctor-en.png) | ![Protocol Console sending real JSON-RPC requests and showing replies](assets/screenshots/demo-console-en.png) |
| **Audit Trail** | **Arabic RTL showcase** |
| ![Audit Trail showing a verified hash chain and tamper controls](assets/screenshots/demo-audit-en.png) | ![Arabic right-to-left showcase home page with interactive hero](assets/screenshots/showcase-home-ar.png) |

## Features

- **OpenAPI 3.x and Swagger 2.0 input.** JSON or YAML from a local file or URL. `$ref` values are resolved and validated at load time, including specs split over several files (`$ref: ./paths/users.yaml`), which are bundled into one document.
- **One strict tool per operation.** Never a catch-all request tool. Names are sanitized, stable, unique, and capped at 64 characters; each tool gets a title, description, and annotations derived from the operation.
- **Strict input schemas.** Every root schema is an object with `additionalProperties: false`; required fields, patterns, bounds, and nested objects are checked before any upstream call.
- **Validated structured output.** JSON success responses declare `outputSchema`, are validated against it, and return `structuredContent`. A mismatch becomes a clear tool error. For a spec that disagrees with its own API, `--output-schema warn` returns such responses with a warning instead (and then does not advertise `outputSchema`). An `outputSchema` that is over 64 KiB or does not describe an object is still enforced but left out of `tools/list`; a reply that is not an object (such as a list) comes back as `{"result": ...}`, as MCP clients require. Gzip or deflate response bodies are decoded within the response cap. A spec's `oneOf` is checked as "matches at least one branch" (`anyOf`), because OpenAPI branches often overlap (a slug is also a string next to a `format: uuid` branch).
- **Two transports.** Newline-delimited JSON-RPC over stdio for local clients, and stateless Streamable HTTP (`POST /mcp`, JSON responses, no session IDs) for network access. The HTTP server binds to loopback by default, requires a bearer token for non-loopback binds, checks browser origins, and supports optional TLS.
- **MCP message protocol.** Implements `2026-07-28` message behavior — `server/discover`, `tools/list`, `tools/call`, `ping`, discovery metadata, and cache hints — and remains compatible with four earlier versions (`2025-11-25`, `2025-06-18`, `2025-03-26`, `2024-11-05`, including `initialize`).
- **Safer upstream access.** HTTPS by default; private, loopback, and other non-global addresses blocked after DNS resolution; repeatable host allowlists; redirects off by default and limited to 3 revalidated hops; credentials stripped on cross-origin redirects; 30-second default timeout (for the whole response body too, so a server that trickles bytes cannot hold a call); 512 KiB default response cap; one retry after a dropped connection, for GET/HEAD/OPTIONS only; client-managed headers rejected.
- **Scoped credentials.** Read an upstream credential from an environment variable with `--auth-env` and inject it as a header, query parameter, or cookie only for operations whose OpenAPI security requirements match. Operations with `security: []` never receive it.
- **Review Doctor.** `mcpforge doctor` checks spec loading, tool quality, schema strictness, base-URL policy, auth configuration, output schemas, prompt-injection heuristics, and oversized-tool warnings. With `--url` it can probe a live endpoint for auth rejection, discovery, `tools/list`, unknown-tool errors, and `ping`.
- **Tamper-evident audit log.** Each `tools/call` appends one JSON line with sequence, timestamp, tool, result, duration, argument digest, previous hash, algorithm, and entry hash. Plain SHA-256 is available for local evidence; adding `--audit-hmac-env` switches entries to HMAC-SHA256. `mcpforge audit-verify` checks entries and links offline.
- **Launcher generation.** `mcpforge emit` writes an executable Python launcher with your chosen options without embedding secret values.
- **Browser showcase with real engine.** Five connected screens — Spec Studio, Tool Explorer, Review Doctor, Protocol Console, and Audit Trail — share one Pyodide-loaded `mcpforge` engine. The showcase adds an interactive hero, a Three.js pipeline explainer, a silent product video, a four-mission learning game, a four-level quiz, and a plain-language guide, all in English and Arabic RTL.
- **Packaging and automation.** A multi-stage, non-root Dockerfile; CI on Python 3.10–3.13; static site verification; tests for links, anchors, assets, and media contracts; issue and pull-request templates; Dependabot; and a tag-driven release workflow for distributions, checksums, provenance attestation, GitHub Release assets, a GHCR image, and optional PyPI Trusted Publishing.

> **Protocol status:** Message-level `2026-07-28` behavior is implemented and tested. The Streamable HTTP layer does **not** yet enforce the `2026-07-28` request-metadata headers (`MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`) or return `-32020 HeaderMismatch` when they are missing or disagree with the body. Treat this release as compatible at the message layer, not certified for strict `2026-07-28` HTTP transport compliance.

## User stories

- **As a platform engineer**, I want to expose an existing REST API to MCP clients from its OpenAPI contract so that teams can use the API as tools without writing a custom server.
- **As a security reviewer**, I want strict schemas, scoped credentials, safer upstream networking, and a verifiable audit trail so that I can evaluate an integration with evidence instead of assumptions.
- **As a backend developer**, I want a local review command and machine-readable output so that I can catch vague names, missing auth, unsafe base URLs, and risky descriptions before release.
- **As a workshop learner**, I want a guided game and a zero-to-pro quiz grounded in the real project data so that I can understand MCP concepts by doing instead of memorizing definitions.
- **As a maintainer**, I want a dependency-free runtime, a static browser showcase, and reproducible checks so that the project stays easy to run, audit, and contribute to.

## 🌱 Beginner guide — read this and you are a professional

No prior MCP, OpenAPI, or packaging experience is assumed. Read the seven parts in order, run the commands, and by the end you will have inspected a spec, run a static review, started both kinds of server, and verified an audit log.

### 1. The idea in one minute

An **API** is something you call over HTTP. An **OpenAPI document** describes that API: its paths, parameters, request bodies, and responses. An **MCP server** is a small service that exposes **tools** to an MCP client. The client asks, "What tools do you have?" and then "Please call this tool with these arguments."

`mcpforge` turns the first document into the second. It loads the spec, creates one tool per operation with a strict input schema, validates arguments before calling the API, validates the API response, and speaks the result back using MCP over stdio or Streamable HTTP. Think of OpenAPI as the menu, MCP as the language the waiter speaks to the table, and `mcpforge` as the kitchen pass that turns every menu item into a precise, checked order.

### 2. Install and list the tools

From the repository root:

```bash
python -m pip install -e ".[yaml]"
mcpforge tools examples/widgets.json
```

You should see five tools. Each API operation becomes exactly one tool:

| Tool | Method and path | Access | Output |
| --- | --- | --- | --- |
| `list_widgets` | `GET /widgets` | read | structured |
| `create_widget` | `POST /widgets` | write | structured |
| `get_widget` | `GET /widgets/{id}` | read | structured |
| `update_widget` | `PUT /widgets/{id}` | write | structured |
| `delete_widget` | `DELETE /widgets/{id}` | write | text |

Add `--json` to see full schemas, descriptions, and annotations. The two read operations are marked read-only; the write operations are not. Notice that there is no generic "request anything" tool.

### 3. Run the review doctor

```bash
mcpforge doctor examples/widgets.json
```

For this example you should see `4 passed, 0 warnings, 0 failed, 2 info, 0 skipped`. The two informational notes say that `delete_widget` has no JSON output schema and that no upstream auth is configured. `doctor` is static here: it does not call the API.

If a spec has a real problem — an unsafe base URL, a catch-all tool name, an ambiguous name, a too-large tool surface, or a description that looks like a prompt-injection attempt — this is where it appears. Add `--json` for machine-readable output. Exit code `1` means at least one check failed, which makes it useful in CI. `doctor --url http://127.0.0.1:8765/mcp` adds live checks against a running server.

### 4. Talk to the server over stdio

stdio is the simplest MCP transport: the client starts the process, sends one JSON object per line on stdin, and reads one JSON object per line on stdout.

```bash
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{}}' \
  | python -m mcpforge serve examples/widgets.json
```

You should get back a discovery result listing the supported protocol versions (`2026-07-28`, `2025-11-25`, `2025-06-18`, `2025-03-26`, `2024-11-05`), server name, cache settings, and instructions. Change the method to `tools/list` to see every generated tool definition. In a real MCP client, register the server as a command that runs `python -m mcpforge serve /path/to/spec.json`.

### 5. Serve Streamable HTTP

```bash
mcpforge serve examples/widgets.json --http 127.0.0.1:8765
```

The MCP endpoint is `POST /mcp`. In another terminal:

```bash
curl -sS http://127.0.0.1:8765/mcp \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
```

The response is a JSON-RPC message containing the tool catalog. For a non-loopback listener, create a bearer token and point `--http-token-env` at it:

```bash
export MCP_HTTP_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
mcpforge serve api.yaml --http 0.0.0.0:8765 --http-token-env MCP_HTTP_TOKEN
```

The server refuses an unauthenticated non-loopback bind unless you pass `--allow-insecure-bind`, which is intentionally explicit. Browser origins are rejected unless you allow them with `--allow-origin`.

### 6. Add and verify an audit trail

Each `tools/call` appends a line to the audit log. Arguments are stored as a digest, not in plaintext, and each entry includes the previous entry's hash.

```bash
export AUDIT_KEY="a-long-random-secret"
mcpforge serve examples/widgets.json --http 127.0.0.1:8765 \
  --audit-log audit.jsonl --audit-hmac-env AUDIT_KEY
```

After making at least one tool call, verify the file in another terminal:

```bash
mcpforge audit-verify audit.jsonl --audit-hmac-env AUDIT_KEY
```

If someone edits an entry, verification reports the line where the chain breaks; if an existing entry is removed, the next link no longer matches. Keep the HMAC key outside the log file: someone who can rewrite the entire file could otherwise recompute a plain hash chain. The same chain is exercised live in the showcase's Audit Trail screen.

### 7. Open the interactive showcase

Serve the repository root as static files and open the showcase in a browser:

```bash
python -m http.server 8765
# Open http://127.0.0.1:8765/preview.html
```

The first demo launch downloads Pyodide from jsDelivr, so it needs network access and takes a few seconds. Add `?lang=ar` for Arabic RTL. Try the live tour, the four-mission game, and one quiz level; every number and answer comes from the repository's real specs, rules, and test data.

You have now loaded a spec, generated a catalog, run static review checks, spoken MCP over stdio and HTTP, audited calls, and seen the browser engine. You will know more than most interview candidates.

## How it works

| Stage | What happens | Where it lives |
| --- | --- | --- |
| 1. Load | Read JSON or YAML from a path or URL, bundle split-file `$ref`s, enforce size limits, normalize Swagger 2.0 to OpenAPI 3, resolve `$ref` pointers, and validate structure. | `mcpforge/spec.py` |
| 2. Select | Apply include/exclude regexes, HTTP method filters, tag filters, and maximum-tool limits deterministically. | `mcpforge/spec.py`, `mcpforge/tools.py` |
| 3. Forge | Turn each operation into one tool with a sanitized name, description, annotations, strict input schema, and optional output schema. | `mcpforge/tools.py`, `mcpforge/schema.py` |
| 4. Serve | Speak MCP JSON-RPC over stdio or stateless Streamable HTTP; answer `server/discover`, `tools/list`, `tools/call`, `ping`, and legacy `initialize`. | `mcpforge/protocol.py`, `stdio_server.py`, `http_server.py` |
| 5. Guard | Validate arguments locally, enforce URL and DNS address policy, inject scoped credentials, manage redirects/timeouts/size caps, and validate the JSON response. | `mcpforge/upstream.py`, `mcpforge/schema.py` |
| 6. Review and record | Run static or live review checks and append hash-chained audit entries that can be verified offline. | `mcpforge/doctor.py`, `mcpforge/audit.py` |

### What runs in the browser showcase

| Layer | In the showcase |
| --- | --- |
| Spec loading, normalization, catalog generation | Real `mcpforge` Python code running through Pyodide 314.0.8 |
| Doctor static checks, schema validation, protocol dispatch, audit hashing and verification | Real `mcpforge` Python code |
| JSON-RPC conversation in Protocol Console | Real `McpServerCore.dispatch` |
| Upstream API replies | Deterministic in-memory Seed Supply simulation built from `tests/fixtures/seed_data.json` and `tests/fixtures/seed_api.json` |
| Shared demo state | `localStorage` and `BroadcastChannel`, so a spec forged in one screen appears in the others |

The simulation boundary matters: the browser demo does not call external APIs and does not upload your spec. It runs real protocol, schema, doctor, and audit logic with a local Upstream so it works without a backend. Do not enter secrets into any web page.

## Run, rebuild and test

### Run the CLI

```bash
python -m pip install -e ".[yaml]"   # runtime + YAML support
python -m mcpforge --help
mcpforge tools examples/widgets.json --json
mcpforge doctor examples/widgets.json
mcpforge serve examples/widgets.json
mcpforge serve examples/widgets.json --http 127.0.0.1:8765
mcpforge emit examples/widgets.json -o run_widgets.py
```

### Run tests and checks

```bash
python -m pip install -e ".[test]"
ruff check mcpforge tests scripts
python -m pytest -q --cov=mcpforge --cov-branch --cov-report=term-missing
python scripts/verify_site.py
```

The default suite currently reports **252 passed, 3 skipped** (the three skips are the opt-in live spec-corpus tier, enabled with `MCPFORGE_SPEC_CORPUS`) and **93% branch coverage** against a 90% gate. `tests/test_site.py` also verifies social-card dimensions, GIF/video contracts, English and Arabic screenshots, showcase section order, and localization assets.

### Rebuild generated showcase data and media

After changing the demo seed spec, doctor rules, or package metadata, regenerate the key numbers shown on the showcase:

```bash
python scripts/build_site_stats.py
python scripts/build_site_stats.py --check   # fail if the checked-in file is stale
```

To recapture posters and screenshots from the real pages with Playwright:

```bash
python -m pip install -e ".[site]"
python -m playwright install chromium
python scripts/capture_media.py                 # all demo posters, screenshots and showcase captures
python scripts/capture_media.py --only studio catalog --skip-showcase
```

The demo pages need Chromium's software-WebGL flags (`--use-gl=angle --use-angle=swiftshader --enable-unsafe-swiftshader`); the capture script supplies them.

### Build distributions and container

```bash
python -m pip install build twine
python -m build
python -m twine check --strict dist/*
```

The Dockerfile is multi-stage and runs as non-root user `10001`:

```bash
docker build -t mcpforge .
docker run --rm mcpforge --help
docker run --rm -i -v "$PWD/examples:/work:ro" mcpforge serve /work/widgets.json <<'EOF'
{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{}}
EOF
```

Before publishing a release, update the version in `pyproject.toml` and `CHANGELOG.md`.

## Controls

| Surface | How to use it |
| --- | --- |
| Showcase navigation | Skip link jumps to main content. Header links jump to sections. The language switch toggles English and Arabic RTL and remembers the choice. |
| Hero visual | Move the pointer to tilt it; click a tool chip to feature it; click the background or use Tab then Enter/Space/arrow keys to cycle tools. "Pause animation" stops motion. Reduced-motion preference starts paused with a still view. |
| Live tour tabs | Click a tab or use Left/Right arrows (direction flips in RTL), Home, and End to move focus; Enter or Space selects. Each tab first shows a poster and a "Launch interactive demo" button. Only the active tab loads an iframe; switching removes the old one. "Open full screen" opens the same demo in a new tab. |
| Pipeline scene | Drag to orbit, click a node or a stage pill to inspect it, and use "Pause tour" to stop the camera. If WebGL is unavailable, a text fallback lists the same stages. |
| Mission game | Four cumulative missions. Click an answer, tap it, or press `1`–`4`; press `U` or use "Undo last mission" to step back. Progress saves locally. The finale compares your rulebook with the project's real behaviour. |
| Quiz | Four levels of eight questions. Options are shuffled per session. A short explanation appears after each answer; missed questions collect in the review deck. Score 6/8 to unlock the next level. Progress and best scores save locally; "Reset quiz progress" clears them. |
| Demo screens | Spec Studio: edit the spec, choose presets, set filters, build. Tool Explorer: click chart bars or method chips, search, select a tool, send it to the console. Review Doctor: switch scenarios and filter findings. Protocol Console: load presets or tools, edit params, send, copy replies. Audit Trail: run sample calls, verify, tamper, restore, reset, and toggle HMAC mode. |
| CLI | `mcpforge --help`, and `--help` on each subcommand (`serve`, `tools`, `doctor`, `emit`, `audit-verify`). |

## Folder layout

```text
.
├── mcpforge/                 # Python package: spec, tools, schema, protocol, transports, upstream, doctor, audit, CLI
├── demo/                     # Five connected browser demo screens, shared engine bridge and styling
├── assets/
│   ├── css/                  # Showcase styles
│   ├── data/                 # Generated site-stats.json
│   ├── demo/                 # Video poster and screen posters
│   ├── i18n/                 # Arabic dictionaries for showcase and demo
│   ├── js/                   # Showcase controller, i18n, Three.js scenes, game and quiz data
│   ├── media/                # Social-card source artwork
│   ├── screenshots/          # Real English and Arabic screenshots
│   └── vendor/three/         # Pinned Three.js copy with its MIT licence
├── examples/                 # Example OpenAPI specs including widgets.json
├── scripts/                  # Site verifier, stats generator and media capture
├── tests/                    # Unit, integration, transport, CLI, property, seed and site tests
│   └── fixtures/             # Synthetic Seed Supply data, golden outputs and test specs
├── .github/                  # CI/release workflows, Dependabot, issue and PR templates
├── preview.html              # Interactive showcase
├── index.html                # Pages root redirect that preserves query and hash
├── 404.html                  # Pages 404 fallback that finds the project root
├── .nojekyll                 # Serve static files without Jekyll
├── pyproject.toml            # Package metadata, extras and coverage gate
├── Dockerfile                # Multi-stage non-root container
├── LICENSE                   # MIT for code
├── LICENSE-DATA.md           # CC-BY-4.0 for original data and media
├── CITATION.cff              # Citation metadata
├── CONTRIBUTING.md           # Contribution workflow and licensing
├── SECURITY.md               # Private vulnerability reporting and security model
└── CODE_OF_CONDUCT.md        # Contributor Covenant 2.1
```

## Honest limits

- **The browser demo is not a live upstream.** It runs the real Python package through Pyodide, but upstream API replies come from a deterministic in-memory simulation. The page downloads Pyodide and pinned packages from jsDelivr on first use and must not be given secrets.
- **MCP transport headers are incomplete.** Message-level `2026-07-28` behavior is implemented, but Streamable HTTP does not yet enforce `MCP-Protocol-Version`, `Mcp-Method`, or `Mcp-Name`, and does not return `-32020 HeaderMismatch`. The project makes no claim of strict `2026-07-28` HTTP transport compliance.
- **Audit evidence has boundaries.** A plain hash chain detects edits and removed existing entries, not truncation from the end or a complete rewrite by someone who controls the file. HMAC-SHA256 strengthens evidence only when the key is stored outside the log.
- **Doctor is a review aid, not a proof.** Heuristics can flag likely prompt-injection text and configuration problems, but they cannot prove an API or its descriptions are safe. Live checks only exercise the endpoints and cases they are given.
- **External `$ref` files come only from the spec's own place.** For a URL spec they must be on the same origin; for a file spec, inside the spec's folder. References to other hosts are never fetched: that part of the spec is ignored with a warning, and the rest works. Bundle those into one document to use them.
- **YAML needs the optional extra.** JSON works on the standard library alone; YAML parsing requires `PyYAML` (`mcpforge[yaml]`). Live spec-corpus tests are optional and skipped by default.
- **Security escape hatches weaken defaults.** `--allow-http`, `--allow-private-hosts`, `--allow-insecure-bind`, and permissive origins are for local development and should not be used on untrusted networks.
- **Showcase media and WebGL.** The showcase video and demo screenshots are real captures, not mockups. Software rendering can be slower; the 3D scene has a text fallback when WebGL is unavailable. The site needs network access for the CDN-loaded Python runtime.
- **No package is published on PyPI by default.** Install from the repository or use the release artifacts produced by the tag workflow.

## Roadmap

- [ ] Enforce `MCP-Protocol-Version`, `Mcp-Method`, and `Mcp-Name` headers and return `-32020 HeaderMismatch` in Streamable HTTP mode.
- [ ] Add more worked OpenAPI examples and a security-review cookbook.
- [ ] Expand audit destinations while keeping the local hash-chain verifier as the reference implementation.
- [ ] Keep the browser showcase in sync with every protocol and review-rule change.

## License and commercial use

- **Code:** [MIT](LICENSE). You may use, modify, distribute, and sell the code, including commercially, provided the copyright and permission notice are preserved.
- **Original data and media:** [CC-BY-4.0](LICENSE-DATA.md). This covers the synthetic Seed Supply fixtures, golden test data, example specs, demo copy, posters, screenshots, GIF, video, and social images. Give appropriate credit, link to the licence, and indicate changes.
- **Third-party software:** Three.js is MIT-licensed and keeps its own licence under `assets/vendor/three/`. Pyodide is downloaded from jsDelivr at runtime and is not redistributed in this repository.
- **No paid tier.** There is no dual licence or paid edition. Custom or commercial integration requests can be opened through the repository's public [commercial/custom request issue form](https://github.com/M0-AR/mcpforge/issues/new?template=commercial_request.yml); do not include confidential information in a public issue.
- **No warranty.** The software is provided "as is", without warranty of any kind. See [LICENSE](LICENSE) for the full text.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, test expectations, showcase checks, and pull-request steps. In short:

```bash
python -m pip install -e ".[test]"
ruff check mcpforge tests scripts
python -m pytest -q --cov=mcpforge --cov-branch --cov-report=term-missing
python scripts/verify_site.py
```

By contributing code you agree to release it under the MIT licence; by contributing original data, fixtures, screenshots, or media you agree to release them under CC-BY-4.0. Do not contribute material you do not have the right to license. Participation follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as described in [SECURITY.md](SECURITY.md); never open a public issue for a vulnerability. Use the repository's [bug report](https://github.com/M0-AR/mcpforge/issues/new?template=bug_report.yml) and feature-request templates for other changes.

## Citing

Machine-readable citation metadata is in [`CITATION.cff`](CITATION.cff). If you use mcpforge in research or teaching, cite:

```text
mcpforge contributors. (2026). mcpforge (Version 1.0.0) [Computer software].
MIT licence. https://github.com/M0-AR/mcpforge
```

## Credits and data sources

- **Synthetic Seed Supply data:** `tests/fixtures/seed_data.json` and `seed_api.json` are original synthetic fixtures created for this project. They contain no real customer data; email addresses use reserved `.test` and `.example` domains. Licensed CC-BY-4.0.
- **Golden fixtures and examples:** `tests/fixtures/golden/` and `examples/widgets.json` are original project data and examples, licensed CC-BY-4.0.
- **Screenshots, posters, GIF, video and social images:** captured from the running project and licensed CC-BY-4.0. See [LICENSE-DATA.md](LICENSE-DATA.md) for the full data-source table.
- **Three.js revision 186:** vendored under `assets/vendor/three/`, MIT licensed by the Three.js authors; its licence file is included.
- **Pyodide 314.0.8:** loaded from jsDelivr only when a browser demo starts; not redistributed in the repository. See https://pyodide.org for its licence and project details.
- **Build tooling:** standard Python packaging tools, pytest, Hypothesis, Ruff, and Playwright are used for development and testing, not required at runtime.
