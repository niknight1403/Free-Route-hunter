import pytest
from plugins.catalog_audit import audit_catalog, eligible


def model(model_id="example/model:free", **prices):
    return {"id": model_id, "pricing": {"prompt": "0", "completion": "0", **prices},
            "architecture": {"output_modalities": ["text"]}}


def test_only_zero_cost_explicit_free_text_models():
    assert eligible(model())
    assert eligible(model("openrouter/free"))
    assert not eligible(model("example/paid"))
    assert not eligible(model(completion="0.00001"))
    assert not eligible(model(request="0.01"))
    assert not eligible(model(image="invalid"))
    assert not eligible(model(prompt="NaN"))
    assert not eligible({"id": "example/model:free", "pricing": {"prompt": "0"}})
    image = model()
    image["architecture"]["output_modalities"] = ["image"]
    assert not eligible(image)


def test_audit_reports_candidates_and_missing_without_mutating_config():
    config = {"routes": {"llm": [{"provider": "openrouter", "model": "example/current:free"},
                                 {"provider": "openrouter", "model": "example/removed:free"},
                                 {"provider": "openrouter", "model": "openrouter/free"},
                                 {"provider": "ollama_local", "model": "local"}], "plugins": []}}
    result = audit_catalog(config, {"data": [model("example/current:free"), model("example/new:free"),
                                            model("example/paid:free", request="1")]})
    assert result["configured_eligible"] == ["example/current:free"]
    assert result["configured_not_verified"] == ["example/removed:free"]
    assert result["configured_aliases"] == ["openrouter/free"]
    assert result["new_candidates"] == ["example/new:free"]
    assert result["inference_verified"] is False
    assert len(config["routes"]["llm"]) == 4


@pytest.mark.parametrize("data", [{}, {"data": []}, {"data": [None]}, {"data": [model(), model()]}])
def test_bad_catalog_fails_closed(data):
    with pytest.raises(ValueError):
        audit_catalog({"routes": {"llm": []}}, data)
