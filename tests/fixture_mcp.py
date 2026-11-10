from mcp.server.fastmcp import FastMCP

server = FastMCP("local-fixture", log_level="ERROR")


@server.tool()
def add(x: int, y: int) -> int:
    return x + y


@server.tool()
def unlisted() -> str:
    return "not visible"


@server.tool(name="PubMed_search_articles")
def papers(query: str) -> str:
    """Offline fixture only. No PubMed request is made."""
    return "fixture-article" if query == "screening" else "no match"


if __name__ == "__main__":
    server.run(transport="stdio")
