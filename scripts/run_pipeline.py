#!/usr/bin/env python3
"""
Unified pipeline runner for UHERO DoD Intel.

Defaults to safe dry-run mode (preview Slack Block Kit JSON without posting,
saving state, or writing data/archive/). Live Slack posting requires --post
(and --force-post on non-Mondays HST) and writes 52-week rolling CSV archives.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

FETCHER_SCRIPTS = [
    "fetch_monthly_series.py",
    "fetch_usaspending.py",
    "fetch_subawards.py",
    "fetch_sam_opportunities.py",
]

ARCHIVE_TARGETS = (
    ("primes", "hawaii_dod_awards.csv"),
    ("subs", "hawaii_dod_subawards.csv"),
    ("sam", "hawaii_sam_opps.csv"),
    ("monthly", "hawaii_dod_monthly_series.csv"),
    ("adv_mfg", "hawaii_adv_mfg_signals.csv"),
)
ARCHIVE_RETENTION_WEEKS = 52
HST_TZ = ZoneInfo("Pacific/Honolulu")


def _run_script(
    script_path: Path,
    args: list[str] | None = None,
    cwd: Path | None = None,
) -> tuple[str, int, str, str]:
    """Execute a pipeline script and return (name, returncode, stdout, stderr)."""
    cmd = [sys.executable, str(script_path)] + (args or [])
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return script_path.name, proc.returncode, proc.stdout, proc.stderr


def _atomic_copy_file(src: Path, dest: Path) -> None:
    """Copy `src` to `dest` atomically via same-directory temp file and os.replace."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        shutil.copy2(src, tmp_path)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def archive_weekly_csvs(
    repo_root: Path,
    run_date: str | None = None,
    max_snapshots: int = ARCHIVE_RETENTION_WEEKS,
) -> list[Path]:
    """Write timestamped CSV snapshots under data/archive/ and prune beyond max_snapshots."""
    date_str = run_date or datetime.now(HST_TZ).strftime("%Y-%m-%d")
    archived: list[Path] = []
    for subfolder, filename in ARCHIVE_TARGETS:
        src = repo_root / "data" / filename
        if not src.exists():
            continue
        dest_dir = repo_root / "data" / "archive" / subfolder
        dest = dest_dir / f"{date_str}_{filename}"
        _atomic_copy_file(src, dest)
        archived.append(dest)

        snapshots = sorted(dest_dir.glob(f"*_{filename}"))
        if max_snapshots > 0 and len(snapshots) > max_snapshots:
            for old_snap in snapshots[:-max_snapshots]:
                old_snap.unlink(missing_ok=True)
    return archived


def run_pipeline(
    repo_root: Path,
    *,
    skip_fetch: bool = False,
    allow_partial: bool = False,
    mode: str = "auto",
    save_state: bool | None = None,
    post: bool = False,
    force_post: bool = False,
    dry_run: bool | None = None,
    now_hst: datetime | None = None,
) -> int:
    """Run fetchers concurrently, generate brief + findings, and optionally archive/post."""
    scripts_dir = repo_root / "scripts"
    effective_dry_run = bool(dry_run) if dry_run is not None else (not post)
    effective_post = bool(post) and not effective_dry_run
    if effective_dry_run and dry_run is True:
        effective_save_state = False
    elif save_state is None:
        effective_save_state = effective_post
    else:
        effective_save_state = bool(save_state)

    current_hst = now_hst or datetime.now(HST_TZ)
    if effective_post and current_hst.weekday() != 0 and not force_post:
        print(
            f"Error: Refusing to post to Slack on {current_hst.strftime('%A')} (HST); "
            "scheduled live posts run Mondays only. Pass --force-post to override.",
            file=sys.stderr,
        )
        return 1

    if not skip_fetch:
        print("Running 4 data fetchers concurrently...")
        failures: list[str] = []
        with ThreadPoolExecutor(max_workers=len(FETCHER_SCRIPTS)) as pool:
            futures = {
                pool.submit(_run_script, scripts_dir / name, None, repo_root): name
                for name in FETCHER_SCRIPTS
            }
            for fut in as_completed(futures):
                name, rc, stdout, stderr = fut.result()
                print(f"\n--- {name} (exit {rc}) ---")
                if stdout.strip():
                    print(stdout.strip())
                if stderr.strip():
                    print(stderr.strip(), file=sys.stderr)
                if rc != 0:
                    failures.append(name)

        if failures and not allow_partial:
            print(
                f"\nError: Fetcher(s) failed: {', '.join(sorted(failures))}. "
                "Pass --allow-partial to generate the brief anyway.",
                file=sys.stderr,
            )
            return 1

    brief_args = ["--mode", mode]
    if effective_save_state:
        brief_args.append("--save-state")
    name, rc, stdout, stderr = _run_script(scripts_dir / "generate_delta_brief.py", brief_args, repo_root)
    print(f"\n--- {name} (exit {rc}) ---")
    if stdout.strip():
        print(stdout.strip())
    if stderr.strip():
        print(stderr.strip(), file=sys.stderr)
    if rc != 0:
        return rc

    if effective_save_state:
        archived = archive_weekly_csvs(repo_root, run_date=current_hst.strftime("%Y-%m-%d"))
        print(f"\nArchived {len(archived)} CSV snapshot(s) under {repo_root / 'data' / 'archive'}")

    slack_args = ["--dry-run"] if not effective_post else (["--force-post"] if force_post else [])
    name, rc, stdout, stderr = _run_script(scripts_dir / "post_to_slack.py", slack_args, repo_root)
    print(f"\n--- {name} (exit {rc}) ---")
    if stdout.strip():
        print(stdout.strip())
    if stderr.strip():
        print(stderr.strip(), file=sys.stderr)
    return rc


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Run the full UHERO DoD Intel pipeline (safe dry-run by default).")
    parser.add_argument("--skip-fetch", action="store_true", help="Skip API fetchers and rebuild brief from local CSVs")
    parser.add_argument("--allow-partial", action="store_true", help="Continue brief generation even if a fetcher fails")
    parser.add_argument("--mode", choices=["auto", "delta", "baseline"], default="auto")
    parser.add_argument("--save-state", action="store_true", help="Persist brief_state.json, weekly_snapshots.csv, and data/archive/ without posting")
    parser.add_argument("--no-save-state", action="store_true", help="Do not update brief_state.json, weekly_snapshots.csv, or data/archive/")
    parser.add_argument("--post", action="store_true", help="Post generated brief to Slack and persist state/archives (Mondays HST unless --force-post)")
    parser.add_argument("--force-post", action="store_true", help="Allow --post on non-Monday days (HST)")
    parser.add_argument("--dry-run", action="store_true", help="Preview Slack Block Kit JSON without posting, saving state, or archiving (default)")
    args = parser.parse_args()

    effective_save_state = (args.save_state or (args.post and not args.dry_run)) and (not args.no_save_state) and (not args.dry_run)

    rc = run_pipeline(
        repo_root,
        skip_fetch=args.skip_fetch,
        allow_partial=args.allow_partial,
        mode=args.mode,
        save_state=effective_save_state,
        post=args.post and not args.dry_run,
        force_post=args.force_post,
        dry_run=True if args.dry_run else None,
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
