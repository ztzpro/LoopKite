import argparse
import sqlite3
from importlib.metadata import version
from pathlib import Path

import uvicorn
from loopkite_ai.config import configured
from loopkite_core import ContextPolicy
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import document_plugins

from .app import create_app


def main():
    parser = argparse.ArgumentParser(description="LoopKite local console")
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + version("loopkite-web")
    )
    parser.add_argument("--demo", action="store_true")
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
        model = configured(demo=args.demo)
        plugins = document_plugins(
            KnowledgeBase, documents=args.document, path=args.index, plugin=args.plugin
        )
    except sqlite3.Error as exc:
        parser.error(f"cannot access index ({type(exc).__name__})")
    except (ValueError, LookupError, OSError) as exc:
        parser.error(str(exc))
    app = create_app(
        model,
        plugins=plugins,
        demo=args.demo,
        context=context,
        worker_count=args.worker_concurrency if args.workers else 0,
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
