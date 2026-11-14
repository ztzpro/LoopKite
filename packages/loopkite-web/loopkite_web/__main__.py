import argparse
import sqlite3
import webbrowser
from importlib.metadata import version
from pathlib import Path

import uvicorn
from loopkite_core import ContextPolicy
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import document_plugins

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
    parser.add_argument("--plugin")
    parser.add_argument("--workers", action="store_true")
    parser.add_argument("--worker-concurrency", type=int, choices=range(1, 9), default=3)
    defaults = ContextPolicy()
    parser.add_argument("--context-tokens", type=int, default=defaults.window_tokens)
    parser.add_argument("--reserve-tokens", type=int, default=defaults.reserve_tokens)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--document", action="append", default=[], type=Path)
    args = parser.parse_args()
    try:
        context = ContextPolicy(
            window_tokens=args.context_tokens, reserve_tokens=args.reserve_tokens
        )
        plugins = document_plugins(
            KnowledgeBase, documents=args.document, path=args.index, plugin=args.plugin
        )
    except sqlite3.Error as exc:
        parser.error(f"cannot access index ({type(exc).__name__})")
    except (ValueError, LookupError, OSError) as exc:
        parser.error(str(exc))
    app = create_app(
        settings_path=Path.home() / ".loopkite" / "web-model.json",
        plugins=plugins,
        demo=args.demo,
        context=context,
        worker_count=args.worker_concurrency if args.workers else 0,
    )
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, access_log=False)
    server = uvicorn.Server if args.no_browser else ConsoleServer
    server(config).run()


if __name__ == "__main__":
    main()
