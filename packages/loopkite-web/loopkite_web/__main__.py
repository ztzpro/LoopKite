import argparse
from pathlib import Path

import uvicorn
from loopkite_ai.config import configured
from loopkite_core import ContextPolicy
from loopkite_core.plugins import installed
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import library

from .app import create_app


def main():
    parser = argparse.ArgumentParser(description="LoopKite local console")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--plugin")
    defaults = ContextPolicy()
    parser.add_argument("--context-tokens", type=int, default=defaults.window_tokens)
    parser.add_argument("--reserve-tokens", type=int, default=defaults.reserve_tokens)
    parser.add_argument("--document", action="append", default=[], type=Path)
    args = parser.parse_args()
    plugins = []
    try:
        context = ContextPolicy(
            window_tokens=args.context_tokens, reserve_tokens=args.reserve_tokens
        )
        model = configured(demo=args.demo)
        if args.plugin:
            plugins.append(installed(args.plugin, documents=args.document))
        elif args.document:
            kb = KnowledgeBase()
            for path in args.document:
                kb.add_document(path)
            plugins.append(library(kb))
    except (ValueError, LookupError, OSError) as exc:
        parser.error(str(exc))
    app = create_app(model, plugins=plugins, demo=args.demo, context=context)
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
