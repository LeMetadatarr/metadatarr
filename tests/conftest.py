"""No test reaches the network: a non-loopback connection fails the test.

Mark a test ``live`` to let it connect.
"""
import socket

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "live: the test connects to real services")


@pytest.fixture(autouse=True)
def _no_network(request, monkeypatch):
    if request.node.get_closest_marker("live"):
        yield
        return
    attempts = []

    def guard(real):
        def connect(sock, address):
            if (sock.family in (socket.AF_INET, socket.AF_INET6)
                    and address[0] not in ("localhost", "::1")
                    and not address[0].startswith("127.")):
                attempts.append(address[:2])
                raise ConnectionRefusedError(f"test reached the network: {address[:2]}")
            return real(sock, address)
        return connect

    monkeypatch.setattr(socket.socket, "connect", guard(socket.socket.connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guard(socket.socket.connect_ex))
    yield
    if attempts:
        pytest.fail(f"test reached the network: {sorted(set(attempts))}", pytrace=False)
