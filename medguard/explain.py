import json
from urllib.request import Request, urlopen


def explain(event, model):
    evidence = json.loads(event["evidence"])
    allowed = {"new_network", "new_device", "requests_30s", "requests_60s", "attempts_30s",
               "attempts_60s", "threshold_30s", "threshold_60s", "risk", "returned_rows", "page_limit",
               "report_slot_available", "execution_budget_seconds"}
    facts = {key: event[key] for key in ("decision", "reason", "action")}
    facts["evidence"] = {key: value for key, value in evidence.items() if key in allowed}
    fallback = f"{facts['decision']}: {facts['reason'].replace('_', ' ').lower()}."
    if not model:
        return "Recorded decision", fallback
    payload = json.dumps({
        "model": model, "stream": False,
        "prompt": "Explain the recorded MedGuard decision in two sentences using only these facts. "
                  "Do not infer missing causes. Facts: " + json.dumps(facts),
        "options": {"num_predict": 100},
    }).encode()
    request = Request("http://127.0.0.1:11434/api/generate", data=payload,
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=5) as response:
            summary = json.loads(response.read(16000))["response"].strip()
        if summary:
            return "AI-generated explanation", summary[:800]
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    return "Recorded decision", fallback
