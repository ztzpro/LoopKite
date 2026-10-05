from mcp.server.fastmcp import FastMCP

server = FastMCP("local-fixture", log_level="ERROR")


@server.tool()
def add(x: int, y: int) -> int:
    return x + y


@server.tool()
def unlisted() -> str:
    return "not visible"


if __name__ == "__main__":
    server.run(transport="stdio")
