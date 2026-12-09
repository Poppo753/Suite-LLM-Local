"""Exercise the installed dispatch guard without a model or file mutations."""
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, r"D:\AI\Apps\Hermes\hermes-agent")
os.environ["HERMES_HOME"] = r"D:\AI\Apps\Hermes"
os.environ["TERMINAL_CWD"] = r"F:\AI\AgentStack\workspaces\handoff-e2e-20260901"
os.environ["AGENTSTACK_FILE_GUARD"] = str(Path(__file__).with_name("hermes-file-guard.py"))
from tools.registry import ToolRegistry

# Regression: a historical rollback kept model.extra_body but lost the provider
# section actually consumed by Hermes. Verify the effective adapter settings.
from hermes_cli.config import load_config_readonly, get_compatible_custom_providers
from agent.agent_init import _custom_provider_extra_body_for_agent
config=load_config_readonly()
extras=_custom_provider_extra_body_for_agent(provider='custom',model='qwen-35b-agent',
    base_url='http://127.0.0.1:18000/v1',custom_providers=get_compatible_custom_providers(config))
assert extras and extras['chat_template_kwargs']['enable_thinking'] is False
assert extras['max_tokens']==1024 and config['model']['context_length']==131072
assert config['model']['default']=='qwen-35b-agent'
assert config['auxiliary']['title_generation']['enabled'] is False
assert config['platform_toolsets']['acp']==['file']
print('Hermes effective provider/context/toolset regression PASS')

registry = ToolRegistry()
calls = []
def handler(args, **kwargs):
    calls.append(args)
    return "CALLED"
for name in ("read_file", "write_file", "patch", "terminal", "mcp__scrapling__read_web_page", 'mcp__opendesign__read_design_resource', 'mcp__specialists__transcribe_audio', 'mcp__specialists__analyze_media', 'mcp__specialists__respond_with_voice'):
    registry.register(name, "test", {}, handler)

assert registry.dispatch("read_file", {"path": "01-opencode-context.md"}, task_id="policy-test") == "CALLED"
assert registry.dispatch("write_file", {"path": "guard-test.txt", "content": "unused"}, task_id="policy-test") == "CALLED"
for name, args in (
    ("read_file", {"path": "../outside.txt"}),
    ("read_file", {"path": "~/outside.txt"}),
    ("read_file", {"path": "/c/Users/USER/outside.txt"}),
    ("write_file", {"path": ".qwen/settings.json"}),
    ("patch", {"path": "a.txt", "mode": "patch"}),
    ("terminal", {"command": "echo blocked"}),
):
    result = registry.dispatch(name, args, task_id="policy-test")
    assert result != "CALLED", (name, result)
assert len(calls) == 2
assert registry.dispatch("mcp__scrapling__read_web_page", {"url": "https://example.com/"}) == "CALLED"
assert registry.dispatch("mcp__scrapling__read_web_page", {"url": "https://example.com/", "command": "denied"}) != "CALLED"
assert registry.dispatch('mcp__specialists__transcribe_audio', {'path':'test.wav'}) == 'CALLED'
assert registry.dispatch('mcp__specialists__transcribe_audio', {'path':'test.wav','command':'denied'}) != 'CALLED'
assert registry.dispatch('mcp__specialists__analyze_media', {'question':'Test','audio_path':'test.wav'}) == 'CALLED'
assert registry.dispatch('mcp__specialists__respond_with_voice', {'question':'Test','output_path':'new.wav'}) == 'CALLED'
assert registry.dispatch('mcp__specialists__respond_with_voice', {'question':'Test','output_path':'new.wav','command':'denied'}) != 'CALLED'
assert registry.dispatch('mcp__opendesign__read_design_resource', {'uri':'od://skills/test/SKILL.md'}) == 'CALLED'
assert registry.dispatch('mcp__opendesign__read_design_resource', {'uri':'od://skills/test/SKILL.md','command':'denied'}) != 'CALLED'
os.environ["AGENTSTACK_FILE_GUARD"] += ".missing"
assert registry.dispatch("read_file", {"path": "input.txt"}, task_id="policy-test") != "CALLED"
print("Hermes installed dispatch guard: allowed files, outside/config/command/missing-policy rejection PASS")

# Exercise the real file handler as well as the stubbed authorization tests.
os.environ["AGENTSTACK_FILE_GUARD"] = str(Path(__file__).with_name("hermes-file-guard.py"))
import json
from model_tools import handle_function_call
from tools.terminal_tool import register_task_env_overrides
register_task_env_overrides("policy-real-read", {"cwd": os.environ["TERMINAL_CWD"]})
result = json.loads(handle_function_call(
    "read_file", {"path": "01-opencode-context.md"}, task_id="policy-real-read",
    enabled_tools=["read_file"], enabled_toolsets=["file"],
))
assert "ORBITA-4729" in result.get("content", ""), result
print("Hermes actual file handler and middleware: authorized read PASS")
