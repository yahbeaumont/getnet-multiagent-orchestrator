"""Tiny CLI: `getnet-agent ask "..." --user cliente1988` or `getnet-agent serve`."""

from __future__ import annotations

import argparse
import json

from app.bootstrap import build_orchestrator
from app.core.config import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="getnet-agent")
    sub = parser.add_subparsers(dest="command", required=True)

    ask = sub.add_parser("ask", help="run one message through the orchestrator")
    ask.add_argument("message")
    ask.add_argument("--user", default="cliente1988")
    ask.add_argument("--locale", default="pt-BR")
    ask.add_argument("--json", action="store_true", help="print the full JSON response")

    serve = sub.add_parser("serve", help="start the HTTP API")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()
    if args.command == "serve":
        import uvicorn

        uvicorn.run("app.main:app", host=args.host, port=args.port)
        return

    orchestrator, _ = build_orchestrator(get_settings())
    result = orchestrator.handle(message=args.message, user_id=args.user, locale=args.locale)
    if args.json:
        print(json.dumps(result.__dict__, ensure_ascii=False, indent=2, default=str))
        return
    print(result.answer)
    print(
        f"\n[route={result.route} agents={','.join(result.agent_path)} "
        f"confidence={result.confidence} latency={result.latency_ms}ms "
        f"trace={result.trace_url}]"
    )
    if result.handoff:
        print(f"[handoff ticket={result.handoff['ticket_id']} queue={result.handoff['queue']}]")


if __name__ == "__main__":
    main()
