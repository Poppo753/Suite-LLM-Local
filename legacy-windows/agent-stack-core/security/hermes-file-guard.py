"""Restrict model-dispatched Hermes tools, only in the scoped ACP launcher.

The Node helper is fixed, receives only paths, and executes no agent code.
It shares canonical-path checks and the approved-root registry with ACPX.
"""
import os
from pathlib import Path
import subprocess


def check_tool(name, arguments, task_id):
    specialist_fields = {
        'mcp__specialists__analyze_media': {'question','image_path','audio_path','video_path','frame_count'},
        'mcp__specialists__respond_with_voice': {'question','output_path','image_path','audio_path'},
        'mcp__specialists__synthesize_speech': {'text','output_path','engine','language','speaker','instruct','reference_path','reference_text'},
        'mcp__specialists__parse_document': {'path'},
        'mcp__specialists__analyze_image': {'path', 'question'},
        'mcp__specialists__analyze_video': {'path', 'question', 'frame_count'},
        'mcp__specialists__transcribe_audio': {'path', 'engine', 'language'},
        'mcp__specialists__align_audio': {'path', 'text', 'language'},
    }
    if name in specialist_fields:
        # Server independently validates the path against the same approved registry.
        path_key = 'question' if name.endswith('__analyze_media') else ('output_path' if name.endswith(('__synthesize_speech','__respond_with_voice')) else 'path')
        return None if set(arguments) <= specialist_fields[name] and isinstance(arguments.get(path_key), str) else 'AgentStack: invalid specialist arguments.'
    if name == 'mcp__opendesign__search_design_resources':
        return None if set(arguments) <= {'query', 'kind'} else 'AgentStack: invalid catalog arguments.'
    if name == 'mcp__opendesign__read_design_resource':
        return None if set(arguments) == {'uri'} and isinstance(arguments['uri'], str) else 'AgentStack: invalid resource arguments.'
    # Only this fixed, operator-configured MCP is authorized. Its own server
    # validates and pins public addresses and has no filesystem/exec tools.
    if name == "mcp__scrapling__read_web_page":
        if (set(arguments) <= {"url", "css_selector"}
                and isinstance(arguments.get("url"), str)):
            return None
        return "AgentStack: invalid public-reader arguments."
    if name == "mcp__rag__read_local_file":
        return None if set(arguments) <= {"path", "max_chars"} and isinstance(arguments.get("path"), str) else "AgentStack: invalid read-only reference arguments."
    if name == "mcp__rag__search_reference_library":
        return None if set(arguments) <= {"query", "limit"} and isinstance(arguments.get("query"), str) else "AgentStack: invalid project-library search arguments."
    if name not in {"read_file", "write_file", "patch"}:
        return "AgentStack: this tool is not authorized; arbitrary commands are disabled."
    if name == "patch" and arguments.get("mode", "replace") != "replace":
        return "AgentStack: use a single-file replacement; multi-file patch is not enabled yet."
    raw = arguments.get("path")
    if not isinstance(raw, str) or not raw.strip():
        return "AgentStack: an explicit file path is required."
    try:
        from tools.file_tools import _authoritative_workspace_root, _resolve_path_for_task
        cwd = _authoritative_workspace_root(task_id)
        if not cwd or not os.path.isabs(cwd):
            return "AgentStack: no authoritative session workspace; access denied."
        # Match Hermes' tilde/MSYS translation before checking containment.
        # On Windows this resolver normalizes without dereferencing links.
        target = str(_resolve_path_for_task(raw, task_id))
        check = "--check-read-path" if name == "read_file" else "--check-write-path"
        result = subprocess.run(
            [r"C:\Program Files\nodejs\node.exe", str(Path(__file__).with_name("workspace-policy.mjs")),
             check, target],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
        )
        return None if result.returncode == 0 else "AgentStack: file path is outside the approved workspace or is protected."
    except Exception:
        return "AgentStack: path validation failed; access denied."
