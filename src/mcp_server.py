"""MCP server exposing the four tools over stdio. The agent starts it itself; to try it by hand: uv run python -m src.mcp_server"""
from mcp.server.mcpserver import MCPServer

from src import tools

mcp = MCPServer("deliverydesk")
for fn in (tools.lookup_order, tools.check_refund_eligibility, tools.issue_refund, tools.escalate_to_human):
    mcp.tool()(fn)

if __name__ == "__main__":
    mcp.run()
