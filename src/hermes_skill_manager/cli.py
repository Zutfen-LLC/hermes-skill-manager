"""Command-line interface for Hermes Skill Manager."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import sys
from typing import Optional, Sequence

from . import PACKAGE_NAME, __version__
from .adapter import ADAPTER_NAME, AdapterOperationError, install_adapter, remove_adapter
from .diagnostics import build_report, render_human
from .hermes import inspect_hermes_config
from . import maintenance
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

    inventory = subparsers.add_parser("inventory", help="observe or report local skill packages")
    inventory_sub = inventory.add_subparsers(dest="inventory_command", required=True)
    for action, help_text in (("scan", "observe skills and save a snapshot"),
                              ("report", "read inventory history without scanning"),
                              ("reconcile", "scan disk independently of Hermes (requires explicit selection)"),
                              ("maintenance", "rank stored observations without scanning")):
        command = inventory_sub.add_parser(action, help=help_text)
        _add_selection_args(command)
        command.add_argument("--json", action="store_true", dest="json_output")
        if action in ("scan", "reconcile"):
            command.add_argument("--retain-scans", type=int, default=maintenance.RETENTION)
        if action == "maintenance":
            command.add_argument("--location", metavar="ID", help="show retained history for a location ID")
            command.add_argument("--body-thresholds", type=int, nargs=4, default=maintenance.THRESHOLDS)
            command.add_argument("--rapid-chars-per-day", type=float, default=maintenance.ABS_RATE)
            command.add_argument("--rapid-percent-per-day", type=float, default=maintenance.PCT_RATE)
    migrate = inventory_sub.add_parser(
        "migrate", help="explicitly upgrade a schema-1 inventory database to compact schema 2")
    _add_selection_args(migrate)
    migrate.add_argument("--json", action="store_true", dest="json_output")

    references = subparsers.add_parser(
        "references", help="observe references in one explicitly selected physical package")
    references.add_argument("--package", required=True, type=Path, metavar="ABSOLUTE_PATH")
    references.add_argument("--json", action="store_true", dest="json_output")

    proposal = subparsers.add_parser(
        "proposal",
        help="generate a reviewable compaction proposal for one skill (never modifies native skills)",
        description=(
            "Generate a private, local compaction candidate for one eligible skill. Native skills are "
            "never modified. Dry run by default: pass --artifact-dir to write the proposal, unified "
            "diff, mapping and provenance outside the native skills store."
        ),
    )
    proposal_sub = proposal.add_subparsers(dest="proposal_command", required=True)
    for command, help_text in (("validate", "independently reconstruct a proposal without writing"),
                               ("apply", "check an explicitly reviewed proposal; refuse unsupported writes")):
        review_parser = proposal_sub.add_parser(command, help=help_text)
        review_parser.add_argument("--root", required=True, metavar="PATH")
        review_parser.add_argument("--skill", required=True, metavar="SELECTOR")
        review_parser.add_argument("--artifact-dir", required=True, type=Path)
        review_parser.add_argument("--reviewed-digest", required=command == "apply")
        review_parser.add_argument("--json", action="store_true", dest="json_output")
    generate = proposal_sub.add_parser("generate", help="build a proposal for one explicit skill")
    _add_selection_args(generate)
    generate.add_argument("--skill", required=True, metavar="SELECTOR",
                          help="one skill selected by directory name, category/name path, or unique declared name")
    generate.add_argument("--artifact-dir", metavar="PATH",
                          help="write private artifacts to this new/empty directory (default: dry run, no files)")
    generate.add_argument("--json", action="store_true", dest="json_output")
    generate.add_argument("--provider", default="deterministic",
                          choices=("deterministic", "fake", "openai-compatible"),
                          help="placement provider (deterministic default; fake offline; openai-compatible refuses network dispatch)")
    generate.add_argument("--max-cost-usd", type=float, metavar="USD",
                          help="positive bounded cost limit; required for any non-deterministic provider")
    generate.add_argument("--model", metavar="NAME", help="model name for an opt-in provider")
    generate.add_argument("--endpoint", metavar="URL", help="reserved endpoint option; no network provider is qualified")
    generate.add_argument("--usd-per-1k-tokens", type=float, metavar="USD",
                          help="reserved price option; caller pricing alone cannot qualify a network provider")
    generate.add_argument("--max-output-tokens", type=int, default=2048)
    generate.add_argument("--api-key-env", default="HSM_MODEL_API_KEY",
                          help="reserved key environment option; not read by this release")
    generate.add_argument("--allow-skill-transmission", action="store_true",
                          help="explicit skill-transmission acknowledgement; does not enable network requests")
    generate.add_argument("--fake-mode", default="ok",
                          help="deterministic provider failure simulation (only with --provider fake)")
    generate.add_argument("--native-hermes", metavar="PATH",
                          help="optional pinned Hermes checkout used to reuse native advisory lint findings")

    return parser


def _resolve_for_cli(parser: argparse.ArgumentParser, args: argparse.Namespace) -> ProfileSelection:
    if getattr(args, "profile", None) is not None and getattr(args, "root", None) is not None:
        parser.error("--profile and --root are mutually exclusive")
    try:
        return resolve_profile(profile=getattr(args, "profile", None),
                               root=getattr(args, "root", None))
    except ProfileSelectionError as exc:
        parser.error(str(exc))


def _native_hermes_prefix(selection: ProfileSelection) -> Optional[str]:
    """Bind guidance to a literal root using Hermes v1.0.2's pre-parser.

    A profile-shaped HERMES_HOME bypasses sticky selection without a -p flag.
    Other roots need explicit -p default: HERMES_HOME alone still follows the
    sticky active_profile. Do not re-resolve a named root from its name alone.
    """
    if selection.root is None:
        return None
    root = str(selection.root)
    # Native startup expands $VAR even after shell quoting. Control characters
    # and backticks also make the human-facing command delimiter ambiguous.
    if any(char in root for char in ("$", "\n", "\r", "`")):
        return None
    prefix = f"HERMES_HOME={shlex.quote(root)} hermes"
    if selection.root.parent.name != "profiles":
        prefix += " -p default"
    return prefix


def _manual_native_instruction(selection: ProfileSelection, *, remove: bool) -> str:
    assert selection.root is not None
    action = ("remove hermes-skill-manager from plugins.enabled and plugins.disabled"
              if remove else "add hermes-skill-manager to plugins.enabled and remove it from plugins.disabled")
    reason = (
        "Adapter files are already removed; Hermes v1.0.2 cannot reliably clean "
        "a missing plugin with plugins remove. "
        if remove else "An exact native command cannot reliably target this path. "
    )
    return (
        reason + f"Manually edit only {selection.root / 'config.yaml'}: {action}. "
        "Native Hermes config was not modified."
    )


def _adapter_config_warning(selection: ProfileSelection) -> Optional[str]:
    config = inspect_hermes_config(selection.root)
    if not config.lists_known or config.enabled_names is None or config.disabled_names is None:
        return None
    if ADAPTER_NAME in config.enabled_names or ADAPTER_NAME in config.disabled_names:
        assert selection.root is not None
        # Files are gone, so pinned plugins remove refuses before list cleanup.
        # Native config edit still selects the exact profile and preserves the
        # manager's policy of never writing native configuration itself.
        prefix = _native_hermes_prefix(selection)
        if prefix is None:
            return _manual_native_instruction(selection, remove=True)
        return (
            "Native Hermes config still references hermes-skill-manager; run "
            f"`{prefix} config edit` and remove hermes-skill-manager from "
            "plugins.enabled and plugins.disabled in "
            f"{selection.root / 'config.yaml'} to finish cleanup. "
            "Hermes v1.0.2 plugins remove requires the adapter files to still exist."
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

    if args.command == "inventory":
        from .inventory import render_inventory, render_migration, run_inventory, run_migration

        action = args.inventory_command
        if action in ("reconcile", "migrate") and args.root is None and args.profile is None:
            parser.error(f"{action} requires --profile or --root")
        location = getattr(args, "location", None)
        if location is not None and not re.fullmatch(r"[0-9a-f]{64}", location):
            parser.error("--location must be a lowercase 64-character inventory ID")
        retention = getattr(args, "retain_scans", maintenance.RETENTION)
        thresholds = getattr(args, "body_thresholds", maintenance.THRESHOLDS)
        absolute = getattr(args, "rapid_chars_per_day", maintenance.ABS_RATE)
        proportional = getattr(args, "rapid_percent_per_day", maintenance.PCT_RATE)
        try:
            maintenance.validate_policy(retention, thresholds, absolute, proportional)
        except ValueError as exc:
            parser.error(str(exc))
        selection = _resolve_for_cli(parser, args)
        if action == "migrate":
            result = run_migration(selection)
            print(json.dumps(result, indent=2, sort_keys=True) if args.json_output else render_migration(result))
            return 0 if result["status"] in ("migrated", "already-current") else 1
        result = run_inventory(selection, scan=action in ("scan", "reconcile"),
                               assessment=action == "maintenance", retention=retention, location=location,
                               thresholds=thresholds, absolute=absolute, proportional=proportional)
        render = maintenance.render if action == "maintenance" else render_inventory
        print(json.dumps(result, indent=2, sort_keys=True) if args.json_output else render(result))
        return {"complete": 0, "partial": 3}.get(result["status"], 1)

    if args.command == "references":
        from .reference_diagnostics import diagnose

        report = diagnose(args.package)
        if args.json_output:
            print(json.dumps(report, indent=2, sort_keys=True))
        else:
            print(f"STATUS: {report['status']}")
            if report['status'] in ('observed', 'partial'):
                print(f"PACKAGE: {json.dumps(report['package'], ensure_ascii=True)}")
                identity = report['physical_identity']
                print(f"PHYSICAL IDENTITY: device={identity['device']} inode={identity['inode']} mount={identity['mount_id']}")
                print(f"PACKAGE DIGEST: {report['package_digest']}")
                for item in report['occurrences']:
                    document = json.dumps(item['source_document'], ensure_ascii=True)
                    target = json.dumps(item['normalized_target'], ensure_ascii=True)
                    start, end = item['character_range']
                    print(f"{document}:{item['lines'][0]}-{item['lines'][1]} chars={start}:{end} "
                          f"{item['syntax']} {item['context']} {item['classification']} "
                          f"target={target} reason={item['reason']} "
                          f"checker_reject={item['checker_would_reject']} evidence={item['intent_evidence']}")
                for document, reason in report['checker_document_errors'].items():
                    label = 'INCOMPLETE DOCUMENT' if document in report['incomplete_documents'] else 'CHECKER ERROR'
                    print(f"{label}: {json.dumps(document, ensure_ascii=True)} {reason}")
                for document in report['checker_unattributed_documents']:
                    print(f"UNATTRIBUTED CHECKER FAILURE: {json.dumps(document, ensure_ascii=True)}")
                print('LIMITS: ' + '; '.join(report['limitations']))
                print('UNCERTAINTY: syntax and file existence do not prove author intent')
            else:
                print(f"REASON: {report['reason']}")
        return {'observed': 0, 'partial': 3}.get(report['status'], 1)

    if args.command == "proposal":
        if args.proposal_command in ("validate", "apply"):
            from .proposal_review import review

            report = review(Path(args.root), args.skill, args.artifact_dir, args.reviewed_digest,
                            apply=args.proposal_command == "apply")
            print(json.dumps(report, indent=2, sort_keys=True) if args.json_output else
                  "\n".join(f"{key.upper()}: {value}" for key, value in report.items()))
            return 0 if report["status"] == "validated" else 1
        from .proposal_provider import ProviderConfig
        from .proposals import public_report, render_proposal, run_proposal

        selection = _resolve_for_cli(parser, args)
        if selection.error or selection.root is None:
            report = {"schema_version": 1, "status": "rejected", "reason": "profile_unavailable",
                      "detail": selection.error or "profile root unavailable",
                      "selector": args.skill, "profile": {"root": str(selection.root) if selection.root else None,
                                                           "name": selection.name}}
            print(json.dumps(report, indent=2, sort_keys=True) if args.json_output else
                  f"STATUS: rejected\nREASON: {report['reason']} ({report['detail']})")
            return 1
        provider_config = ProviderConfig(
            name=args.provider, max_cost_usd=args.max_cost_usd, model=args.model,
            endpoint=args.endpoint, usd_per_1k_tokens=args.usd_per_1k_tokens,
            max_output_tokens=args.max_output_tokens, api_key_env=args.api_key_env,
            allow_skill_transmission=args.allow_skill_transmission, fake_mode=args.fake_mode)
        report = run_proposal(selection.root, args.skill,
                              artifact_dir=args.artifact_dir, provider_config=provider_config,
                              native_hermes=args.native_hermes, profile_name=selection.name)
        view = public_report(report)
        print(json.dumps(view, indent=2, sort_keys=True) if args.json_output else render_proposal(view))
        return 0 if view["status"] in ("proposed", "no_changes") else 1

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
            if prefix is None:
                print(_manual_native_instruction(selection, remove=False))
            else:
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
