import pytest

from valise import dtc
from valise.connection import BackendError, SimBackend, parse_scenario


@pytest.mark.parametrize(
    "text, key, codes",
    [
        ("aucun défaut", "aucun", []),
        ("AUCUN", "aucun", []),
        ("P0420", "P0420", ["P0420"]),
        ("P0171 + P0300", "P0171+P0300", ["P0171", "P0300"]),
        ("p0171,p0300 P0171", "P0171+P0300", ["P0171", "P0300"]),
    ],
)
def test_parse_scenario(text, key, codes):
    assert parse_scenario(text) == (key, codes)


def test_unknown_scenario_is_a_clean_error():
    with pytest.raises(BackendError, match="scénario"):
        parse_scenario("n'importe quoi")


def make(scenario, tmp_path=None, **kw):
    path = tmp_path / "state.json" if tmp_path else None
    backend = SimBackend(scenario, state_path=path, profile_id="clio3", **kw)
    backend.connect()
    return backend


def test_same_interface_as_real_backend():
    from valise.connection import Backend, ObdBackend

    for cls in (SimBackend, ObdBackend):
        assert issubclass(cls, Backend)
        for method in ("get_vin", "read_dtcs", "read_freeze_frame", "clear_dtcs", "read_live"):
            assert callable(getattr(cls, method))


def test_scenarios():
    assert make("aucun défaut").read_dtcs().stored == []
    assert make("P0420").read_dtcs().stored == ["P0420"]
    assert make("P0171 + P0300").read_dtcs().stored == ["P0171", "P0300"]
    assert len(make("P0420").get_vin()) == 17


def test_freeze_frame_only_for_triggering_code():
    backend = make("P0171 + P0300")
    frame = backend.read_freeze_frame()
    assert frame.dtc == "P0300"
    assert "RPM" in frame.values
    assert make("P0171").read_freeze_frame() is None


def test_clear_really_empties_everything():
    backend = make("P0171 + P0300")
    assert backend.clear_dtcs() is True
    readout = backend.read_dtcs()
    assert readout.stored == [] and readout.pending == []
    assert backend.read_freeze_frame() is None


def test_permanent_codes_survive_clear():
    backend = make("P0420", permanent=["P0420"])
    backend.clear_dtcs()
    assert backend.read_dtcs().permanent == ["P0420"]
    outcome = dtc.clear(backend)
    assert outcome.permanent == ["P0420"] and outcome.remaining == []


def test_state_persists_between_instances(tmp_path):
    first = make("P0420", tmp_path)
    first.clear_dtcs()
    first.close()

    second = make("P0420", tmp_path)  # nouveau « processus »
    assert second.read_dtcs().stored == []
    assert second.notice and "--sim-reset" in second.notice

    reset = make("P0420", tmp_path, reset=True)
    assert reset.read_dtcs().stored == ["P0420"]
    assert reset.notice is None


def test_changing_scenario_reinitialises_state(tmp_path):
    make("P0420", tmp_path).clear_dtcs()
    assert make("P0171 + P0300", tmp_path).read_dtcs().stored == ["P0171", "P0300"]
