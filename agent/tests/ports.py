"""Ports for the integration tests: handed out by the OS, so parallel runs never share one."""

import socket

_handed_out: set[int] = set()


def free_port() -> int:
    """A port nothing listens on, never the same twice in one process."""
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port not in _handed_out:
            _handed_out.add(port)
            return port
