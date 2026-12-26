from __future__ import annotations

import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from typing import Any

from . import __version__
from .errors import UpstreamError
from .tools import ParamSpec, ToolBinding

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
CHARSET_RE = re.compile(r"charset\s*=\s*\"?([^\";\s]+)", re.I)
FORBIDDEN_REQUEST_HEADERS = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "upgrade",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
}
PATH_TEMPLATE_RE = re.compile(r"\{([^{}]+)\}")


@dataclass
class AuthConfig:
    location: str
    name: str
    value: str
    prefix: str = ""


@dataclass
class CallerOptions:
    timeout: float = 30.0
    max_response_bytes: int = 524288
    allow_http: bool = False
    allow_private_hosts: bool = False
    allow_hosts: tuple[str, ...] = ()
    allow_redirects: bool = False
    max_redirects: int = 3
    extra_headers: dict[str, str] = field(default_factory=dict)
    auth: AuthConfig | None = None


@dataclass
class UpstreamResponse:
    status: int
    reason: str
    headers: dict[str, str]
    body: bytes
    text: str
    content_type: str
    is_json: bool
    json_value: Any
    json_error: str | None
    truncated: bool
    is_text: bool
    url: str


def _host_matches(hostname: str, patterns: tuple[str, ...]) -> bool:
    host = hostname.lower().rstrip(".")
    for pattern in patterns:
        normalized = pattern.strip().lower().rstrip(".")
        if not normalized:
            continue
        if normalized.startswith("*."):
            suffix = normalized[1:]
            if host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif normalized.startswith("."):
            if host.endswith(normalized) and len(host) > len(normalized):
                return True
        elif host == normalized:
            return True
    return False


def validate_upstream_url(
    url: str,
    options: CallerOptions,
    *,
    resolve_dns: bool = True,
) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as exc:
        raise UpstreamError(f"invalid upstream URL: {exc}") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise UpstreamError("upstream URL must be an absolute https:// URL")
    if scheme == "http" and not options.allow_http:
        raise UpstreamError(
            "upstream URL uses plain http; pass --allow-http to permit it (not recommended)"
        )
    if not parsed.hostname:
        raise UpstreamError("upstream URL has no host")
    if parsed.username is not None or parsed.password is not None:
        raise UpstreamError("credentials in upstream URLs are not allowed; use --auth-env")
    if parsed.fragment:
        raise UpstreamError("upstream URL must not contain a fragment")
    try:
        parsed.port
    except ValueError as exc:
        raise UpstreamError(f"upstream URL has an invalid port: {exc}") from exc
    hostname = parsed.hostname
    if options.allow_hosts and not _host_matches(hostname, options.allow_hosts):
        raise UpstreamError(
            f"upstream host {hostname!r} is not in the allowed host list"
        )
    if resolve_dns and not options.allow_private_hosts:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            error_class = TransientUpstreamError if exc.errno == socket.EAI_AGAIN else UpstreamError
            raise error_class(f"could not resolve upstream host {hostname!r}: {exc}") from exc
        except OSError as exc:
            raise UpstreamError(f"could not resolve upstream host {hostname!r}: {exc}") from exc
        if not infos:
            raise UpstreamError(f"upstream host {hostname!r} did not resolve to any address")
        for info in infos:
            address = info[4][0].split("%", 1)[0]
            try:
                ip = ipaddress.ip_address(address)
            except ValueError:
                continue
            if not ip.is_global or ip.is_multicast:
                raise UpstreamError(
                    f"upstream host {hostname!r} resolves to non-public address {ip}; "
                    "pass --allow-private-hosts for local or private APIs"
                )
    return url


def _validate_header(name: str, value: str) -> None:
    if not isinstance(name, str) or not HEADER_NAME_RE.fullmatch(name):
        raise UpstreamError(f"invalid HTTP header name: {name!r}")
    if any(ch in value for ch in ("\r", "\n", "\x00")):
        raise UpstreamError(f"HTTP header {name!r} contains a newline or NUL byte")


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _quote_component(value: Any, safe: str = "") -> str:
    return urllib.parse.quote(_scalar(value), safe=safe)


