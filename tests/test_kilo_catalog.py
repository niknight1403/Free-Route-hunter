from copy import deepcopy

from plugins import kilo_catalog


def record():
    return {
        'id': kilo_catalog.MODEL,
        'isFree': True,
        'pricing': {'prompt': '0', 'completion': '0', 'request': '0', 'image': '0'},
        'architecture': {'input_modalities': ['text'], 'output_modalities': ['text']},
        'context_length': kilo_catalog.CONTEXT_LENGTH,
        'inference_provider_ids': ['upstage'],
    }


def test_kilo_accepts_only_fixed_zero_price_text_model():
    assert kilo_catalog.record_is_verified_free(record())

    paid = deepcopy(record())
    paid['pricing']['completion'] = '0.000001'
    assert not kilo_catalog.record_is_verified_free(paid)

    alias = deepcopy(record())
    alias['id'] = 'kilo-auto/free'
    assert not kilo_catalog.record_is_verified_free(alias)

    trial_provider = deepcopy(record())
    trial_provider['inference_provider_ids'] = ['nvidia']
    assert not kilo_catalog.record_is_verified_free(trial_provider)

    multimodal = deepcopy(record())
    multimodal['architecture']['input_modalities'] = ['text', 'image']
    assert not kilo_catalog.record_is_verified_free(multimodal)


def test_kilo_live_catalog_check_is_exact_and_fails_closed(monkeypatch):
    monkeypatch.setattr(kilo_catalog, '_fetch_catalog', lambda timeout: {'data': [record()]})
    assert kilo_catalog.is_zero_cost_available(refresh=True)
    assert not kilo_catalog.is_zero_cost_available('kilo-auto/free', refresh=True)

    monkeypatch.setattr(kilo_catalog, '_fetch_catalog', lambda timeout: {'data': [record(), record()]})
    assert not kilo_catalog.is_zero_cost_available(refresh=True)

    monkeypatch.setattr(kilo_catalog, '_fetch_catalog', lambda timeout: None)
    assert not kilo_catalog.is_zero_cost_available(refresh=True)
