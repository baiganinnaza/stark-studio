"""Release gate exercises a real, isolated localhost Studio through its CLI."""
import importlib.util
from pathlib import Path


def test_cli_to_published_operator_artifacts(tmp_path):
    path = Path(__file__).resolve().parents[1] / "tools" / "release_smoke.py"
    spec = importlib.util.spec_from_file_location("stark_release_smoke", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with module.isolated_server(tmp_path) as client:
        result = module.verify(client)
    assert result["immutable_snapshot"] and result["gate_status"] == 422