def _encode_query_value(value: Any, allow_reserved: bool) -> str:
    safe = "-._~" + ("!$&'()*+,;=:@/?" if allow_reserved else "")
    return urllib.parse.quote(_scalar(value), safe=safe)


def _encode_query_key(value: str, safe: str = "") -> str:
    return urllib.parse.quote(value, safe="-._~" + safe)


def _style_pair(prefix: str, value: Any, style: str, explode: bool) -> str:
    scalar = _quote_component(value)
    if isinstance(value, list):
        if style == "label":
            if explode:
                return "." + ".".join(_quote_component(item) for item in value)
            return "." + ",".join(_quote_component(item) for item in value)
        if style == "matrix":
            if explode:
                return "".join(f";{prefix}={_quote_component(item)}" for item in value)
            return f";{prefix}=" + ",".join(_quote_component(item) for item in value) if value else ""
        return ",".join(_quote_component(item) for item in value)
    if isinstance(value, dict):
        if style == "label":
            if explode:
                return "." + ".".join(
                    f"{_quote_component(k)}={_quote_component(v)}" for k, v in value.items()
                )
            flat = ",".join(
                part for k, v in value.items() for part in (_quote_component(k), _quote_component(v))
            )
            return "." + flat
        if style == "matrix":
            if explode:
                return "".join(
                    f";{_quote_component(k)}={_quote_component(v)}" for k, v in value.items()
                )
            flat = ",".join(
                part for k, v in value.items() for part in (_quote_component(k), _quote_component(v))
            )
            return f";{prefix}={flat}"
        if explode:
            return ",".join(
                f"{_quote_component(k)}={_quote_component(v)}" for k, v in value.items()
            )
        return ",".join(
            part for k, v in value.items() for part in (_quote_component(k), _quote_component(v))
        )
    if style == "label":
        return "." + scalar
    if style == "matrix":
        return f";{prefix}={scalar}"
    return scalar


def _serialize_path_param(param: ParamSpec, value: Any) -> str:
    if value is None:
        raise UpstreamError(f"path parameter {param.name!r} cannot be null")
    return _style_pair(param.name, value, param.style, param.explode)


def _serialize_header_param(param: ParamSpec, value: Any) -> str:
    if isinstance(value, list):
        return ",".join(_scalar(item) for item in value)
    if isinstance(value, dict):
        if param.explode:
            return ",".join(f"{k}={_scalar(v)}" for k, v in value.items())
        return ",".join(part for k, v in value.items() for part in (str(k), _scalar(v)))
    return _scalar(value)


def _query_pairs_for_param(param: ParamSpec, value: Any) -> list[tuple[str, str]]:
    if value is None:
        return []
    name = param.name
    allow = param.allow_reserved
    encoded_name = _encode_query_key(name)

    def encoded_key(raw):
        return _encode_query_key(str(raw))

    def validate(raw):
        return _encode_query_value(raw, allow)

    if param.style == "deepObject" and isinstance(value, dict):
        pairs = []
        key_safe = _encode_query_key(name, safe="[]")
        for child_key, child_value in value.items():
            child_name = f"{key_safe}[{_encode_query_key(str(child_key), safe='[]')}]"
            if isinstance(child_value, list):
                for item in child_value:
                    pairs.append((child_name, validate(item)))
            elif isinstance(child_value, dict):
                pairs.append((child_name, validate(json.dumps(child_value, separators=(",", ":")))))
            else:
                pairs.append((child_name, validate(child_value)))
        return pairs
    if isinstance(value, list):
        if param.style == "spaceDelimited":
            return [(encoded_name, validate(" ".join(_scalar(item) for item in value)))]
        if param.style == "pipeDelimited":
            return [(encoded_name, validate("|".join(_scalar(item) for item in value)))]
        if param.style == "form" and param.explode:
            return [(encoded_name, validate(item)) for item in value]
        return [(encoded_name, validate(",".join(_scalar(item) for item in value)))]
    if isinstance(value, dict):
        if param.style == "form" and param.explode:
            return [(encoded_key(k), validate(v)) for k, v in value.items()]
        if param.style in ("spaceDelimited", "pipeDelimited"):
            separator = " " if param.style == "spaceDelimited" else "|"
            flat = separator.join(
                part for k, v in value.items() for part in (str(k), _scalar(v))
            )
            return [(encoded_name, validate(flat))]
        flat = ",".join(part for k, v in value.items() for part in (str(k), _scalar(v)))
        return [(encoded_name, validate(flat))]
    return [(encoded_name, validate(value))]


