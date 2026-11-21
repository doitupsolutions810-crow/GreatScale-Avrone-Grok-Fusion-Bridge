"""Bind a loopback port the way both stand-in servers do at startup.

``bridge/avrone_shim.py`` and ``bridge/cognitive_bridge_standalone.py`` each
bind one port when their ``__main__`` runs. This helper is the same bind,
without starting Flask or uvicorn.
"""
from __future__ import annotations

import socket


def claim_loopback(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen(8)
    except OSError:
        sock.close()
        raise
    return sock
