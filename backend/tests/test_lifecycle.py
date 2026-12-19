from afterread.jobs.lifecycle import retry_local


def test_retry_local():
    assert retry_local("failed", False, 1, 3)
    assert not retry_local("unknown", True, 0, 3)
    assert not retry_local("failed", False, 3, 3)