def _apply_auth_query(pairs: list[tuple[str, str]], auth: AuthConfig) -> None:
    pairs.append(
        (
            _encode_query_key(auth.name),
            _encode_query_value(auth.prefix + auth.value, False),
        )
    )


def _apply_auth_cookie(cookies: list[str], auth: AuthConfig) -> None:
    cookie_value = urllib.parse.quote(auth.prefix + auth.value, safe="")
    cookies.append(f"{auth.name}={cookie_value}")


def _apply_auth_header(headers: dict[str, str], auth: AuthConfig) -> None:
    for existing in [key for key in headers if key.lower() == auth.name.lower()]:
        del headers[existing]
    _validate_header(auth.name, auth.prefix + auth.value)
    headers[auth.name] = auth.prefix + auth.value


def build_request_url(
    binding: ToolBinding,
    arguments: dict,
    options: CallerOptions,
    auth_allowed: bool,
) -> str:
    base = binding.base_url
    if not base:
        raise UpstreamError(
            "No API base URL configured; pass --base-url or set servers[0].url in the spec"
        )
    parsed_base = urllib.parse.urlsplit(base)
    if parsed_base.scheme.lower() not in ("http", "https") or not parsed_base.netloc:
        raise UpstreamError(f"API base URL must be absolute http(s): {base!r}")
    values_by_name = {
        param.name: arguments.get(param.arg)
        for param in binding.params
        if param.location == "path"
    }

    def replace_path(match: re.Match) -> str:
        placeholder = match.group(1)
        param = next(
            (
                item
                for item in binding.params
                if item.location == "path" and item.name == placeholder
            ),
            None,
        )
        if param is None:
            raise UpstreamError(f"path placeholder {{{placeholder}}} has no parameter binding")
        value = values_by_name.get(placeholder)
        return _serialize_path_param(param, value)

    # Some generated specs make path keys unique with a fragment
    # ("/#Action=X", "/{Bucket}#cors") or put a literal query in the path
    # ("/rest?method=x"). A fragment is never sent; a literal query is kept.
    template, _, _ = binding.path.partition("#")
    template, _, literal_query = template.partition("?")
    rendered_path = PATH_TEMPLATE_RE.sub(replace_path, template)
    base_path = parsed_base.path.rstrip("/")
    if not rendered_path.startswith("/"):
        rendered_path = "/" + rendered_path
    joined_path = (base_path + rendered_path) if base_path else rendered_path
    if not joined_path.startswith("/"):
        joined_path = "/" + joined_path
    pairs: list[tuple[str, str | None]] = []
    if parsed_base.query:
        for key, value in urllib.parse.parse_qsl(parsed_base.query, keep_blank_values=True):
            pairs.append((_encode_query_key(key), _encode_query_value(value, False)))
    if literal_query:
        for piece in PATH_TEMPLATE_RE.sub(replace_path, literal_query).split("&"):
            if piece:
                key, sep, value = piece.partition("=")
                pairs.append((key, value if sep else None))
    headers_for_cookies = options.extra_headers
    cookie_parts: list[str] = []
    existing_cookie = None
    for key, value in headers_for_cookies.items():
        if key.lower() == "cookie":
            existing_cookie = value
            break
    if existing_cookie:
        cookie_parts.append(existing_cookie)
    for param in binding.params:
        value = arguments.get(param.arg)
        if param.location == "query":
            pairs.extend(_query_pairs_for_param(param, value))
        elif param.location == "cookie" and value is not None:
            cookie_value = _quote_component(value) if not isinstance(value, (dict, list)) else _quote_component(
                _serialize_header_param(param, value)
            )
            if not re.fullmatch(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+", param.name):
                raise UpstreamError(f"invalid cookie parameter name: {param.name!r}")
            cookie_parts.append(f"{param.name}={cookie_value}")
    if options.auth is not None and auth_allowed:
        if options.auth.location == "query":
            _apply_auth_query(pairs, options.auth)
        elif options.auth.location == "cookie":
            _apply_auth_cookie(cookie_parts, options.auth)
    query = "&".join(key if value is None else f"{key}={value}" for key, value in pairs)
    return urllib.parse.urlunsplit(
        (parsed_base.scheme, parsed_base.netloc, joined_path, query, "")
    )


def _encode_body(binding: ToolBinding, arguments: dict) -> tuple[bytes | None, str | None]:
    if binding.body_arg is None or binding.body_arg not in arguments:
        return None, None
    value = arguments[binding.body_arg]
    kind = binding.body_kind
    if kind == "json":
        try:
            payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise UpstreamError(f"request body is not JSON serializable: {exc}") from exc
        return payload, binding.body_content_type or "application/json"
    if kind == "form":
        if value is None:
            return b"", binding.body_content_type or "application/x-www-form-urlencoded"
        if isinstance(value, str):
            # The spec declares the form body as one string: send it as the
            # already-encoded form text ("a=1&b=2").
            return value.encode("utf-8"), binding.body_content_type or "application/x-www-form-urlencoded"
        if not isinstance(value, dict):
            raise UpstreamError("form request body must be a JSON object or an encoded form string")
        pairs: list[tuple[str, str]] = []
        for key, item in value.items():
            if item is None:
                continue
            if isinstance(item, list):
                for element in item:
                    pairs.append((str(key), _scalar(element)))
            elif isinstance(item, dict):
                pairs.append((str(key), json.dumps(item, ensure_ascii=False, separators=(",", ":"))))
            else:
                pairs.append((str(key), _scalar(item)))
        encoded = urllib.parse.urlencode(pairs).encode("utf-8")
        return encoded, binding.body_content_type or "application/x-www-form-urlencoded"
    if kind == "multipart":
        if not isinstance(value, dict):
            # The spec gives the multipart body a non-object schema (one file or
            # a list of values) and so names no part: send it as the "file" part.
            value = {"file": value}
        boundary = "----mcpforge" + secrets.token_hex(12)
        chunks: list[bytes] = []
        for key, item in value.items():
            if item is None:
                continue
            items = item if isinstance(item, list) else [item]
            for element in items:
                if isinstance(element, dict):
                    rendered = json.dumps(element, ensure_ascii=False, separators=(",", ":"))
                else:
                    rendered = _scalar(element)
                safe_name = (
                    str(key).replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "")
                )
                header = (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{safe_name}"\r\n\r\n'
                ).encode("utf-8")
                chunks.append(header + rendered.encode("utf-8") + b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode("ascii"))
        return b"".join(chunks), f"multipart/form-data; boundary={boundary}"
    if kind == "raw":
        if value is None:
            return b"", binding.body_content_type or "application/octet-stream"
        if isinstance(value, bytes):
            payload = value
        elif isinstance(value, str):
            payload = value.encode("utf-8")
        else:
            payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return payload, binding.body_content_type or "application/octet-stream"
    raise UpstreamError(f"unsupported request body kind: {kind}")


