from afterread.modules.reviews.schedule import can_advance


def test_can_advance():
    assert can_advance(True, "v1", "v1", "d1", "d1")
    assert not can_advance(True, "v1", "v2", "d1", "d1")
    assert not can_advance(True, "v2", "v2", None, "d1")
    assert not can_advance(True, "v2", "v2", "d1", "d2")
    assert not can_advance(False, "v2", "v2", "d1", "d1")
