import pytest
from afterread.modules.conversations.scope import selected_sources


def test_selected_sources():
    assert selected_sources({"n"}, {"m"}, {"m", "n"}) == {"n"}
    with pytest.raises(ValueError):
        selected_sources({"n"}, {"n"}, {"n"})
    with pytest.raises(ValueError):
        selected_sources({"n"}, set(), {"other"})
