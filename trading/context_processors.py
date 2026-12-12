from .services import data, universe


def market_context(request):
    method_key = universe.method_from_request(request)
    return {
        "data_source": data.configured_source(),
        "universe_groups": universe.method_groups(),
        "universe_method": universe.METHODS[method_key],
        "universe_size": universe.settings_size(),
        # keep other query params (e.g. ?rank= or ?strategy=) when switching universe
        "carry_params": [(k, v) for k, v in request.GET.items() if k != "universe"],
    }
