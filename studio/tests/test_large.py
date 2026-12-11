"""Большие сборки (300–400 деталей): скорость и физичный порядок шагов."""
import time

import pytest

from stark_studio import hints as H
from stark_studio import project as P
from stark_studio.samples import write_stand_step


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("STARK_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    return tmp_path


def _steps(proj):
    n = {p["id"]: p["name"].split(":")[0] for p in proj["parts"]}
    return [(n[s["parts"][0]], [n[x] for f in s["fasteners"] for x in f["partIds"]]) for s in proj["steps"]]


def _check_physical(proj):
    st = _steps(proj)
    main = [m for m, _ in st]
    # отдельного шага «поставить болт» быть не должно: крепёж всегда идёт вместе со своей деталью
    assert not any("Болт" in m for m in main), main
    for sfx in ("", " (малый)"):
        housing = main.index("Корпус" + sfx)
        assert main.index("Плита стенда") < housing
        assert housing < main.index("Кронштейн" + sfx), main
        assert main.index("Шестерня Z40" + sfx) < main.index("Крышка корпуса" + sfx) < main.index("Маховик" + sfx)
        bracket_fast = [f for m, fs in st if m == "Кронштейн" + sfx for f in fs]
        assert bracket_fast and all(f == "Болт M4x16 ISO 4762" + sfx for f in bracket_fast)


def test_neighbour_module_does_not_block_side_bolts(ws, tmp_path):
    # два модуля в 50 мм друг от друга: раньше боковой болт «упирался» в соседний модуль,
    # и кронштейн с болтами ставились раньше корпуса
    proj = P.create_project(write_stand_step(tmp_path / "stand2.step", 2, 1), "stand2.step")
    assert proj["stats"]["parts"] == 33
    _check_physical(proj)


def test_stand_385_parts(ws, tmp_path):
    t0 = time.time()
    proj = P.create_project(write_stand_step(tmp_path / "stand.step", 6, 4), "stand.step")
    took = time.time() - t0
    assert proj["stats"]["parts"] == 385
    assert took < 60, f"конвейер на 385 деталях занял {took:.0f} с"  # было ~90 с только на план
    _check_physical(proj)
    _, errors, _ = P.export(proj["id"])
    assert errors == []


def test_llm_hints_are_requested_in_chunks(monkeypatch):
    steps = [{"hintKey": f"H{i:03d}", "parts": [f"P{i}"], "fasteners": []} for i in range(1, 101)]
    names = {f"P{i}": f"Деталь {i}" for i in range(1, 101)}
    sizes = []

    def fake_chunk(provider, product, chunk, names_, lang):
        sizes.append(len(chunk))
        if chunk[0]["hintKey"] == "H041":
            raise RuntimeError("сбой одной части")
        return {s["hintKey"]: "Поставьте деталь" for s in chunk}

    class FakeAnthropic:
        def __init__(self, *a, **k):
            pass

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", FakeAnthropic)
    monkeypatch.setattr(H, "_llm_chunk", fake_chunk)
    got = H.llm_hints("Стенд", steps, names)
    assert sorted(sizes) == [20, 40, 40]
    assert len(got) == 60 and "H041" not in got and "H001" in got and "H100" in got


def test_same_parts_are_listed_once_for_llm():
    names = {"P1": "Кронштейн:1", "P2": "Кронштейн:2", "P3": "Корпус"}
    assert H._part_list(["P1", "P2", "P3"], names) == ["Кронштейн ×2", "Корпус"]
