"""Bounded reachability checks for public publication URLs; no browser or ambient auth."""
from __future__ import annotations

import ipaddress
import queue
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

_REDIRECT = frozenset({301, 302, 303, 307, 308})
_DNS_SLOTS = threading.BoundedSemaphore(4)
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_URL = re.compile(r"[\x00-\x20\x7f-\x9f\\]")
_MAIN_V6 = ipaddress.ip_network("2000::/3")
_EXCLUDED = tuple(ipaddress.ip_network(s) for s in (
    "192.0.0.0/24", "192.88.99.0/24", "2001::/23", "2002::/16",
    "3fff::/20",
))
_MAX_HEADERS = 16 * 1024
_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_ACTION_PATH = re.compile(
    r"(?:^|[^a-z0-9])(?:unsubscribe|opt[-_]?out|one[-_]?click|magic[-_]?link|"
    r"reset|recover|activate|verify|verification|confirm|redeem|invite|accept|decline|delete|"
    r"token|oauth[0-9]*|sso|logout|log[-_]?in|sign[-_]?in|sign[-_]?out|"
    r"password(?:[-_]?(?:reset|recovery|change))?|signed[-_]?url|callback)(?:[^a-z0-9]|$)", re.I,
)
_OPAQUE_PART = re.compile(r"[A-Za-z0-9_=-]{24,}")
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}


class PolicyBlocked(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    url: str
    scheme: str
    hostname: str
    authority: str
    port: int
    path_query: str


def _public_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError as exc:
        raise PolicyBlocked("address_not_public") from exc
    if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback
            or ip.is_link_local or ip.is_unspecified or ip.is_private
            or (ip.version == 6 and (ip.scope_id is not None or ip not in _MAIN_V6))
            or any(ip.version == net.version and ip in net for net in _EXCLUDED)):
        raise PolicyBlocked("address_not_public")
    return ip


def target(value: str) -> Target:
    if not isinstance(value, str) or not value or len(value) > 2048 or _BAD_URL.search(value):
        raise PolicyBlocked("invalid_url")
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise PolicyBlocked("invalid_url") from exc
    if "[" in parsed.netloc and not re.fullmatch(r"\[[^]]+\](?::[0-9]+)?", parsed.netloc):
        raise PolicyBlocked("invalid_host")
    if parsed.scheme.lower() not in {"http", "https"} or not hostname or "@" in parsed.netloc or "%" in parsed.netloc:
        raise PolicyBlocked("invalid_url")
    scheme = parsed.scheme.lower()
    allowed_port = 443 if scheme == "https" else 80
    if port is not None and port != allowed_port:
        raise PolicyBlocked("nonstandard_port")
    raw_host = hostname.removesuffix(".")
    try:
        ip = ipaddress.ip_address(raw_host)
    except ValueError:
        ip = None
    if ip is not None:
        _public_ip(str(ip))
        hostname = str(ip)
        authority = f"[{hostname}]" if ip.version == 6 else hostname
    else:
        if "[" in parsed.netloc or "]" in parsed.netloc or ":" in raw_host:
            raise PolicyBlocked("invalid_host")
        try:
            hostname = raw_host.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise PolicyBlocked("invalid_host") from exc
        labels = hostname.split(".")
        if (len(hostname) > 253 or len(labels) < 2 or any(not _DNS_LABEL.fullmatch(label) for label in labels)
                or labels[-1].isdigit() or labels[-1].startswith("0x")
                or labels[-1] in {"local", "localhost", "internal", "home", "lan", "onion", "alt", "arpa"}):
            raise PolicyBlocked("invalid_host")
        authority = hostname
    path_in = parsed.path or "/"
    if _BAD_ESCAPE.search(path_in):
        raise PolicyBlocked("invalid_url")
    # Query strings may carry one-use actions or signed credentials. Never
    # probe a different URL by stripping its query. The only public query
    # currently supported is a typed video ID on canonical HTTPS YouTube.
    query = parsed.query
    if query and not (scheme == "https" and hostname in _YOUTUBE_HOSTS and path_in == "/watch"
                      and re.fullmatch(r"v=[A-Za-z0-9_-]{11}", query)):
        raise PolicyBlocked("query_requires_manual_review")
    safe_path = path_in
    for _ in range(3):
        try:
            decoded = unquote(safe_path, errors="strict")
        except UnicodeDecodeError as exc:
            raise PolicyBlocked("invalid_url") from exc
        if decoded == safe_path:
            break
        safe_path = decoded
    if ("%" in safe_path or _BAD_URL.search(safe_path.replace(" ", ""))
            or _ACTION_PATH.search(safe_path)
            or any(_OPAQUE_PART.fullmatch(part) and any(c.isdigit() for c in part)
                   for part in safe_path.split("/"))):
        raise PolicyBlocked("sensitive_or_action_path")
    path = quote(path_in, safe="/:@!$&'()*+,;=-._~%")
    return Target(urlunsplit((scheme, authority, path, query, "")), scheme, hostname, authority,
                  allowed_port, path + ("?" + query if query else ""))