def _build_headers(
    binding: ToolBinding,
    arguments: dict,
    options: CallerOptions,
    auth_allowed: bool,
    body_content_type: str | None,
) -> dict[str, str]:
    headers: dict[str, str] = {
        "Accept": "application/json, */*;q=0.5",
        "User-Agent": f"mcpforge/{__version__}",
        # Some APIs refuse uncompressed responses (HTTP 406); _read_limited
        # decodes gzip/deflate within the response size limit.
        "Accept-Encoding": "gzip, deflate",
    }
    if body_content_type:
        headers["Content-Type"] = body_content_type
    for key, value in options.extra_headers.items():
        _validate_header(key, value)
        if key.lower() in FORBIDDEN_REQUEST_HEADERS:
            raise UpstreamError(f"request header {key!r} is managed by the HTTP client and cannot be set")
        for existing in [name for name in headers if name.lower() == key.lower()]:
            del headers[existing]
        headers[key] = value
    cookies: list[str] = []
    for existing_name in [name for name in headers if name.lower() == "cookie"]:
        cookies.append(headers.pop(existing_name))
    for param in binding.params:
        value = arguments.get(param.arg)
        if param.location != "header" or value is None:
            continue
        rendered = _serialize_header_param(param, value)
        _validate_header(param.name, rendered)
        for existing in [name for name in headers if name.lower() == param.name.lower()]:
            del headers[existing]
        headers[param.name] = rendered
    for param in binding.params:
        value = arguments.get(param.arg)
        if param.location != "cookie" or value is None:
            continue
        if not re.fullmatch(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+", param.name):
            raise UpstreamError(f"invalid cookie parameter name: {param.name!r}")
        cookie_value = _quote_component(
            value if not isinstance(value, (dict, list)) else _serialize_header_param(param, value)
        )
        cookies.append(f"{param.name}={cookie_value}")
    if options.auth is not None and auth_allowed:
        if options.auth.location == "header":
            _apply_auth_header(headers, options.auth)
        elif options.auth.location == "cookie":
            _apply_auth_cookie(cookies, options.auth)
    if cookies:
        headers["Cookie"] = "; ".join(cookies)
    return headers


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_limited(stream, limit: int, timeout: float | None = None) -> tuple[bytes, bool]:
    # The socket timeout bounds each read, not the whole body: a server that
    # sends a few bytes every few seconds would otherwise hold a call forever.
    deadline = None if timeout is None else time.monotonic() + timeout
    read = getattr(stream, "read1", None) or stream.read
    chunks: list[bytes] = []
    size = 0
    while size <= limit:
        if deadline is not None and time.monotonic() > deadline:
            raise UpstreamError(f"upstream response body did not arrive within {timeout:g}s")
        chunk = read(min(65536, limit + 1 - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    data = b"".join(chunks)
    missing = getattr(stream, "length", None)
    if size <= limit and missing:
        # http.client does not report a body that ends early in partial reads.
        raise http.client.IncompleteRead(data, missing)
    if len(data) > limit:
        data, truncated = data[:limit], True
    else:
        truncated = False
    headers = getattr(stream, "headers", None)
    encoding = ""
    if headers is not None:
        encoding = str(headers.get("Content-Encoding") or "").strip().lower()
    if encoding in ("", "identity") or not data:
        return data, truncated
    return _decode_content_encoding(data, truncated, encoding, limit)


def _decode_content_encoding(data: bytes, truncated: bool, encoding: str, limit: int) -> tuple[bytes, bool]:
    """Undo gzip/deflate even when not asked for (some servers always
    compress). The decoded size is held to the same limit, so a small
    compressed body cannot expand without bound."""
    if encoding in ("gzip", "x-gzip"):
        decoders = [zlib.decompressobj(16 + zlib.MAX_WBITS)]
    elif encoding == "deflate":
        # "deflate" is zlib-wrapped by the standard, raw deflate in practice too.
        decoders = [zlib.decompressobj(), zlib.decompressobj(-zlib.MAX_WBITS)]
    else:
        raise UpstreamError(
            f"upstream response uses Content-Encoding {encoding!r}, which mcpforge cannot decode"
        )
    last_error = None
    for decoder in decoders:
        try:
            out = decoder.decompress(data, limit + 1)
        except zlib.error as exc:
            last_error = exc
            continue
        if len(out) > limit or decoder.unconsumed_tail:
            return out[:limit], True
        return out, truncated
    raise UpstreamError(f"upstream sent a corrupt {encoding} response body: {last_error}")


def _is_text_content_type(base: str, raw: bytes) -> bool:
    if base.startswith("text/"):
        return True
    if base in (
        "application/json",
        "application/xml",
        "application/javascript",
        "application/x-javascript",
        "application/x-www-form-urlencoded",
        "application/yaml",
        "application/x-yaml",
        "application/graphql",
        "application/x-ndjson",
    ) or base.endswith(("+json", "+xml", "+yaml", "+text")):
        return True
    if base in ("", "application/octet-stream"):
        return b"\x00" not in raw[:512]
    return False


def _decode_text(raw: bytes, content_type: str) -> str:
    match = CHARSET_RE.search(content_type or "")
    charset = match.group(1).strip() if match else "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _build_response(
    status: int,
    reason: str,
    header_message,
    raw: bytes,
    truncated: bool,
    url: str,
) -> UpstreamResponse:
    headers = {str(key): str(value) for key, value in header_message.items()}
    content_type = ""
    for key, value in headers.items():
        if key.lower() == "content-type":
            content_type = value
            break
    base = content_type.split(";", 1)[0].strip().lower()
    is_text = _is_text_content_type(base, raw)
    text = _decode_text(raw, content_type) if is_text else ""
    is_json = False
    json_value: Any = None
    json_error: str | None = None
    if raw and not truncated:
        stripped = raw.lstrip()
        should_try = base in ("application/json", "text/json") or base.endswith("+json")
        if not should_try and is_text and stripped[:1] in (b"{", b"["):
            should_try = True
        if should_try:
            try:
                json_value = json.loads(text)
                is_json = True
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                if base in ("application/json", "text/json") or base.endswith("+json"):
                    json_error = f"upstream returned invalid JSON: {exc}"
    return UpstreamResponse(
        status=status,
        reason=reason or "",
        headers=headers,
        body=raw,
        text=text,
        content_type=content_type,
        is_json=is_json,
        json_value=json_value,
        json_error=json_error,
        truncated=truncated,
        is_text=is_text,
        url=url,
    )


def _is_transient(reason) -> bool:
    if isinstance(reason, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
                           http.client.RemoteDisconnected, http.client.IncompleteRead,
                           ssl.SSLEOFError)):
        return True
    return isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN


def _redact(message: str, options: CallerOptions) -> str:
    if options.auth is not None and options.auth.value:
        message = message.replace(options.auth.value, "***")
    message = re.sub(r"https?://[^\s'\"]+", "<url>", message)
    return message


def _origin(url: str) -> tuple[str, str, int | None]:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    port = parsed.port or (443 if scheme == "https" else 80 if scheme == "http" else None)
    return (scheme, (parsed.hostname or "").lower(), port)


def _sanitize_redirect_location(location: str) -> str:
    if any(ch in location for ch in ("\r", "\n", "\x00")):
        raise UpstreamError("upstream redirect Location header is invalid")
    return location


class TransientUpstreamError(UpstreamError):
    """A dropped connection or a temporary DNS failure: worth one retry for a
    request that is safe to repeat."""


RETRY_METHODS = ("GET", "HEAD", "OPTIONS")


def execute_tool(
    binding: ToolBinding,
    arguments: dict,
    options: CallerOptions,
    auth_allowed: bool = True,
) -> UpstreamResponse:
    try:
        return _execute_once(binding, arguments, options, auth_allowed)
    except TransientUpstreamError:
        if binding.method.upper() not in RETRY_METHODS:
            raise
    time.sleep(0.5)
    return _execute_once(binding, arguments, options, auth_allowed)


def _execute_once(
    binding: ToolBinding,
    arguments: dict,
    options: CallerOptions,
    auth_allowed: bool,
) -> UpstreamResponse:
    url = build_request_url(binding, arguments, options, auth_allowed)
    validate_upstream_url(url, options)
    body, body_content_type = _encode_body(binding, arguments)
    headers = _build_headers(binding, arguments, options, auth_allowed, body_content_type)
    method = binding.method.upper()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    )
    redirects = 0
    while True:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with opener.open(request, timeout=options.timeout) as response:
                raw, truncated = _read_limited(response, options.max_response_bytes, options.timeout)
                return _build_response(
                    response.status,
                    str(getattr(response, "reason", "") or ""),
                    response.headers,
                    raw,
                    truncated,
                    url,
                )
        except urllib.error.HTTPError as exc:
            status = exc.code
            location = exc.headers.get("Location") if exc.headers else None
            if status in REDIRECT_STATUSES:
                if not options.allow_redirects:
                    try:
                        exc.close()
                    except Exception:
                        pass
                    raise UpstreamError(
                        f"upstream returned HTTP {status} redirect, but redirects are disabled "
                        "(pass --allow-redirects to follow validated redirects)"
                    ) from None
                if not location:
                    try:
                        exc.close()
                    except Exception:
                        pass
                    raise UpstreamError(f"upstream returned HTTP {status} without a Location header") from None
                if redirects >= options.max_redirects:
                    try:
                        exc.close()
                    except Exception:
                        pass
                    raise UpstreamError(
                        f"upstream exceeded the maximum of {options.max_redirects} redirects"
                    ) from None
                next_url = urllib.parse.urljoin(url, _sanitize_redirect_location(location))
                validate_upstream_url(next_url, options)
                cross_origin = _origin(next_url) != _origin(url)
                if cross_origin:
                    for name in list(headers):
                        if name.lower() in ("authorization", "proxy-authorization", "cookie"):
                            del headers[name]
                if status == 303 or (status in (301, 302) and method not in ("GET", "HEAD")):
                    method = "GET"
                    body = None
                    for name in list(headers):
                        if name.lower() in ("content-type", "content-length", "transfer-encoding"):
                            del headers[name]
                try:
                    exc.close()
                except Exception:
                    pass
                url = next_url
                redirects += 1
                continue
            try:
                raw, truncated = _read_limited(exc, options.max_response_bytes, options.timeout)
            except Exception:
                raw, truncated = b"", False
            header_message = exc.headers
            reason = str(getattr(exc, "reason", "") or getattr(exc, "msg", "") or "")
            try:
                exc.close()
            except Exception:
                pass
            return _build_response(status, reason, header_message, raw, truncated, url)
        except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower():
                raise UpstreamError(
                    f"upstream request timed out after {options.timeout:g}s"
                ) from None
            error_class = TransientUpstreamError if _is_transient(reason) else UpstreamError
            raise error_class(
                f"upstream request failed: {_redact(str(reason), options)}"
            ) from None
        except ssl.SSLError as exc:
            error_class = TransientUpstreamError if _is_transient(exc) else UpstreamError
            raise error_class(
                f"upstream TLS handshake failed: {_redact(str(exc), options)}"
            ) from None
        except (http.client.HTTPException, OSError, ValueError) as exc:
            error_class = TransientUpstreamError if _is_transient(exc) else UpstreamError
            raise error_class(
                f"upstream request failed: {_redact(str(exc), options)}"
            ) from None
