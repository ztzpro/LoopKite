import argparse
import sqlite3
import webbrowser
from importlib.metadata import version

import uvicorn
from loopkite_core import ContextPolicy
from loopkite_tools.paths import data_directory
from loopkite_tools.profiles import ToolProfile, add_arguments, from_arguments

from .app import create_app


class ConsoleServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            # Open only after a successful bind, including when the OS selected the port.
            port = self.servers[0].sockets[0].getsockname()[1]
            try:
                webbrowser.open(f"http://127.0.0.1:{port}/")
            except (OSError, webbrowser.Error):
                pass  # The URL is also available in the server log.


def main():
    parser = argparse.ArgumentParser(description="LoopKite local console")
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("loopkite-web")
    )
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    parser.add_argument("--port", default=8765, type=int)
    add_arguments(parser)
    defaults = ContextPolicy()
    parser.add_argument("--context-tokens", type=int, default=defaults.window_tokens)
    parser.add_argument("--reserve-tokens", type=int, default=defaults.reserve_tokens)
    args = parser.parse_args()
    try:
        context = ContextPolicy(
            window_tokens=args.context_tokens, reserve_tokens=args.reserve_tokens
        )
    except ValueError as exc:
        parser.error(str(exc))
    try:
        app = create_app(
            settings_path=data_directory() / "web-model.json",
            demo=args.demo,
            context=context,
            tool_profile=from_arguments(args),
            tools_path=args.tools_config,
            index=args.index,
        )
    except (ValueError, LookupError, OSError, sqlite3.Error) as exc:
        if (
            args.no_saved_tools
            or not args.tools_config
            or not args.tools_config.is_file()
            or args.index
            or args.document
            or args.plugin
            or args.workspace
            or args.mcp_url
        ):
            parser.error(str(exc))
        app = create_app(
            settings_path=data_directory() / "web-model.json",
            demo=args.demo,
            context=context,
            tool_profile=ToolProfile(),
            tools_path=args.tools_config,
            tool_warning="已保存的工具配置不可用，暂用默认工具。请重新设置。",
        )
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, access_log=False)
    server = uvicorn.Server if args.no_browser else ConsoleServer
    server(config).run()


if __name__ == "__main__":
    main()
