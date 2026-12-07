"""Command line interface: python -m carrier_checkup 1234567"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import TextIO

from . import __version__
from .config import Settings, build_provider
from .dot import InvalidDotNumberError
from .providers import FixtureStore
from .providers.base import (
    CarrierDataProvider,
    CarrierNotFoundError,
    ProviderConfigError,
    ProviderUnavailableError,
)
from .render import render_text, to_dict
from .service import CheckupService

EXIT_OK = 0
EXIT_INVALID_INPUT = 2
EXIT_NOT_FOUND = 3
EXIT_UNAVAILABLE = 4
EXIT_CONFIG = 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="carrier_checkup",
        description="Plain-English safety report card for a trucking company (USDOT number).",
    )
    parser.add_argument("dot", nargs="?", help="USDOT number, e.g. 1234567 or 'USDOT 1234567'")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="use built-in fictional demo carriers")
    mode.add_argument("--live", action="store_true", help="use the live FMCSA API (needs webKey)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    parser.add_argument(
        "--list-demo", action="store_true", help="list the demo USDOT numbers and exit"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    provider: CarrierDataProvider | None = None,
    settings: Settings | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    args = build_parser().parse_args(argv)

    if args.list_demo:
        for dot, name, scenario in FixtureStore().describe():
            print(f"{dot}  {name}  - {scenario}", file=out)
        return EXIT_OK
    if not args.dot:
        print("error: give a USDOT number, e.g. python -m carrier_checkup 99000001", file=err)
        return EXIT_INVALID_INPUT

    settings = settings or Settings.from_env()
    owned = provider is None
    try:
        if provider is None:
            force = True if args.demo else (False if args.live else None)
            provider = build_provider(settings, force_demo=force)
        card = CheckupService(provider).check(args.dot)
    except InvalidDotNumberError as exc:
        print(f"error: {exc}", file=err)
        return EXIT_INVALID_INPUT
    except CarrierNotFoundError as exc:
        print(f"not found: {exc}", file=err)
        return EXIT_NOT_FOUND
    except ProviderConfigError as exc:
        print(f"configuration error: {exc}", file=err)
        return EXIT_CONFIG
    except ProviderUnavailableError as exc:
        print(f"unavailable: {exc}", file=err)
        return EXIT_UNAVAILABLE
    finally:
        close = getattr(provider, "close", None)
        if owned and callable(close):
            close()

    if args.json:
        print(json.dumps(to_dict(card), indent=2), file=out)
    else:
        print(render_text(card), file=out)
    return EXIT_OK
