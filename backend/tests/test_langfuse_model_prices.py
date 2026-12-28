"""Price definitions for local models. The script must not call a server."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _load():
    path = Path(__file__).resolve().parents[2] / "scripts" / "register_langfuse_model_prices.py"
    spec = importlib.util.spec_from_file_location("register_langfuse_model_prices", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_local_models_are_priced_at_zero_dollars() -> None:
    module = _load()
    by_name = {row["modelName"]: row for row in module.PRICE_DEFINITIONS}
    assert set(by_name) >= {"qwen3:14b", "nomic-embed-text"}
    for name in ("qwen3:14b", "nomic-embed-text", "minilm-l6-v2"):
        tier = by_name[name]["pricingTiers"][0]
        assert tier["isDefault"] is True
        assert tier["conditions"] == []
        assert tier["prices"] == {"input": 0.0, "output": 0.0}
        assert by_name[name]["unit"] == "TOKENS"


def test_register_refuses_to_run_without_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load()
    monkeypatch.delenv("NMRV2_LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("NMRV2_LANGFUSE_SECRET_KEY", raising=False)
    with pytest.raises(SystemExit):
        module.register()
