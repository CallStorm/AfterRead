from afterread.modules.knowledge.confirm import decide_card


def test_decide_card():
    assert decide_card("create", None, None) == "new"
    assert decide_card("revise", "v1", "v1") == "append"
    assert decide_card("revise", "v1", "v2") == "conflict"
