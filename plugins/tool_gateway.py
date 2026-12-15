"""Bounded built-in tools; no arbitrary shell, filesystem access or network. TTS uses a private temporary WAV."""
import json
from plugins.chunker import split_text
from plugins import tts_local, tts_neural, dev_tools

TOOLS = [
    {"id": "context_chunk", "description": "Split text into bounded overlapping chunks.",
     "cost": 0, "free_only": True, "input": {"text": "string", "max_chars": "integer 128..4096", "overlap_chars": "integer 0..max_chars/4"}},
    {"id": "json_check", "description": "Validate strict JSON syntax without external schema resolution.",
     "cost": 0, "free_only": True, "input": {"text": "string"}},
]

TTS_TOOL = {"id": "tts_wav", "description": "Synthesize bounded local speech as WAV/base64; no network.",
            "cost": 0, "free_only": True, "input": {"text": "string 1..240", "language": "de/en/fr/es/it", "rate": "integer 160..220"}}

DEV_TOOLS = [
    {"id":"python_check","description":"Parse Python syntax; never execute code.","cost":0,"free_only":True,"input":{"text":"string"}},
    {"id":"sha256_text","description":"Compute SHA-256 for text.","cost":0,"free_only":True,"input":{"text":"string"}},
    {"id":"text_diff","description":"Bounded unified text diff.","cost":0,"free_only":True,"input":{"text":"string","after":"string"}},
]
NEURAL_TOOL={"id":"tts_neural_wav","description":"Offline Piper speech using installed German or English voice.","cost":0,"free_only":True,"input":{"text":"string 1..240","language":"de/en"}}
def available_tools():
    return TOOLS + DEV_TOOLS + ([TTS_TOOL] if tts_local.available() else []) + ([NEURAL_TOOL] if tts_neural.available() else [])


def _reject_constant(_):
    raise ValueError("Non-JSON constant")


def execute_tool(body):
    if not isinstance(body, dict) or set(body) != {"tool", "arguments"}:
        raise ValueError("invalid_tool_request")
    name, args = body["tool"], body["arguments"]
    if not isinstance(name, str) or not isinstance(args, dict):
        raise ValueError("invalid_tool_request")
    text = args.get("text")
    if not isinstance(text, str) or len(text) > 32000:
        raise ValueError("invalid_tool_text")
    if name == "context_chunk":
        if not set(args) <= {"text", "max_chars", "overlap_chars"}:
            raise ValueError("invalid_tool_arguments")
        size = args.get("max_chars", 1024)
        overlap = args.get("overlap_chars", 0)
        if type(size) is not int or not 128 <= size <= 4096 or type(overlap) is not int or not 0 <= overlap <= size // 4:
            raise ValueError("invalid_chunk_bounds")
        result = {"chunks": split_text(text, size, overlap)}
    elif name == "tts_wav":
        if not set(args) <= {"text", "language", "rate"}:
            raise ValueError("invalid_tool_arguments")
        result = tts_local.synthesize(text, args.get("language", "de"), args.get("rate", 175))
    elif name in ("python_check","sha256_text","text_diff"):
        result=dev_tools.run(name,args)
    elif name == "tts_neural_wav":
        if not set(args)<={"text","language"}:
            raise ValueError("invalid_tool_arguments")
        result=tts_neural.synthesize(text,args.get("language","de"))
    elif name == "json_check":
        if set(args) != {"text"}:
            raise ValueError("invalid_tool_arguments")
        try:
            json.loads(text, parse_constant=_reject_constant)
            valid = True
        except (ValueError, RecursionError):
            valid = False
        result = {"valid": valid}
    else:
        raise ValueError("unknown_tool")
    return {"tool": name, "cost": 0, "free_only": True, "result": result}
