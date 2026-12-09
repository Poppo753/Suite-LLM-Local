"""Build the compact text state sent to Jev. Keep it small: Jev bills input tokens."""


def estimate_tokens(text):
    return max(1, len(text or "") // 4)


def build_state(task, fleet, order, runtime, task_chars=1500):
    t = (task or "")[:task_chars]
    fleet_lines = []
    for mid in order:
        f = fleet[mid]
        fleet_lines.append(
            "%s(ctx=%d,startup=%.1fs,warm=%.2fs,tps=%s,vram=%dMB,tier=%d)%s: %s"
            % (mid, f["ctx"], f["startup_s"], f["warm_ttft_s"],
               f["gen_tps"], f["vram_mib"], f["tier"],
               " CPU_OFFLOAD" if f.get("cpu_offload") else "",
               f["blurb"]))
    lines = ["TASK: " + t, "FLEET:"]
    lines.extend("  " + l for l in fleet_lines)
    lines.append("RUNTIME: active=%s queue=%s est_tokens=%s max_tokens=%s" % (
        runtime.get("active"), runtime.get("queue", 0),
        runtime.get("est_tokens"), runtime.get("max_tokens", 0)))
    return "\n".join(lines)
