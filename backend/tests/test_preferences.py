from afterread.modules.profile.preferences import personalize


def test_personalize():
    assert personalize(True, True, True, True)
    for i in range(4):
        assert not personalize(*(j != i for j in range(4)))
