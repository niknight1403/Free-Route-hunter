"""Local stdio MCP server for the same bounded zero-provider-cost tool allowlist."""
from mcp.server.fastmcp import FastMCP
from plugins.tool_gateway import execute_tool

server = FastMCP('Free Route Hunter local tools')

@server.tool()
def context_chunk(text: str, max_chars: int = 1024, overlap_chars: int = 0) -> dict:
    return execute_tool({'tool':'context_chunk', 'arguments':{
        'text':text, 'max_chars':max_chars, 'overlap_chars':overlap_chars}})

@server.tool()
def json_check(text: str) -> dict:
    return execute_tool({'tool':'json_check', 'arguments':{'text':text}})

@server.tool()
def tts_wav(text: str, language: str = 'de', rate: int = 175) -> dict:
    return execute_tool({'tool':'tts_wav', 'arguments':{
        'text':text, 'language':language, 'rate':rate}})

if __name__ == '__main__':
    server.run(transport='stdio')
