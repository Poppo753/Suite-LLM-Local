"""Unit tests: actuator, state, jev parsing, fleet schema. No network (except live test)."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import actuator as act
import jev
import state as state_mod

ROUTER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "router.json")


def cfg():
    with open(ROUTER, encoding="utf-8") as f:
        return json.load(f)


def ans(**kw):
    base = {"which_model": {"type": "choice", "choice": "qwen-9b-fast",
                            "probabilities": {"qwen-4b-utility": 0.1, "qwen-9b-fast": 0.8,
                                              "qwen-27b-heavy": 0.1, "qwen-35b-agent": 0.0}},
            "task_complexity": {"type": "score", "score": 1.0},
            "risk_of_wrong_answer": {"type": "score", "score": 0.0},
            "should_switch": {"type": "noul", "noul": 0.9}}
    base.update(kw)
    return base


class FleetTest(unittest.TestCase):
    def test_schema(self):
        c = cfg()
        for m in c["order"]:
            f = c["fleet"][m]
            self.assertGreater(f["ctx"], 0)
            self.assertGreater(f["startup_s"], 0)
            self.assertGreaterEqual(f["tier"], 0)
        self.assertIn("min_top_prob", c["thresholds"])


class ActuatorTest(unittest.TestCase):
    def setUp(self):
        c = cfg()
        self.fleet, self.order, self.th = c["fleet"], c["order"], c["thresholds"]

    def test_entry_picks_argmax(self):
        d = act.decide(ans(), "entry", "qwen-27b-heavy", 1000,
                       self.fleet, self.order, self.th)
        self.assertEqual(d["profile"], "qwen-9b-fast")
        self.assertFalse(d["switch"])
        self.assertEqual(d["source"], "jev")

    def test_ctx_rule_forces_fitting_model(self):
        d = act.decide(ans(), "entry", "qwen-27b-heavy", 90000,
                       self.fleet, self.order, self.th)
        # 90k est +20% margin = 108k need: 9b (100k) and 27b (64k) do not fit.
        # Standard complexity -> nearest fitting at/below 9b tier = 4b (200k ctx).
        self.assertEqual(d["profile"], "qwen-4b-utility")

    def test_ctx_rule_drops_unfitting_favourite(self):
        a = ans(which_model={"type": "choice", "choice": "qwen-27b-heavy",
                             "probabilities": {"qwen-27b-heavy": 0.9,
                                               "qwen-4b-utility": 0.05,
                                               "qwen-9b-fast": 0.05,
                                               "qwen-35b-agent": 0.0}})
        d = act.decide(a, "entry", "qwen-27b-heavy", 90000,
                       self.fleet, self.order, self.th)
        self.assertNotEqual(d["profile"], "qwen-27b-heavy")

    def test_low_confidence_holds_active_on_reroute(self):
        a = ans(which_model={"type": "choice", "choice": "qwen-27b-heavy",
                             "probabilities": {"qwen-27b-heavy": 0.4,
                                               "qwen-9b-fast": 0.35,
                                               "qwen-4b-utility": 0.25,
                                               "qwen-35b-agent": 0.0}})
        d = act.decide(a, "reroute", "qwen-9b-fast", 1000,
                       self.fleet, self.order, self.th)
        self.assertEqual(d["profile"], "qwen-9b-fast")
        self.assertFalse(d["switch"])

    def test_cooldown_blocks_switch(self):
        d = act.decide(ans(), "reroute", "qwen-4b-utility", 1000,
                       self.fleet, self.order, self.th,
                       now_s=100.0, last_switch_s=90.0)
        self.assertEqual(d["profile"], "qwen-4b-utility")
        self.assertFalse(d["switch"])

    def test_high_risk_breaks_cooldown(self):
        a = ans(risk_of_wrong_answer={"type": "score", "score": 2.0})
        d = act.decide(a, "reroute", "qwen-4b-utility", 1000,
                       self.fleet, self.order, self.th,
                       now_s=100.0, last_switch_s=90.0)
        self.assertTrue(d["switch"])
        self.assertEqual(d["profile"], "qwen-9b-fast")

    def test_jev_no_advice_holds(self):
        a = ans(should_switch={"type": "noul", "noul": 0.2})
        d = act.decide(a, "reroute", "qwen-4b-utility", 1000,
                       self.fleet, self.order, self.th,
                       now_s=1000.0, last_switch_s=0.0)
        self.assertFalse(d["switch"])

    def test_tools_threshold(self):
        a = ans(tool_read={"type": "noul", "noul": 0.9},
                tool_bash={"type": "noul", "noul": 0.1})
        d = act.decide(a, "entry", "qwen-27b-heavy", 1000,
                       self.fleet, self.order, self.th)
        self.assertIn("read", d["tools"])
        self.assertNotIn("bash", d["tools"])

    def test_fallback_utility(self):
        c = cfg()
        d = act.fallback_decision("riassumi questo testo brevissimo", "entry",
                                  "qwen-27b-heavy", 500,
                                  self.fleet, self.order, c["fallback"])
        self.assertEqual(d["profile"], "qwen-4b-utility")
        self.assertEqual(d["source"], "fallback")


class VisionTest(unittest.TestCase):
    def setUp(self):
        c = cfg()
        self.vorder = c["vision_order"]
        self.th = c["thresholds"]

    def test_vision_picks_omni_when_important(self):
        a = {"which_vision": {"type": "choice", "choice": "qwen-omni",
                              "probabilities": {"minicpm-v": 0.2, "qwen-omni": 0.8}},
             "risk_of_wrong_answer": {"type": "score", "score": 0.0},
             "task_complexity": {"type": "score", "score": 1.0},
             "should_switch": {"type": "noul", "noul": 0.9}}
        d = act.decide_vision(a, "qwen-4b-utility", self.vorder, self.th)
        self.assertEqual(d["profile"], "qwen-omni")
        self.assertTrue(d["switch"])

    def test_vision_low_confidence_defaults_fast(self):
        a = {"which_vision": {"type": "choice", "choice": "qwen-omni",
                              "probabilities": {"minicpm-v": 0.4, "qwen-omni": 0.45}},
             "risk_of_wrong_answer": {"type": "score", "score": 0.0},
             "task_complexity": {"type": "score", "score": 1.0},
             "should_switch": {"type": "noul", "noul": 0.9}}
        d = act.decide_vision(a, "qwen-4b-utility", self.vorder, self.th)
        self.assertEqual(d["profile"], "minicpm-v")

    def test_vision_cooldown_downgrades_omni_to_fast_on_blind(self):
        a = {"which_vision": {"type": "choice", "choice": "qwen-omni",
                              "probabilities": {"minicpm-v": 0.1, "qwen-omni": 0.9}},
             "risk_of_wrong_answer": {"type": "score", "score": 0.0},
             "task_complexity": {"type": "score", "score": 1.0},
             "should_switch": {"type": "noul", "noul": 0.9}}
        d = act.decide_vision(a, "qwen-4b-utility", self.vorder, self.th,
                              now_s=100.0, last_switch_s=90.0)
        # Blind model can never hold: cooldown downgrades omni -> fast vision.
        self.assertEqual(d["profile"], "minicpm-v")
        self.assertTrue(d["switch"])

    def test_vision_cooldown_holds_vision_active(self):
        a = {"which_vision": {"type": "choice", "choice": "qwen-omni",
                              "probabilities": {"minicpm-v": 0.1, "qwen-omni": 0.9}},
             "risk_of_wrong_answer": {"type": "score", "score": 0.0},
             "task_complexity": {"type": "score", "score": 1.0},
             "should_switch": {"type": "noul", "noul": 0.9}}
        d = act.decide_vision(a, "minicpm-v", self.vorder, self.th,
                              now_s=100.0, last_switch_s=90.0)
        self.assertEqual(d["profile"], "minicpm-v")
        self.assertFalse(d["switch"])

    def test_vision_blind_forces_switch_despite_no_advice(self):
        a = {"which_vision": {"type": "choice", "choice": "minicpm-v",
                              "probabilities": {"minicpm-v": 0.9, "qwen-omni": 0.1}},
             "risk_of_wrong_answer": {"type": "score", "score": 0.0},
             "task_complexity": {"type": "score", "score": 1.0},
             "should_switch": {"type": "noul", "noul": 0.2}}
        d = act.decide_vision(a, "qwen-9b-fast", self.vorder, self.th,
                              now_s=1000.0, last_switch_s=0.0)
        self.assertEqual(d["profile"], "minicpm-v")
        self.assertTrue(d["switch"])


class JevParseTest(unittest.TestCase):
    def test_top_choice(self):
        a = {"type": "choice", "choice": "x",
             "probabilities": {"a": 0.2, "b": 0.7}}
        self.assertEqual(jev.top_choice(a), ("b", 0.7))

    def test_top_choice_missing_probs(self):
        self.assertEqual(jev.top_choice({"type": "choice", "choice": "x"}),
                         ("x", 0.0))
        self.assertEqual(jev.top_choice({}), (None, 0.0))

    def test_noul_score(self):
        self.assertAlmostEqual(jev.noul({"noul": 0.62}), 0.62)
        self.assertAlmostEqual(jev.score_value({"score": 1.68}), 1.68)
        self.assertEqual(jev.noul({}), 0.0)

    def test_ask_error_shape(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=Exception("boom")):
            with self.assertRaises(jev.JevError):
                jev.ask("m", "s", {}, "k")


class StateTest(unittest.TestCase):
    def test_sections(self):
        c = cfg()
        s = state_mod.build_state("fix bug", c["fleet"], c["order"],
                                  {"active": "qwen-9b-fast", "est_tokens": 500})
        self.assertIn("TASK:", s)
        self.assertIn("FLEET:", s)
        self.assertIn("RUNTIME:", s)
        self.assertIn("qwen-27b-heavy", s)


if __name__ == "__main__":
    unittest.main()