def _remaining(deadline: float) -> float:
    remain = deadline - time.monotonic()
    if remain <= 0:
        raise TimeoutError
    return remain


def _addresses(dest: Target, deadline: float) -> tuple[tuple, ...]:
    try:
        ip = ipaddress.ip_address(dest.hostname)
    except ValueError:
        ip = None
    if ip is not None:
        family = socket.AF_INET if ip.version == 4 else socket.AF_INET6
        address = (str(ip), dest.port) if ip.version == 4 else (str(ip), dest.port, 0, 0)
        return ((family, address),)

    # Synchronous OS DNS has no per-call time limit. Don't wait past our deadline;
    # at most four abandoned resolver calls can exist, even across requests.
    if not _DNS_SLOTS.acquire(timeout=_remaining(deadline)):
        raise TimeoutError
    result: queue.Queue = queue.Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(dest.hostname + ".", dest.port, socket.AF_UNSPEC,
                                          socket.SOCK_STREAM, socket.IPPROTO_TCP))
        except Exception as exc:
            result.put(exc)
        finally:
            _DNS_SLOTS.release()

    try:
        threading.Thread(target=resolve, daemon=True, name="publication-dns").start()
    except Exception:
        _DNS_SLOTS.release()
        raise
    try:
        answers = result.get(timeout=_remaining(deadline))
    except queue.Empty as exc:
        raise TimeoutError from exc
    if isinstance(answers, Exception):
        raise answers
    if not answers:
        raise socket.gaierror
    if len(answers) > 32:
        raise PolicyBlocked("too_many_addresses")
    addresses = []
    for family, _kind, _proto, _canon, addr in answers:
        ip = _public_ip(addr[0])
        if family == socket.AF_INET and ip.version == 4:
            addresses.append((family, (str(ip), dest.port)))
        elif family == socket.AF_INET6 and ip.version == 6 and not addr[3]:
            addresses.append((family, (str(ip), dest.port, 0, 0)))
        else:
            raise PolicyBlocked("address_not_public")
    return tuple(dict.fromkeys(addresses))


def _read_status(conn, deadline: float) -> tuple[int, str | None]:
    data = bytearray()
    while b"\r\n\r\n" not in data:
        cap = _MAX_HEADERS - len(data)
        if cap <= 0:
            raise ValueError("invalid_response")
        conn.settimeout(_remaining(deadline))
        chunk = conn.recv(min(2048, cap))
        if not chunk:
            raise ValueError("invalid_response")
        data.extend(chunk)
    headers = bytes(data).split(b"\r\n\r\n", 1)[0].split(b"\r\n")
    match = re.fullmatch(rb"HTTP/1\.[01] ([1-5][0-9]{2})(?: [^\r\n]*)?", headers[0])
    if not match:
        raise ValueError("invalid_response")
    locations = [l.partition(b":")[2].strip() for l in headers[1:]
                 if l.partition(b":")[0].lower() == b"location"]
    if len(locations) > 1:
        raise ValueError("invalid_response")
    return int(match[1]), locations[0].decode("ascii") if locations else None


def _head(dest: Target, addresses: tuple[tuple, ...], deadline: float) -> tuple[int, str | None]:
    # Connect directly to a vetted numeric sockaddr. Never re-resolve the name, use
    # an environment proxy, load cookies, authenticate, or consume a response body.
    for family, addr in addresses[:4]:
        conn = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        secured = None
        try:
            conn.settimeout(min(2.0, _remaining(deadline)))
            conn.connect(addr)
            _public_ip(conn.getpeername()[0])
            if ipaddress.ip_address(conn.getpeername()[0]) != ipaddress.ip_address(addr[0]):
                raise PolicyBlocked("unexpected_peer")
            if dest.scheme == "https":
                conn.settimeout(_remaining(deadline))
                secured = ssl.create_default_context().wrap_socket(conn, server_hostname=dest.hostname)
            stream = secured or conn
            stream.settimeout(_remaining(deadline))
            stream.sendall((f"HEAD {dest.path_query} HTTP/1.1\r\nHost: {dest.authority}\r\n"
                            "User-Agent: Church-Copy-Review/1\r\nConnection: close\r\n\r\n").encode("ascii"))
            return _read_status(stream, deadline)
        except ssl.SSLError:
            raise
        except OSError:
            # Try another vetted address only while the shared deadline allows.
            if time.monotonic() >= deadline:
                raise
        finally:
            if secured is not None:
                secured.close()
            conn.close()
    raise OSError("connection_unavailable")


