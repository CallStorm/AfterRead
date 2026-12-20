from afterread.modules.files.recognition import allow_vision


def test_allow_vision():
    assert allow_vision(True, "A", "A", "vision", True)
    assert not allow_vision(True, "B", "A", "vision", True)
    assert not allow_vision(True, "A", "A", "chat", True)
    assert not allow_vision(False, "A", "A", "vision", True)
    assert not allow_vision(True, "A", "A", "vision", False)
