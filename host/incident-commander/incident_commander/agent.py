# SPDX-License-Identifier: Apache-2.0
"""Optional LLM provider (env: BULKHEAD_LLM_PROVIDER = anthropic | openai-compatible, BULKHEAD_LLM_MODEL, keys from env).

Single-shot: the complete event list and metrics are placed in the prompt (a run has tens of events) and the model must
answer with JSON sentences carrying citations. There is no tool loop. The checker is the safeguard: anything it cannot
ground is dropped. No keys or endpoints are stored in the repository; `transport` is injectable for tests."""
import json
import os
import urllib.request

PROMPT = ("You are the incident commander for a vehicle-computer fault test. Write a short postmortem (4-8 sentences). "
          "Every sentence MUST end with citations like [evt:E000123] naming the events that support it, or [metrics] for the metrics block. "
          "Only state facts present in the cited events. Do not speculate about causes you cannot cite. "
          'Reply with JSON only: {"sentences":[{"text":"...","cites":["E000123"]}]}')


def _http(url, headers, body, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=dict(headers, **{"content-type": "application/json"}))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def propose(events, metrics, provider=None, model=None, transport=_http):
    provider = provider or os.environ.get("BULKHEAD_LLM_PROVIDER", "templated")
    model = model or os.environ.get("BULKHEAD_LLM_MODEL", "")
    ctx = PROMPT + "\n\nEVENTS:\n" + "\n".join(json.dumps({k: e[k] for k in e if k != "t"}) for e in events if e.get("t") == "event") + "\n\nMETRICS:\n" + json.dumps(metrics)
    if provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("BULKHEAD_LLM_API_KEY")
        if not key or not model:
            raise RuntimeError("anthropic provider needs ANTHROPIC_API_KEY and BULKHEAD_LLM_MODEL")
        r = transport("https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"},
                      {"model": model, "max_tokens": 1200, "messages": [{"role": "user", "content": ctx}]})
        text = "".join(b.get("text", "") for b in r.get("content", []))
    elif provider == "openai-compatible":
        key, base = os.environ.get("BULKHEAD_LLM_API_KEY", ""), os.environ.get("BULKHEAD_LLM_BASE_URL", "")
        if not base or not model:
            raise RuntimeError("openai-compatible provider needs BULKHEAD_LLM_BASE_URL and BULKHEAD_LLM_MODEL")
        r = transport(base.rstrip("/") + "/chat/completions", {"authorization": "Bearer " + key},
                      {"model": model, "messages": [{"role": "user", "content": ctx}]})
        text = r["choices"][0]["message"]["content"]
    else:
        raise RuntimeError("unknown provider " + provider)
    a, b = text.find("{"), text.rfind("}")
    return json.loads(text[a:b + 1]).get("sentences", [])