def probe(url: str, deadline: float) -> dict:
    """Report HTTP reachability only, not content safety or editorial approval."""
    deadline = min(deadline, time.monotonic() + 5.0)
    visited = set()
    try:
        for _ in range(4):
            dest = target(url)
            if dest.url in visited:
                return {"status": "inconclusive", "reason": "redirect_loop"}
            visited.add(dest.url)
            _remaining(deadline)
            code, location = _head(dest, _addresses(dest, deadline), deadline)
            if code in _REDIRECT:
                if not location or _BAD_URL.search(location) or len(location) > 2048:
                    return {"status": "inconclusive", "reason": "invalid_redirect"}
                next_url = target(urljoin(dest.url, location))
                if dest.scheme == "https" and next_url.scheme != "https":
                    raise PolicyBlocked("insecure_redirect")
                url = next_url.url
                continue
            if 200 <= code < 300:
                return {"status": "reachable", "http_status": code, "final_url": dest.url}
            if code in {404, 410}:
                return {"status": "broken", "http_status": code, "reason": "not_found"}
            return {"status": "inconclusive", "http_status": code, "reason": "head_not_confirmed"}
        return {"status": "inconclusive", "reason": "redirect_limit"}
    except PolicyBlocked as exc:
        return {"status": "blocked", "reason": str(exc)}
    except socket.gaierror as exc:
        # NXDOMAIN and transient or local resolver failures are not proof of a typo.
        return {"status": "inconclusive", "reason": "name_unresolved" if exc.errno == socket.EAI_NONAME else "dns_unavailable"}
    except TimeoutError:
        return {"status": "inconclusive", "reason": "deadline"}
    except (OSError, ValueError):
        return {"status": "inconclusive", "reason": "connection_or_response_unavailable"}


# ---------------------------------------------------------------- the church's own pages (website check)

_MAX_PAGE_BYTES = 2_000_000


def _read_body(stream, data: bytearray, deadline: float, limit: int) -> tuple[bytes, bool]:
    while len(data) <= limit:
        stream.settimeout(_remaining(deadline))
        chunk = stream.recv(65536)
        if not chunk:
            return bytes(data), False
        data.extend(chunk)
    return bytes(data[:limit]), True


def _dechunk(body: bytes) -> bytes:
    out, i = bytearray(), 0
    while i < len(body):
        end = body.find(b"\r\n", i)
        if end < 0:
            break
        try:
            size = int(body[i:end].split(b";")[0].strip() or b"0", 16)
        except ValueError:
            raise ValueError("invalid_response") from None
        if size == 0:
            break
        out += body[end + 2:end + 2 + size]
        i = end + 2 + size + 2
    return bytes(out)


