from afterread.telemetry.details import diagnostics_visible


def test_diagnostics_visible():
    assert not diagnostics_visible(-1)
    assert diagnostics_visible(604799)
    assert not diagnostics_visible(604800)
