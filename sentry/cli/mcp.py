"""Operator commands for the explicitly configured MCP gateway."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID, uuid4

import yaml


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sentry")
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config")
    config_commands = config.add_subparsers(dest="action", required=True)
    check = config_commands.add_parser("check")
    check.add_argument("--config", required=True, type=Path)
    mcp = commands.add_parser("mcp")
    mcp_commands = mcp.add_subparsers(dest="action", required=True)
    serve = mcp_commands.add_parser("serve")
    serve.add_argument("--config", required=True, type=Path)
    serve.add_argument("--profile", required=True)
    serve.add_argument("--db", required=True, type=Path)
    serve.add_argument("--session-id", default=None)
    serve.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    session = commands.add_parser("session")
    session_commands = session.add_subparsers(dest="action", required=True)
    inspect = session_commands.add_parser("inspect")
    inspect.add_argument("--db", required=True, type=Path)
    inspect.add_argument("--profile", required=True)
    inspect.add_argument("--session-id", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "session":
            from sentry.core.trace import TraceReader

            if not args.db.is_file():
                raise ValueError("trace database does not exist")
            with TraceReader(args.db) as reader:
                runs = [
                    run
                    for run in reader.list_runs()
                    if run.get("profile") == args.profile and run.get("session_id") == args.session_id
                ]
                result = [
                    {**run, "calls": reader.list_calls(UUID(str(run["trace_id"])))} for run in runs
                ]
            print(json.dumps(result, default=str))
            return 0

        from sentry.runtime.config import load_config

        try:
            config = load_config(args.config)
        except (ValueError, yaml.YAMLError):
            # Parser diagnostics may quote operator secrets from a malformed file.
            print(
                "sentry: invalid configuration. Check YAML, grants and secret references.",
                file=sys.stderr,
            )
            return 2
        if args.command == "config":
            print("Configuration valid.")
            return 0
        if args.profile not in config.profiles:
            raise ValueError("unknown profile")
        if args.session_id is not None and not args.session_id.strip():
            raise ValueError("session ID must not be empty")
        if args.transport == "http" and getattr(config, "http", None) is None:
            raise ValueError("HTTP transport is not configured")
        try:
            import mcp  # noqa: F401 -- check before creating a database
        except ImportError:
            print(
                'MCP support requires the optional dependency: pip install "sentry-labs[mcp]"',
                file=sys.stderr,
            )
            return 2
        from sentry.core.trace import TraceWriter

        if args.transport == "http":
            from sentry.mcp.http import serve_http

            serve = lambda journal: serve_http(config, args.profile, journal)
        else:
            from sentry.mcp.server import serve_stdio

            serve = lambda journal: serve_stdio(
                config, args.profile, journal, args.session_id or str(uuid4())
            )
        with TraceWriter(args.db) as journal:
            asyncio.run(serve(journal))
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        # Transport exceptions may include request headers or untrusted content.
        print(
            "sentry: command failed. Check profile, database, credentials and upstream availability.",
            file=sys.stderr,
        )
        return 2
