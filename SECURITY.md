# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 1.0.x | Yes |
| < 1.0 | No |

## Reporting a vulnerability

Please report vulnerabilities privately through the repository's **Security → Report a vulnerability** form: https://github.com/M0-AR/mcpforge/security/advisories/new . Do not open a public issue, and do not send real names, credentials, private API specifications, or production audit logs.

Include:

- affected version and Python version,
- the transport and relevant CLI flags,
- a minimal reproduction or proof of concept,
- impact and any suggested mitigation.

Please avoid including live credentials, private API specifications, or audit logs with sensitive values. We will acknowledge the report, investigate, and coordinate disclosure with you.

## Security model

mcpforge sits between an MCP client and an HTTP API. Its defensive goals are:

- **Strict inputs:** tool arguments are validated against generated JSON Schema before an upstream request is made.
- **Bounded outputs:** upstream JSON is validated against the declared `outputSchema`; non-JSON bodies are handled as errors or text according to the spec contract.
- **Safer upstream access:** HTTPS is required by default, private and loopback addresses are blocked after DNS resolution, redirects are off by default, and every redirect hop is revalidated when enabled. Host allowlists, timeouts, response-size caps, and cross-origin credential stripping reduce exposure.
- **Scoped credentials:** credentials are read from environment variables and attached only to operations whose OpenAPI security requirements match the configured credential.
- **Auditability:** each `tools/call` appends a hash-chained audit entry. An HMAC-SHA256 chain is available for stronger tamper evidence; the plain hash chain detects accidental corruption and casual edits but does not stop an attacker who can rewrite the whole file.
- **Server exposure:** HTTP mode binds to loopback by default. Non-loopback binding requires a bearer token unless the operator explicitly opts into an insecure bind. Browser origins are denied unless explicitly allowed.

## Known limitations and operator responsibilities

- `--allow-http`, `--allow-private-hosts`, and `--allow-insecure-bind` weaken security and are intended for local development only.
- The audit log is a local file; protect it with file permissions and an HMAC key stored outside the log. Log truncation from the end is not detectable by hash-chain verification alone.
- Tool descriptions and upstream error bodies come from API specs and servers you choose to trust. `mcpforge doctor` flags likely prompt-injection patterns as a review aid, not as a proof of safety.
- The browser showcase runs Python locally in the visitor's browser via Pyodide. Its upstream API is an in-memory simulation over seed data, while protocol, schema, doctor, and audit logic run the real repository code. Do not enter secrets into the demo.
- No software is guaranteed free of defects. Report suspected issues privately as described above.
