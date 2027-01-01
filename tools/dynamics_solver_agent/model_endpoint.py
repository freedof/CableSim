"""HTTPS transport for endpoints chosen by signed-in users."""
import http.client
import ipaddress
import re
import socket


def _public(ip):
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return _public(ip.ipv4_mapped)
        if ip.sixtofour or ip.teredo or ip.is_site_local:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local)


def valid_host(host):
    if not host or "%" in host or len(host) > 253:
        return False
    try:
        return _public(ipaddress.ip_address(host))
    except ValueError:
        return ("." in host and not host.endswith((".localhost", ".local", ".internal"))
                and not host.rsplit(".", 1)[-1].isdigit()
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                        for part in host.split(".")))


def _connect(address, timeout, source_address=None):
    # Validate the whole DNS answer, then connect to the same numeric address.
    records = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    if not records or any(not _public(ipaddress.ip_address(sa[0])) for *_, sa in records):
        raise OSError("Invalid model destination")
    for family, kind, proto, _, sockaddr in records:
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            sock.close()
            last = exc
    raise last


def connection(endpoint, timeout):
    if endpoint.scheme != "https" or not valid_host(endpoint.hostname):
        raise OSError("Invalid model endpoint")
    # Keep HTTPSConnection's TLS hostname and certificate verification intact.
    conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=timeout)
    conn._create_connection = _connect
    return conn
