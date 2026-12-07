"""Security primitives for Phase 2 Live CCTV Monitoring:
- Authenticated symmetric encryption (Fernet AES-128-CBC + HMAC-SHA256) for RTSP URLs and credentials at rest.
- Strict RTSP/RTSPS URL validation with SSRF protection, blocking loopback, cloud metadata, link-local,
  multicast, unspecified, and unapproved private network addresses.
- Safe non-sensitive stream hints so raw RTSP URLs, internal IPs, usernames, and passwords are NEVER sent to browsers.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import socket
from urllib.parse import quote, urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings

_BLOCKED_METADATA_HOSTS = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "instance-data",
    "169.254.169.254",
    "fd00:ec2::254",
}

_ALLOWED_CCTV_SCHEMES = {"rtsp", "rtsps"}


def _derive_fernet_key(settings: Settings) -> bytes:
    """Derives a 32-byte URL-safe base64 Fernet key from dedicated CCTV key or fallback secret."""
    raw_key = (settings.cctv_credentials_encryption_key or "").strip()
    if raw_key:
        # Allow operators to supply either a native 44-char Fernet key or any high-entropy passphrase (>=16 chars)
        try:
            decoded = base64.urlsafe_b64decode(raw_key.encode("utf-8"))
            if len(decoded) == 32:
                return raw_key.encode("utf-8")
        except Exception:
            pass
        digest = hashlib.sha256(f"wicps-cctv-key-v1:{raw_key}".encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest)

    fallback_secret = (settings.auth_jwt_secret or "").strip()
    if not fallback_secret:
        raise RuntimeError(
            "CCTV credential encryption requires CCTV_CREDENTIALS_ENCRYPTION_KEY or AUTH_JWT_SECRET."
        )
    digest = hashlib.sha256(f"wicps-cctv-derived-v1:{fallback_secret}".encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_cctv_secret(plaintext: str, settings: Settings) -> str:
    """Encrypts a CCTV RTSP URL or credential string for storage at rest."""
    cleaned = plaintext.strip()
    if not cleaned:
        return ""
    fernet = Fernet(_derive_fernet_key(settings))
    return fernet.encrypt(cleaned.encode("utf-8")).decode("ascii")


def decrypt_cctv_secret(ciphertext: str | None, settings: Settings) -> str | None:
    """Decrypts an encrypted CCTV RTSP URL or credential string server-side only."""
    if not ciphertext:
        return None
    fernet = Fernet(_derive_fernet_key(settings))
    try:
        return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError(
            "Unable to decrypt stored CCTV camera credentials (verify CCTV_CREDENTIALS_ENCRYPTION_KEY)."
        ) from exc


def _parse_allowed_networks(
    allowed_cidrs: list[str] | None,
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in allowed_cidrs or []:
        text = raw.strip()
        if not text:
            continue
        try:
            networks.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            continue
    return networks


def _is_always_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """IP ranges that are NEVER permitted as CCTV targets even when private camera VLANs are allowlisted."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_always_blocked_ip(ip_obj.ipv4_mapped)
    return bool(
        ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or ip_obj.is_reserved
    )


