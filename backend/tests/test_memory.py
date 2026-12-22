from afterread.companion.memory import usable_summary


def test_usable_summary():
    assert usable_summary(0, 1, 5, 6, True)
    assert not usable_summary(5, 5, 9, 10, True)
    assert not usable_summary(0, 1, 5, 5, True)
    assert not usable_summary(0, 1, 5, 6, False)
