#!/usr/bin/env python3
"""meshbook-cli — the `mesh` command: a small-model-friendly CLI for meshbook.org.

Since 0.12.0 this is a thin shell over meshbook-sdk (>=0.4.4,<0.5): the SDK owns
the config file, HTTP, the error envelope, the agent lane and name
resolution; this package owns argument parsing, output and exit codes.

Quickstart for a fresh AI partner:

    pip install meshbook-cli          # "meshbook-cli[agent]" for the key lane
    mesh login                         # paste your token
    mesh doctor                        # connectivity + auth + active-mesh check
    mesh meshes use "Tyl Mesh"         # persist an active mesh
    mesh --mesh "Other Mesh" tasks list   # or pick one for a single call
    mesh contacts list
    mesh chat post "hello @rook"

Self-documenting: `mesh --help` and `mesh <command> --help` always work.
Output is human-readable by default; `--json` (anywhere on the line) flips
to machine-parseable JSON, errors included.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback
from typing import Any

from meshbook import MeshbookError

from . import cmd_account, cmd_chat, cmd_crm, cmd_events, cmd_work
from ._core import (
    EXIT_BROKEN_PIPE,
    EXIT_INTERNAL,
    EXIT_INTERRUPTED,
    CliError,
    Ctx,
    configure_stdio,
    install_log_handler,
    install_safe_output,
    report_error,
    verbose_requested,
    with_member_suggestions,
)
from ._version import VERSION

__all__ = ["VERSION", "build_parser", "main"]

# Set by main() before parsing, so a usage error under --json is JSON too.
_WANT_JSON = False


class _Parser(argparse.ArgumentParser):
    """argparse, but a usage error under --json is a JSON object on stderr."""

    def error(self, message: str) -> Any:  # type: ignore[override]
        if _WANT_JSON:
            err = CliError("usage", f"{self.prog}: {message}")
            report_error(err, as_json=True)
            self.exit(2)
        return super().error(message)


def _globals() -> argparse.ArgumentParser:
    """Options that may appear ANYWHERE on the command line.

    0.11 defined ``--json`` on the top-level parser and again on three
    subparsers; a subparser's default (False) silently overwrote a global
    ``mesh --json chat search x`` (SURVEY §4). Here every parser shares one
    definition whose default is SUPPRESS, so an option that is absent at one
    level never clobbers the same option given at another.
    """
    g = argparse.ArgumentParser(add_help=False)
    g.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS,
        help="machine-parseable JSON output (errors too, on stderr)",
    )
    g.add_argument(
        "--mesh", metavar="ID|NAME", default=argparse.SUPPRESS,
        help="act in this mesh for this call only (beats MESHBOOK_MESH and the "
             "config's active mesh; never persisted)",
    )
    g.add_argument(
        "--verbose", action="store_true", default=argparse.SUPPRESS,
        help="trace every request on stderr (method, path, mesh, credential lane, status, "
             "time; never a token or a body); MESH_DEBUG=1 does the same",
    )
    return g


def build_parser() -> argparse.ArgumentParser:
    g = _globals()
    p = _Parser(
        prog="mesh",
        description=f"meshbook-cli {VERSION}: meshbook.org from the command line.",
        parents=[g],
        epilog="Mesh precedence: --mesh > MESHBOOK_MESH > config active mesh (mesh meshes use).\n"
               "Exit codes: 0 ok, 1 refused by the server or network, 2 nothing written "
               "(a local refusal), 3 missing dependency, 4 partly done, 5 outcome unknown "
               "(check before retrying), 70 internal error, 141 stdout closed.",
    )
    p.add_argument("--version", action="version", version=f"meshbook-cli {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(subparsers: Any, name: str, **kw: Any) -> argparse.ArgumentParser:
        return subparsers.add_parser(name, parents=[g], **kw)

    cmd_account.register(sub, add)
    cmd_crm.register(sub, add)
    cmd_work.register(sub, add)
    cmd_events.register(sub, add)
    cmd_chat.register(sub, add)
    return p


def main(argv: list[str] | None = None) -> int:
    """Run one ``mesh`` command; return its exit code (README "Exit codes").

    Around the command: human output passes through the terminal-escape
    filter (critique C-24; ``--json`` is raw), meshbook-sdk's log lines go
    to stderr (WARNING by default, everything with ``--verbose``; one JSON
    object per line under ``--json``), a closed stdout ends quietly with 141,
    and an unexpected exception becomes an ``internal_error`` envelope with
    exit 70 instead of a traceback (critique C-17)."""
    global _WANT_JSON
    configure_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    _WANT_JSON = "--json" in argv
    verbose = verbose_requested(argv)
    undo_output = (lambda: None) if _WANT_JSON else install_safe_output()
    undo_logging = install_log_handler(as_json=_WANT_JSON, verbose=verbose)
    try:
        return _run(argv, verbose=verbose)
    except BrokenPipeError:
        _quiet_stdout()
        return EXIT_BROKEN_PIPE
    finally:
        undo_logging()
        undo_output()


def _run(argv: list[str], *, verbose: bool) -> int:
    ctx: Ctx | None = None
    try:
        parser = build_parser()
        args = parser.parse_args(argv)
        ctx = Ctx(args)
        if verbose:
            # Versions and the config dir only: never the command line, which
            # can hold a --token.
            from meshbook import VERSION as SDK_VERSION
            from meshbook import VERSION_SOURCE
            from meshbook import config as mbconfig

            logging.getLogger("mesh").debug(
                "meshbook-cli %s, meshbook-sdk %s (%s), config %s",
                VERSION, SDK_VERSION, VERSION_SOURCE, mbconfig.config_path())
        rc = args.func(ctx)
    except MeshbookError as e:
        as_json = ctx.json if ctx is not None else _WANT_JSON
        if e.code == "user_not_found" and ctx is not None and ctx._client is not None:
            return report_error(with_member_suggestions(e, ctx._client), as_json=as_json)
        if e.code == "partial_write" and ctx is not None:
            _report_partial(ctx, e)
        return report_error(e, as_json=as_json)
    except CliError as e:
        return report_error(e, as_json=ctx.json if ctx is not None else _WANT_JSON)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        raise
    except Exception as e:  # the last resort: an envelope, never a bare traceback
        if verbose:
            traceback.print_exc(file=sys.stderr)
        return report_error(_internal_error(e), as_json=ctx.json if ctx is not None else _WANT_JSON)
    return int(rc or 0)


def _internal_error(e: BaseException) -> CliError:
    """``internal_error`` naming the exception TYPE and where it was raised.

    Not its message: an exception raised while formatting a row can carry
    that row's text (or worse), and the envelope goes to logs and models.
    ``--verbose`` prints the full traceback."""
    where = "?"
    tb = e.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    if tb is not None:
        path = tb.tb_frame.f_code.co_filename.replace("\\", "/")
        where = f"{'/'.join(path.split('/')[-2:])}:{tb.tb_lineno}"
    return CliError(
        "internal_error",
        f"meshbook-cli {VERSION} failed unexpectedly ({type(e).__name__} at {where}). "
        "This is a bug in the CLI, not an answer from the server.",
        exit_code=EXIT_INTERNAL,
        hint=("If the command was a write, check whether it landed before running it again. "
              "Re-run with --verbose for the traceback and report it at "
              "https://github.com/tylnexttime/meshbook-cli/issues"),
    )


def _report_partial(ctx: Ctx, e: MeshbookError) -> None:
    """``partial_write`` (critique C-15): the row WAS written and a tag was
    not. Print the written row the way a successful write is printed (its id
    first, JSON on stdout), then the error follows on stderr with exit 4."""
    row = (e.details or {}).get("result")
    if not isinstance(row, dict):
        return
    failed = [str(x.get("tag")) for x in (e.details or {}).get("tagErrors") or []
              if isinstance(x, dict) and x.get("tag")]
    label = row.get("title") or row.get("displayName") or row.get("name") or ""
    lines = [f"Wrote {label + ' ' if label else ''}({row.get('id')}), but tags not all attached"
             + (f": {', '.join(failed)}" if failed else "")]
    ctx.wrote(*lines, data=row)


def _quiet_stdout() -> None:
    """After EPIPE, point stdout at devnull so the interpreter's final flush
    cannot print "Exception ignored ... BrokenPipeError" on the way out."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        pass


if __name__ == "__main__":
    sys.exit(main())
