"""What a paired device may ask for, here and through a connection to another harness: never a pairing code or the devices."""
import pytest

from xnloom.server.app import BASE, _device_may


@pytest.mark.parametrize("method, path", [("POST", "/devices/pairing"), ("GET", "/devices"), ("POST", "/devices/tailscale"),
                                          ("PATCH", "/devices/x"), ("DELETE", "/devices/x"), ("PATCH", "/settings/x")])
def test_a_device_never_pairs_or_manages_devices_here_or_through_a_connection(method, path):
    assert not _device_may(method, BASE + path)
    assert not _device_may(method, f"/connect/a-computer{BASE}{path}")


def test_a_device_still_chats_and_reads_the_pictures_of_an_open_folder():
    for method, path in (("POST", "/sessions/s1/messages"), ("GET", "/workspaces/w1/file"), ("GET", "/image-models")):
        assert _device_may(method, BASE + path) and _device_may(method, f"/connect/a-computer{BASE}{path}")


def test_a_device_decides_what_waits_in_the_inbox_of_a_harness_it_reaches():
    # The phone answers questions already (POST /approvals/{id}); an inbox (capability inbox) is the same kind of decision.
    for method, path in (("GET", "/inbox"), ("POST", "/inbox/decide")):
        assert _device_may(method, f"/connect/a-computer{BASE}{path}")
    assert not _device_may("DELETE", f"/connect/a-computer{BASE}/inbox")
