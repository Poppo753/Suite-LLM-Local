"""Minimal Zen SystemOne client. Stdlib only, no dependencies."""
import json
import urllib.request
import urllib.error

ENDPOINT_DEFAULT = "https://opencode.ai/zen/v1/systemone"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) local-router"


class JevError(Exception):
    pass


def ask(model, state, questions, api_key, endpoint=ENDPOINT_DEFAULT, timeout_s=5.0):
    payload = {"model": model, "state": state, "questions": questions}
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + api_key,
                 "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")[:500]
        except Exception:
            body = ""
        raise JevError("HTTP %s: %s" % (e.code, body))
    except Exception as e:
        raise JevError("%s: %s" % (type(e).__name__, e))
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
        raise JevError("bad response shape")
    return data["answers"]


def _probs(answer):
    p = (answer or {}).get("probabilities")
    return p if isinstance(p, dict) else {}


def top_choice(answer):
    """Return (criterion_id, probability) of the argmax, or (None, 0.0)."""
    best, bestp = None, 0.0
    for k, v in _probs(answer).items():
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f > bestp:
            best, bestp = k, f
    if best is None and isinstance((answer or {}).get("choice"), str):
        return answer["choice"], float((answer or {}).get("confidence") or 0.0)
    return best, bestp


def noul(answer):
    try:
        return float((answer or {}).get("noul", 0.0))
    except (TypeError, ValueError):
        return 0.0


def score_value(answer):
    try:
        return float((answer or {}).get("score", 0.0))
    except (TypeError, ValueError):
        return 0.0
