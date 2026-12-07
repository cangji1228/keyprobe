from __future__ import annotations

import argparse
import re
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

from .config import load_campaign, load_cases, load_devices, select_devices
from .campaign import partition_devices, record_device_mismatch, run_campaign
from .device_ops import connected_serials, factory_reset_usb, uninstall_remote, validate_package
from .mail import load_mail
from .models import ActionResult
from .oaid import load_oaid_profiles, reset_oaid
from .report import write_report
from .runner import run_case, write_result

ARTIFACT_KEEP_DAYS = 30
_RUN_DIR = re.compile(r"^\d{8}-\d{6}$")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run OEM store searches and administer lab devices")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Search OEM stores on configured devices")
    run.add_argument("--devices", required=True)
    run.add_argument("--stores", required=True)
    run.add_argument("--cases", required=True)
    run.add_argument("--output", default="artifacts")

    reset = commands.add_parser("reset", help="Factory-reset USB-attached devices listed in the device file")
    reset.add_argument("--devices", required=True)
    reset.add_argument("--id", action="append", default=[], help="Device id to reset. Repeat to select more than one.")
    reset.add_argument("--all", action="store_true", help="Reset every device in the device file")
    reset.add_argument("--confirm", action="store_true", help="Required. Confirms that these lab devices should be wiped.")
    reset.add_argument("--method", choices=("broadcast", "bootloader"), default="broadcast")

    uninstall = commands.add_parser("uninstall", help="Uninstall one app through each device's Appium endpoint")
    uninstall.add_argument("--devices", required=True)
    uninstall.add_argument("--package", required=True)
    uninstall.add_argument("--id", action="append", default=[], help="Limit the uninstall to these device ids")

    verify = commands.add_parser("verify", help="Search before install, install, search again, email the result, then reset OAID")
    verify.add_argument("--devices", required=True)
    verify.add_argument("--stores", required=True)
    verify.add_argument("--cases", required=True)
    verify.add_argument("--oaid", default="config/oaid.yaml")
    verify.add_argument("--mail", default="config/mail.yaml")
    verify.add_argument("--output", default="artifacts")
    verify.add_argument("--id", action="append", default=[], help="Limit the run to these device ids")

    oaid = commands.add_parser("oaid", help="Reset OAID from the vendor's system settings page")
    oaid.add_argument("--devices", required=True)
    oaid.add_argument("--oaid", default="config/oaid.yaml")
    oaid.add_argument("--id", action="append", default=[])
    oaid.add_argument("--confirm", action="store_true", help="Required. Confirms OAID should be reset on these lab devices.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        return run_search(args)
    if args.command == "reset":
        return reset_devices(args)
    if args.command == "uninstall":
        return uninstall_apps(args)
    if args.command == "verify":
        return verify_devices(args)
    if args.command == "oaid":
        return reset_oaid_devices(args)
    return 2


def run_search(args: argparse.Namespace) -> int:
    workers, devices = load_devices(args.devices)
    cases = load_cases(args.cases)
    output = Path(args.output) / datetime.now().strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True)
    devices, absent, extra = partition_devices(devices, connected_serials())
    record_device_mismatch(absent, extra)
    try:
        jobs = [(device, case) for device in devices for case in cases]
        results = []
        if jobs:
            with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
                futures = [pool.submit(run_case, device, case, args.stores, output) for device, case in jobs]
                for future in as_completed(futures):
                    result = future.result()
                    write_result(result, output)
                    results.append(result)
                    print(f"{result.device_id} / {result.case_id}: {result.status}")
        write_report(results, output)
        return 0 if all(item.status == "passed" for item in results) else 1
    finally:
        prune_old_artifacts(output.parent, keep=output)


def reset_devices(args: argparse.Namespace) -> int:
    if not args.confirm:
        print("Refusing factory reset without --confirm", file=sys.stderr)
        return 2
    if not args.id and not args.all:
        print("Refusing factory reset without --id or --all", file=sys.stderr)
        return 2
    try:
        devices = select_devices(args.devices, args.id or None)
    except KeyError as exc:
        print(exc, file=sys.stderr)
        return 2
    results = [factory_reset_usb(device, args.method) for device in devices]
    return _print_actions(results)


def verify_devices(args: argparse.Namespace) -> int:
    workers, _ = load_devices(args.devices)
    try:
        devices = select_devices(args.devices, args.id or None)
        campaign = load_campaign(args.cases)
        cases = load_cases(args.cases)
        profiles = load_oaid_profiles(args.oaid)
    except (KeyError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    output = Path(args.output) / datetime.now().strftime("%Y%m%d-%H%M%S")
    output.mkdir(parents=True)
    try:
        return run_campaign(
            devices,
            cases,
            campaign,
            args.stores,
            output,
            profiles,
            load_mail(args.mail),
            workers=workers,
            list_connected=connected_serials,
        )
    finally:
        prune_old_artifacts(output.parent, keep=output)


def prune_old_artifacts(root: Path, keep: Path | None = None, now: datetime | None = None, keep_days: int = ARTIFACT_KEEP_DAYS) -> list[Path]:
    """Delete entries in the artifacts root that are older than keep_days. The run just written is kept."""
    root = Path(root)
    if not root.is_dir():
        return []
    moment = now or datetime.now()
    cutoff = moment - timedelta(days=keep_days)
    kept = keep.resolve() if keep is not None else None
    removed = []
    for child in sorted(root.iterdir(), key=lambda item: item.name):
        if kept is not None and child.resolve() == kept:
            continue
        if not _older_than(child, cutoff):
            continue
        _remove_entry(child)
        removed.append(child)
        print(f"removed {child} (older than {keep_days} days)")
    return removed


def _older_than(path: Path, cutoff: datetime) -> bool:
    if _RUN_DIR.match(path.name):
        stamp = datetime.strptime(path.name, "%Y%m%d-%H%M%S")
        return stamp <= cutoff
    return datetime.fromtimestamp(path.lstat().st_mtime) <= cutoff


def _remove_entry(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink()
        return
    shutil.rmtree(path)


def reset_oaid_devices(args: argparse.Namespace) -> int:
    if not args.confirm:
        print("Refusing OAID reset without --confirm", file=sys.stderr)
        return 2
    try:
        devices = select_devices(args.devices, args.id or None)
        profiles = load_oaid_profiles(args.oaid)
    except (KeyError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    results = []
    for device in devices:
        profile = profiles.get(device.manufacturer)
        if profile is None:
            results.append(ActionResult(device.id, "reset-oaid", "failed", f"no OAID profile for {device.manufacturer}"))
        else:
            results.append(reset_oaid(device, profile))
    return _print_actions(results)


def uninstall_apps(args: argparse.Namespace) -> int:
    try:
        package = validate_package(args.package)
        devices = select_devices(args.devices, args.id or None)
    except (KeyError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    results = [uninstall_remote(device, package) for device in devices]
    return _print_actions(results)


def _print_actions(results: list[ActionResult]) -> int:
    for result in results:
        print(f"{result.device_id} / {result.action}: {result.status} {result.message}")
    return 0 if results and all(item.status == "passed" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
