"""Passive desktop hints for common development servers on this computer."""

import os
import re

from services import psutil

# An allowlist avoids offering a general-purpose inventory of local listeners.
# Nonstandard HTTP ports can always be entered explicitly. Do not guess based on
# port number alone, open a socket, read command lines or inspect project paths.
_WEB_PORTS = frozenset({
    4000, 4100, 4200, 4321, 5000, 5001, 5500, 7000, 7001, 7070, 7071, 8100, 8188,
    *range(3000, 3011), *range(4173, 4181), *range(5173, 5184), *range(7860, 7870),
    *range(8000, 8011), *range(8080, 8086), *range(8501, 8506),
})
_RUNTIMES = {
    "node": "Node.js", "nodejs": "Node.js", "bun": "Bun", "deno": "Deno",
    "java": "Java", "javaw": "Java", "dotnet": ".NET", "php": "PHP", "ruby": "Ruby",
    "streamlit": "Streamlit", "uvicorn": "Uvicorn", "flask": "Flask",
    "com.docker.backend": "Docker Desktop",
}
_HOSTS = {"127.0.0.1": "127.0.0.1", "0.0.0.0": "127.0.0.1",
          "::1": "[::1]", "::": "[::1]"}


def _runtime(name):
    name = name.casefold().removesuffix(".exe")
    if re.fullmatch(r"pythonw?(?:3(?:\.\d{1,2})?)?", name):
        return "Python"
    return _RUNTIMES.get(name)


def development_ports():
    """Return sanitized suggestions, or None when local enumeration is unavailable.

    A LISTEN socket is not proof of HTTP, safety, or identity. The UI asks the
    owner to verify the service and treats it as an unshared, unmanaged URL.
    """
    if psutil is None:
        return None
    errors = (psutil.Error, OSError, RuntimeError, ValueError, NotImplementedError)
    try:
        user = psutil.Process().username()
        if not user:
            return None
        sockets = psutil.net_connections(kind="tcp")
    except errors:
        return None
    bindings = {}
    for sock in sockets:
        if sock.status != psutil.CONN_LISTEN or not sock.laddr:
            continue
        port = sock.laddr.port
        host = _HOSTS.get(sock.laddr.ip)
        if host and port in _WEB_PORTS:
            bindings.setdefault(port, {}).setdefault(sock.pid, set()).add(host)
    rows = []
    runtimes = {}
    for port, owners in sorted(bindings.items()):
        if len(owners) != 1:
            continue  # Multiple processes may answer at different loopback addresses.
        pid, hosts = next(iter(owners.items()))
        if not pid or pid == os.getpid():
            continue
        if pid not in runtimes:
            try:
                proc = psutil.Process(pid)
                runtimes[pid] = _runtime(proc.name()) if proc.username() == user else None
            except errors:
                runtimes[pid] = None  # Process exited, or belongs to another account.
        if not runtimes[pid]:
            continue
        host = "127.0.0.1" if "127.0.0.1" in hosts else "[::1]"
        rows.append(dict(port=port, url=f"http://{host}:{port}", label=runtimes[pid]))
    return rows
