from afterread.modules.search.projection import can_switch, tokens


def test_can_switch():
    assert can_switch(50, 50, True, True)
    assert not can_switch(49, 50, True, True)
    assert not can_switch(51, 50, True, True)
    assert not can_switch(50, 50, False, True)
    assert not can_switch(50, 50, True, False)
    assert "荔枝" in tokens("长安的荔枝").split()
