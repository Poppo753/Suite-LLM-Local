"""Decision logic on top of Jev answers. Deterministic, fully unit-tested.

A (entry): pick the best initial profile. No switch cost (cold start).
B (reroute): pick, then decide stay/switch with hysteresis.
Jev gives fuzzy judgements; the arithmetic (ctx fit, cooldown, cost) lives here.
"""
import re

import jev as _jev


def _sufficient(order, fleet, est_tokens):
    need = max(1, int(est_tokens or 0) * 6 // 5)  # 20% margin
    ok = [m for m in order if fleet[m]["ctx"] >= need]
    return ok or [max(order, key=lambda m: fleet[m]["ctx"])]


def _complexity_default(score, order, ok):
    if score < 0.5:
        want = 0
    elif score < 1.5:
        want = 1
    elif score < 2.5:
        want = 2
    else:
        want = 3
    want_id = order[min(want, len(order) - 1)]
    below = [m for m in ok if order.index(m) <= order.index(want_id)]
    if below:
        return max(below, key=lambda m: order.index(m))
    return min(ok, key=lambda m: order.index(m))


def decide(answers, mode, active, est_tokens, fleet, order, thresholds,
           now_s=0.0, last_switch_s=None):
    """Return {profile, switch, confidence, reason, tools, source}."""
    assert mode in ("entry", "reroute")
    min_prob = thresholds["min_top_prob"]
    ok = _sufficient(order, fleet, est_tokens)

    pick, prob = _jev.top_choice(answers.get("which_model"))
    if pick not in ok:
        # Jev's favourite does not fit the context: best fitting by prob.
        best, bestp = None, -1.0
        for k, v in ((answers.get("which_model") or {}).get("probabilities") or {}).items():
            if k in ok:
                try:
                    f = float(v)
                except (TypeError, ValueError):
                    continue
                if f > bestp:
                    best, bestp = k, f
        pick, prob = (best, bestp) if best else (None, 0.0)

    complexity = _jev.score_value(answers.get("task_complexity"))
    risk = _jev.score_value(answers.get("risk_of_wrong_answer"))

    if pick is None or prob < min_prob:
        if mode == "reroute" and active in ok:
            return _out(active, False, prob, "low-confidence: hold %s" % active,
                        _tools(answers, thresholds))
        pick = _complexity_default(complexity, order, [m for m in order if m in ok] or ok)
        return _out(pick, mode == "reroute" and pick != active, prob,
                    "low-confidence: complexity default %s" % pick,
                    _tools(answers, thresholds))

    tools = _tools(answers, thresholds)
    if mode == "entry":
        return _out(pick, False, prob, "entry pick %s" % pick, tools)

    # reroute: stay/switch economics
    if pick == active:
        return _out(pick, False, prob, "already on %s" % pick, tools)
    if _jev.noul(answers.get("should_switch")) < 0.5:
        return _out(active, False, prob, "jev advises against switch, hold %s" % active, tools)
    if (last_switch_s is not None
            and (now_s - last_switch_s) < thresholds["cooldown_s"]
            and risk < thresholds["risk_high_score"]):
        return _out(active, False, prob, "cooldown: hold %s" % active, tools)
    return _out(pick, True, prob, "switch %s -> %s" % (active, pick), tools)


def _cooling(now_s, last_switch_s, thresholds):
    return (last_switch_s is not None
            and (now_s - last_switch_s) < thresholds["cooldown_s"])


def decide_vision(answers, active, vision_order, thresholds,
                  now_s=0.0, last_switch_s=None):
    """Vision branch: Jev picks minicpm-v (fast) vs qwen-omni (important).

    Fallback (low confidence / missing) is minicpm-v: light and safe.
    Returns the same decision dict shape as decide()."""
    pick, prob = _jev.top_choice(answers.get("which_vision"))
    if pick not in vision_order:
        pick, prob = None, 0.0
    risk = _jev.score_value(answers.get("risk_of_wrong_answer"))
    complexity = _jev.score_value(answers.get("task_complexity"))
    blind = active not in vision_order
    if pick is None or prob < thresholds["min_top_prob"]:
        # complexity/risk push to omni, else fast default
        if complexity >= 2.5 or risk >= thresholds["risk_high_score"]:
            pick = vision_order[-1]
            reason = "low-confidence vision: importance default %s" % pick
        else:
            pick = vision_order[0]
            reason = "low-confidence vision: fast default %s" % pick
        if not blind and pick == active:
            return _out(pick, False, prob, reason, ["read"])
        if blind and pick == vision_order[-1] and _cooling(now_s, last_switch_s, thresholds):
            pick = vision_order[0]
            reason += " (cooldown: downgraded to fast vision)"
        return _out(pick, pick != active, prob, reason, ["read"])
    if pick == active:
        return _out(pick, False, prob, "already on vision %s" % pick, ["read"])
    if _jev.noul(answers.get("should_switch")) < 0.5 and not blind:
        return _out(active, False, prob, "jev advises against vision switch", ["read"])
    if (pick == vision_order[-1] and _cooling(now_s, last_switch_s, thresholds)
            and risk < thresholds["risk_high_score"]):
        # Cooldown gates the heavy omni, never the light minicpm-v.
        # A blind model can never hold: downgrade to fast vision.
        if blind:
            return _out(vision_order[0], True, prob,
                        "cooldown: fast vision %s instead of omni" % vision_order[0], ["read"])
        return _out(active, False, prob, "cooldown: hold %s" % active, ["read"])
    if blind and _jev.noul(answers.get("should_switch")) < 0.5:
        return _out(vision_order[0], True, prob,
                    "blind model cannot hold: fast vision %s" % vision_order[0], ["read"])
    return _out(pick, True, prob, "vision switch %s -> %s" % (active, pick), ["read"])


def _tools(answers, thresholds):
    out = []
    for group in ("read", "edit", "bash", "web", "test"):
        if _jev.noul(answers.get("tool_" + group)) >= thresholds["tool_noul"]:
            out.append(group)
    return out


def _out(profile, switch, confidence, reason, tools, source="jev"):
    return {"profile": profile, "switch": switch, "confidence": round(float(confidence), 3),
            "reason": reason, "tools": tools, "source": source}


def fallback_decision(task_text, mode, active, est_tokens, fleet, order, fb):
    """Regex fallback mirroring the gateway. Never calls the network."""
    t = (task_text or "").lower()
    if re.search(fb["utility_re"], t):
        pick = order[0]
    elif re.search(fb["heavy_re"], t):
        pick = order[-2] if len(order) > 2 else order[-1]
    elif re.search(fb["fast_re"], t):
        pick = order[1] if len(order) > 1 else order[0]
    else:
        pick = order[-1]
    ok = _sufficient(order, fleet, est_tokens)
    if pick not in ok:
        pick = ok[0]
    if mode == "reroute" and active in ok:
        return _out(active, False, 0.0, "fallback: hold %s" % active, [], source="fallback")
    return _out(pick, False, 0.0, "fallback: %s" % pick, [], source="fallback")
