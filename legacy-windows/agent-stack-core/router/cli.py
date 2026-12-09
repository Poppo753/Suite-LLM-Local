"""Router CLI (A: entry usage, manual reroute checks). Prints one JSON decision.

The API key is never printed. Resolution order: --key-file, OPENCODE_ZEN_KEY,
%USERPROFILE%\\.local\\share\\opencode\\auth.json (opencode.key).
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jev
import state as state_mod
import actuator as act

JEV_MODEL = "jev-1.13-free"


def load_router(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def resolve_key(explicit):
    if explicit:
        with open(explicit, encoding="utf-8") as f:
            return f.read().strip()
    env = os.environ.get("OPENCODE_ZEN_KEY")
    if env:
        return env.strip()
    auth = os.path.join(os.path.expanduser("~"), ".local", "share",
                        "opencode", "auth.json")
    try:
        with open(auth, encoding="utf-8") as f:
            return json.load(f)["opencode"]["key"]
    except Exception as e:
        raise SystemExit("no Zen key: use --key-file or OPENCODE_ZEN_KEY (%s)" % e)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Jev model router")
    ap.add_argument("--task", required=True)
    ap.add_argument("--mode", choices=["entry", "reroute"], default="entry")
    ap.add_argument("--current", default="qwen-27b-heavy")
    ap.add_argument("--est-tokens", type=int, default=0)
    ap.add_argument("--max-tokens", type=int, default=0)
    ap.add_argument("--router", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "router.json"))
    ap.add_argument("--key-file", default=None)
    ap.add_argument("--no-jev", action="store_true", help="force regex fallback")
    ap.add_argument("--vision", action="store_true",
                    help="vision branch: Jev picks minicpm-v vs qwen-omni")
    ap.add_argument("--timeout-ms", type=int, default=None)
    args = ap.parse_args(argv)

    cfg = load_router(args.router)
    fleet, order, th = cfg["fleet"], cfg["order"], cfg["thresholds"]
    if args.vision:
        questions = dict(cfg["questions_vision"])
        est = args.est_tokens or state_mod.estimate_tokens(args.task)
        if args.no_jev:
            dec = {"profile": cfg["vision_order"][0], "switch": args.current != cfg["vision_order"][0],
                   "confidence": 0.0, "reason": "fallback: fast vision default",
                   "tools": ["read"], "source": "fallback"}
            print(json.dumps(dec))
            return 0
        try:
            key = resolve_key(args.key_file)
            st = state_mod.build_state(args.task, cfg["vision_fleet"], cfg["vision_order"],
                                       {"active": args.current, "queue": 0,
                                        "est_tokens": est, "max_tokens": args.max_tokens})
            answers = jev.ask(JEV_MODEL, st, questions, key,
                              timeout_s=(args.timeout_ms or th["jev_timeout_ms"]) / 1000.0)
            dec = act.decide_vision(answers, args.current, cfg["vision_order"], th,
                                    now_s=time.time(), last_switch_s=None)
            dec["latency_note"] = "jev"
            print(json.dumps(dec))
            return 0
        except jev.JevError as e:
            dec = {"profile": cfg["vision_order"][0], "switch": args.current != cfg["vision_order"][0],
                   "confidence": 0.0, "reason": "fallback: fast vision default",
                   "tools": ["read"], "source": "fallback"}
            dec["error"] = str(e)[:200]
            print(json.dumps(dec))
            return 0
    questions = dict(cfg["questions_entry"])
    if args.mode == "reroute":
        questions.update(cfg.get("questions_reroute_extra", {}))
    for g, instr in cfg.get("tool_questions", {}).items():
        questions["tool_" + g] = {"type": "noul", "instructions": instr}

    est = args.est_tokens or state_mod.estimate_tokens(args.task)
    runtime = {"active": args.current, "queue": 0,
               "est_tokens": est, "max_tokens": args.max_tokens}
    st = state_mod.build_state(args.task, fleet, order, runtime)

    if args.no_jev:
        dec = act.fallback_decision(args.task, args.mode, args.current,
                                    est, fleet, order, cfg["fallback"])
        print(json.dumps(dec))
        return 0
    try:
        key = resolve_key(args.key_file)
        answers = jev.ask(JEV_MODEL, st, questions, key,
                          timeout_s=(args.timeout_ms or th["jev_timeout_ms"]) / 1000.0)
        dec = act.decide(answers, args.mode, args.current, est, fleet,
                         order, th, now_s=time.time(), last_switch_s=None)
        dec["latency_note"] = "jev"
        print(json.dumps(dec))
        return 0
    except jev.JevError as e:
        dec = act.fallback_decision(args.task, args.mode, args.current,
                                    est, fleet, order, cfg["fallback"])
        dec["error"] = str(e)[:200]
        print(json.dumps(dec))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