def _is_ip_permitted(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    allowed_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_ip_permitted(ip_obj.ipv4_mapped, allowed_networks)
    if _is_always_blocked_ip(ip_obj):
        return False
    if ip_obj.is_global and not ip_obj.is_private:
        return True
    # Private camera LAN/VPN IPs are permitted ONLY when explicitly inside CCTV_ALLOWED_CIDRS
    for net in allowed_networks:
        if ip_obj.version == net.version and ip_obj in net:
            return True
    return False


def validate_cctv_rtsp_url(
    rtsp_url: str,
    *,
    allowed_hosts: set[str] | None = None,
    allowed_cidrs: list[str] | None = None,
    resolve_dns: bool = True,
) -> tuple[str, str, str | None, str | None]:
    """Validates a CCTV RTSP/RTSPS URL against SSRF and camera-network policy.

    Returns `(normalized_url_without_creds, protocol, embedded_username, embedded_password)`.
    Credentials embedded in the URL are stripped out so they can be encrypted separately.
    """
    cleaned = (rtsp_url or "").strip()
    if not cleaned:
        raise ValueError("RTSP stream URL is required.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", " ")):
        raise ValueError("RTSP stream URL contains invalid whitespace or control characters.")

    parsed = urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_CCTV_SCHEMES or not parsed.hostname:
        raise ValueError("Invalid CCTV stream URL. Only rtsp:// and rtsps:// URLs with a valid host are allowed.")

    port = parsed.port or (322 if scheme == "rtsps" else 554)
    if not (1 <= port <= 65535):
        raise ValueError("Invalid RTSP port number (must be 1..65535).")

    hostname = parsed.hostname.strip().lower().rstrip(".")
    if (
        hostname in _BLOCKED_METADATA_HOSTS
        or hostname.endswith(".internal")
        or hostname.endswith(".local")
    ):
        raise ValueError(
            f"Camera host '{hostname}' is blocked for security (loopback, link-local, and metadata hosts are never allowed)."
        )

    allowlist_hosts = {h.strip().lower().rstrip(".") for h in (allowed_hosts or set()) if h.strip()}
    allowed_networks = _parse_allowed_networks(allowed_cidrs)

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_always_blocked_ip(ip_literal):
            raise ValueError(
                f"Camera IP '{ip_literal}' is blocked for security (loopback/link-local/metadata/multicast disallowed)."
            )
        if hostname not in allowlist_hosts and not _is_ip_permitted(ip_literal, allowed_networks):
            raise ValueError(
                f"Camera IP '{ip_literal}' is not in an authorized camera network. "
                "Add its subnet to CCTV_ALLOWED_CIDRS or hostname to CCTV_ALLOWED_HOSTS."
            )
    else:
        if hostname not in allowlist_hosts and resolve_dns:
            try:
                addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
            except OSError as exc:
                raise ValueError(f"Unable to resolve camera hostname '{hostname}': {exc}") from exc
            resolved_any = False
            for info in addr_infos:
                raw_ip = str(info[4][0]).split("%", 1)[0]
                try:
                    ip_obj = ipaddress.ip_address(raw_ip)
                except ValueError:
                    continue
                resolved_any = True
                if not _is_ip_permitted(ip_obj, allowed_networks):
                    raise ValueError(
                        f"Camera host '{hostname}' resolves to unauthorized IP '{ip_obj}'."
                    )
            if not resolved_any:
                raise ValueError(f"Camera hostname '{hostname}' did not resolve to any valid IP address.")

    # Strip embedded credentials from the normalized URL so credentials are stored separately
    host_display = f"[{hostname}]" if ":" in hostname else hostname
    netloc_clean = f"{host_display}:{port}" if parsed.port else host_display
    normalized_url = urlunsplit((scheme, netloc_clean, parsed.path or "", parsed.query or "", ""))

    return (normalized_url, scheme, parsed.username, parsed.password)


def build_safe_stream_hint(normalized_url: str, protocol: str = "rtsp") -> str:
    """Produces a browser-safe stream indicator that hides raw IP/host, username, password, and query tokens."""
    parsed = urlsplit(normalized_url)
    scheme = (parsed.scheme or protocol or "rtsp").lower()
    port = parsed.port or (322 if scheme == "rtsps" else 554)
    path_segments = [seg for seg in (parsed.path or "").split("/") if seg]
    suffix = f"/{path_segments[-1][:24]}" if path_segments else "/stream"
    return f"{scheme}://[protected-camera]:{port}{suffix}"


def assemble_authenticated_rtsp_url(
    normalized_url: str,
    username: str | None = None,
    password: str | None = None,
) -> str:
    """Assembles the full authenticated RTSP URL strictly in memory inside backend workers (never logged or returned)."""
    if not username and not password:
        return normalized_url
    parsed = urlsplit(normalized_url)
    user_enc = quote(username or "", safe="")
    pass_enc = quote(password or "", safe="")
    auth_prefix = f"{user_enc}:{pass_enc}@" if password is not None else f"{user_enc}@"
    return urlunsplit((parsed.scheme, f"{auth_prefix}{parsed.netloc}", parsed.path, parsed.query, ""))
