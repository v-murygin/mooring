import socket

from tests.ports import free_port


def test_free_port_never_hands_out_a_port_that_is_in_use():
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        taken = held.getsockname()[1]
        ports = {free_port() for _ in range(20)}
    assert taken not in ports
    assert all(p > 1023 for p in ports)