def _get(dest: Target, addresses: tuple[tuple, ...], deadline: float, limit: int) -> tuple[int, dict, bytes, bool]:
    """GET one page from a vetted numeric address, the same way _head connects: no proxy, cookies or auth."""
    for family, addr in addresses[:4]:
        conn = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
        secured = None
        try:
            conn.settimeout(min(2.0, _remaining(deadline)))
            conn.connect(addr)
            _public_ip(conn.getpeername()[0])
            if ipaddress.ip_address(conn.getpeername()[0]) != ipaddress.ip_address(addr[0]):
                raise PolicyBlocked("unexpected_peer")
            if dest.scheme == "https":
                conn.settimeout(_remaining(deadline))
                secured = ssl.create_default_context().wrap_socket(conn, server_hostname=dest.hostname)
            stream = secured or conn
            stream.settimeout(_remaining(deadline))
            stream.sendall((f"GET {dest.path_query} HTTP/1.1\r\nHost: {dest.authority}\r\n"
                            "User-Agent: Church-Copy-Review/1\r\nAccept: text/html, application/pdf;q=0.9, */*;q=0.1\r\n"
                            "Accept-Encoding: identity\r\nConnection: close\r\n\r\n").encode("ascii"))
            data = bytearray()
            while b"\r\n\r\n" not in data:
                if len(data) > _MAX_HEADERS:
                    raise ValueError("invalid_response")
                stream.settimeout(_remaining(deadline))
                chunk = stream.recv(4096)
                if not chunk:
                    raise ValueError("invalid_response")
                data.extend(chunk)
            head, _, rest = bytes(data).partition(b"\r\n\r\n")
            lines = head.split(b"\r\n")
            match = re.fullmatch(rb"HTTP/1\.[01] ([1-5][0-9]{2})(?: [^\r\n]*)?", lines[0])
            if not match:
                raise ValueError("invalid_response")
            headers: dict[str, str] = {}
            for line in lines[1:]:
                name, _, value = line.partition(b":")
                key = name.strip().lower().decode("latin-1")
                if key == "location" and key in headers:
                    raise ValueError("invalid_response")
                headers[key] = value.strip().decode("latin-1")
            code = int(match[1])
            if code in _REDIRECT or not 200 <= code < 300:
                return code, headers, b"", False
            chunked = "chunked" in headers.get("transfer-encoding", "").lower()
            body, truncated = _read_body(stream, bytearray(rest), deadline, limit + (64 * 1024 if chunked else 0))
            return code, headers, body, truncated
        except ssl.SSLError:
            raise
        except OSError:
            if time.monotonic() >= deadline:
                raise
        finally:
            if secured is not None:
                secured.close()
            conn.close()
    raise OSError("connection_unavailable")


def _decode_transfer(headers: dict, body: bytes, limit: int) -> bytes:
    if "chunked" in headers.get("transfer-encoding", "").lower():
        body = _dechunk(body)
    if headers.get("content-encoding", "identity").lower() in ("gzip", "x-gzip"):
        import gzip
        import zlib

        try:
            body = gzip.decompress(body)
        except (OSError, EOFError, zlib.error):
            raise ValueError("invalid_response") from None
    elif headers.get("content-encoding", "identity").lower() not in ("", "identity"):
        raise ValueError("unsupported_encoding")
    return body[:limit]


def fetch(url: str, deadline: float, limit: int = _MAX_PAGE_BYTES) -> dict:
    """Read one of the church's own web pages for the website check, under the same address policy as probe
    (public addresses only, no query strings, redirects re-checked). Returns the body; never sends cookies."""
    deadline = min(deadline, time.monotonic() + 10.0)
    visited = set()
    try:
        for _ in range(4):
            dest = target(url)
            if dest.url in visited:
                return {"status": "inconclusive", "reason": "redirect_loop"}
            visited.add(dest.url)
            _remaining(deadline)
            code, headers, body, truncated = _get(dest, _addresses(dest, deadline), deadline, limit)
            if code in _REDIRECT:
                location = headers.get("location")
                if not location or _BAD_URL.search(location) or len(location) > 2048:
                    return {"status": "inconclusive", "reason": "invalid_redirect"}
                next_url = target(urljoin(dest.url, location))
                if dest.scheme == "https" and next_url.scheme != "https":
                    raise PolicyBlocked("insecure_redirect")
                url = next_url.url
                continue
            if 200 <= code < 300:
                body = _decode_transfer(headers, body, limit)
                return {"status": "ok", "http_status": code, "final_url": dest.url, "body": body,
                        "content_type": headers.get("content-type", "").split(";")[0].strip().lower(),
                        "charset": (re.search(r"charset=([\w-]+)", headers.get("content-type", ""), re.I) or
                                    [None, "utf-8"])[1], "truncated": truncated}
            if code in {404, 410}:
                return {"status": "broken", "http_status": code, "reason": "not_found"}
            return {"status": "inconclusive", "http_status": code, "reason": "not_readable"}
        return {"status": "inconclusive", "reason": "redirect_limit"}
    except PolicyBlocked as exc:
        return {"status": "blocked", "reason": str(exc)}
    except socket.gaierror as exc:
        return {"status": "inconclusive", "reason": "name_unresolved" if exc.errno == socket.EAI_NONAME else "dns_unavailable"}
    except TimeoutError:
        return {"status": "inconclusive", "reason": "deadline"}
    except (OSError, ValueError, EOFError):
        return {"status": "inconclusive", "reason": "connection_or_response_unavailable"}
