import ipaddress
from urllib.parse import urlsplit


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _host_is_local(value: str) -> bool:
    try:
        parsed = urlsplit(f"//{value}")
        return not parsed.username and not parsed.password and _is_loopback(parsed.hostname)
    except ValueError:
        return False


def _origin_is_local(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme in ("http", "https")
            and _is_loopback(parsed.hostname)
            and not parsed.username and not parsed.password
            and parsed.path in ("", "/") and not parsed.query and not parsed.fragment
        )
    except ValueError:
        return False


class LocalOnlyMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        host = headers.get(b"host", b"").decode("latin-1")
        client = scope.get("client")
        origin = headers.get(b"origin")
        method = scope.get("method", "GET").upper()
        fetch_site = headers.get(b"sec-fetch-site", b"").decode("latin-1").lower()
        denied = (
            not client or not _is_loopback(client[0])
            or not _host_is_local(host)
            or (origin is not None and not _origin_is_local(origin.decode("latin-1")))
            or (method in {"POST", "PUT", "PATCH", "DELETE"} and fetch_site == "cross-site")
        )
        if denied:
            body = b'{"code":"local_only","message":"Only loopback requests are accepted.","details":[]}'
            await send({
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return

        async def security_headers(message):
            if message["type"] == "http.response.start":
                message["headers"].extend([
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                ])
            await send(message)

        await self.app(scope, receive, security_headers)
