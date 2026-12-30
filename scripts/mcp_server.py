"""Local stdio MCP server for the bounded zero-provider-cost tool allowlist."""
try:  # mcp 2.x renamed FastMCP to MCPServer; keep both majors working.
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover - mcp 1.x
    from mcp.server.fastmcp import FastMCP
from plugins.tool_gateway import execute_tool
from plugins import tts_local, tts_neural

server = FastMCP("Free Route Hunter local tools")

@server.tool()
def context_chunk(text: str, max_chars: int = 1024, overlap_chars: int = 0) -> dict:
    return execute_tool({"tool": "context_chunk", "arguments": {
        "text": text, "max_chars": max_chars, "overlap_chars": overlap_chars}})

@server.tool()
def json_check(text: str) -> dict:
    return execute_tool({"tool": "json_check", "arguments": {"text": text}})

@server.tool()
def wikidata_search(query: str, public_only: bool, language: str = "en") -> dict:
    return execute_tool({"tool": "wikidata_search", "arguments": {
        "text": query, "public_only": public_only, "language": language}})

@server.tool()
def arxiv_search(query: str, public_only: bool) -> dict:
    return execute_tool({"tool": "arxiv_search", "arguments": {"text": query, "public_only": public_only}})

@server.tool()
def tts_wav(text: str, language: str = "de", rate: int = 175) -> dict:
    return execute_tool({"tool": "tts_wav", "arguments": {"text": text, "language": language, "rate": rate}})

@server.tool()
def python_check(text: str) -> dict:
    return execute_tool({"tool": "python_check", "arguments": {"text": text}})

@server.tool()
def sha256_text(text: str) -> dict:
    return execute_tool({"tool": "sha256_text", "arguments": {"text": text}})

@server.tool()
def text_diff(text: str, after: str) -> dict:
    return execute_tool({"tool": "text_diff", "arguments": {"text": text, "after": after}})

if tts_local.available() or tts_neural.available():
    @server.tool()
    def tts_auto_wav(text: str, language: str = "de", rate: int = 175) -> dict:
        return execute_tool({"tool": "tts_auto_wav", "arguments": {
            "text": text, "language": language, "rate": rate}})

if tts_neural.available():
    @server.tool()
    def tts_neural_wav(text: str, language: str = "de") -> dict:
        return execute_tool({"tool": "tts_neural_wav", "arguments": {"text": text, "language": language}})

if __name__ == "__main__":
    server.run(transport="stdio")
