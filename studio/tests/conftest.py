"""Общие фикстуры: тестовая STEP-сборка и проект во временном STARK_WORKSPACE."""
import pytest

from stark_studio import project as P
from stark_studio.samples import write_sample_step


@pytest.fixture(scope="session")
def sample_step(tmp_path_factory):
    return write_sample_step(tmp_path_factory.mktemp("cad") / "gearbox.step")


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setenv("STARK_WORKSPACE", str(tmp_path / "ws"))
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENROUTER_API_KEY", "STARK_LLM_PROVIDER", "STARK_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path


@pytest.fixture()
def proj(ws, sample_step):
    return P.create_project(sample_step, "gearbox.step")
