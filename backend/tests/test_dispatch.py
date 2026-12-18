from checks.dispatch import dispatch_mode


def test_dispatch_mode():
    assert dispatch_mode(True) == "transaction"
    assert dispatch_mode(False) == "outbox"
