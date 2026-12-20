"""Command-line interface for Hermes Skill Manager."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from typing import Optional, Sequence

from . import PACKAGE_NAME, __version__
from .adapter import ADAPTER_NAME, AdapterOperationError, install_adapter, remove_adapter
from .diagnostics import build_report, render_human
from .hermes import inspect_hermes_config
from .profiles import ProfileSelection, ProfileSelectionError, resolve_profile, validate_profile_name


def _profile_name_arg(value: str) -> str:
    try:
        return validate_profile_name(value)
    except ProfileSelectionError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _add_selection_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--profile",
        metavar="NAME",
        type=_profile_name_arg,
        help="Hermes profile name ('default' or a name under <base>/profiles/)",
    )
    parser.add_argument(
        "--root",
        metavar="PATH",
        help="explicit profile root directory",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PACKAGE_NAME,
        description=(
            "Standalone diagnostics and optional observer adapter for Hermes Agent skills. "
            "Runs without Hermes, credentials, network access or model calls."
        ),
        epilog=(
            "Profile precedence: --root > --profile > HERMES_HOME > "
            "<base>/active_profile > <base> (default $HOME/.hermes). "
            "The CLI never edits native Hermes configuration."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{PACKAGE_NAME} {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    doctor = subparsers.add_parser(
        "doctor",
        help="inspect runtime, profile, configuration, Hermes and adapter state read-only",
        description=(
            "Run read-only diagnostics. Missing Hermes or a missing adapter is a supported "
            "standalone state. Exit codes: 0 ok/supported, 1 actionable error or incompatible "
            "component, 2 usage error. Native configuration is never modified."
        ),
    )
    _add_selection_args(doctor)
    doctor.add_argument("--json", action="store_true", dest="json_output",
                        help="emit stable machine-readable JSON")

    adapter = subparsers.add_parser(
        "adapter",
        help="install or remove the optional observer-only Hermes adapter files",
        description=(
            "Manage only <profile-root>/plugins/hermes-skill-manager. Native Hermes config "
            "is never edited; use Hermes's own plugin commands to enable or disable the adapter."
        ),
    )
    adapter_sub = adapter.add_subparsers(dest="adapter_command", metavar="ACTION")

    install = adapter_sub.add_parser("install", help="copy the adapter files into the profile")
    _add_selection_args(install)
    install.add_argument("--force", action="store_true",
                         help="replace an existing adapter installation with different contents")

    remove = adapter_sub.add_parser("remove", help="remove the adapter files from the profile")
    _add_selection_args(remove)

    return parser


def _resolve_for_cli(parser: argparse.ArgumentParser, args: argparse.Namespace) -> ProfileSelection:
    if getattr(args, "profile", None) is not None and getattr(args, "root", None) is not None:
        parser.error("--profile and --root are mutually exclusive")
    try:
        return resolve_profile(profile=getattr(args, "profile", None),
                               root=getattr(args, "root", None))
    except ProfileSelectionError as exc:
        parser.error(str(exc))


def _native_hermes_prefix(selection: ProfileSelection) -> str:
    if selection.name and selection.name != "default":
        return f"hermes -p {selection.name}"
    if selection.source == "explicit-root" and selection.root is not None:
        return f"HERMES_HOME={shlex.quote(str(selection.root))} hermes"
    return "hermes"


def _adapter_config_warning(selection: ProfileSelection) -> Optional[str]:
    config = inspect_hermes_config(selection.root)
    if not config.lists_known or config.enabled_names is None or config.disabled_names is None:
        return None
    if ADAPTER_NAME in config.enabled_names or ADAPTER_NAME in config.disabled_names:
        prefix = _native_hermes_prefix(selection)
        return (
            "Native Hermes config still references hermes-skill-manager; run "
            f"`{prefix} plugins remove hermes-skill-manager` for the profile "
            "(or remove it from plugins.enabled/plugins.disabled) to finish cleanup."
        )
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2

    if args.command == "doctor":
        if getattr(args, "profile", None) is not None and getattr(args, "root", None) is not None:
            parser.error("--profile and --root are mutually exclusive")
        try:
            selection = resolve_profile(profile=args.profile, root=args.root)
        except ProfileSelectionError as exc:
            selection = ProfileSelection(
                name=None,
                root=None,
                source="explicit-selection",
                requested=True,
                error=str(exc),
            )
        report = build_report(selection)
        if args.json_output:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print(render_human(report))
        return int(report["exit_code"])

    if args.command == "adapter":
        if not getattr(args, "adapter_command", None):
            parser.error("adapter requires an action: install or remove")
        selection = _resolve_for_cli(parser, args)
        if selection.error or selection.root is None:
            print(f"error: {selection.error or 'profile root unavailable'}", file=sys.stderr)
            return 1
        if args.adapter_command == "install":
            try:
                status, destination = install_adapter(selection.root, force=args.force)
            except AdapterOperationError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            if status == "already-installed":
                print(f"Adapter already installed at {destination}")
                return 0
            print(f"Installed adapter at {destination}")
            print("Native Hermes config was not modified.")
            prefix = _native_hermes_prefix(selection)
            print(f"Enable it with Hermes's native command: "
                  f"`{prefix} plugins enable hermes-skill-manager` for this profile.")
            return 0
        if args.adapter_command == "remove":
            try:
                status, destination = remove_adapter(selection.root)
            except AdapterOperationError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            if status == "not-installed":
                print(f"Adapter is not installed at {destination}")
                return 0
            print(f"Removed adapter from {destination}")
            print("Native Hermes config was not modified.")
            warning = _adapter_config_warning(selection)
            if warning:
                print(f"warning: {warning}")
            return 0

    parser.error("unknown command")
    return 2
