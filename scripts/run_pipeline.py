#!/usr/bin/env python3
"""
Unified pipeline runner for UHERO DoD Intel.

Runs the 4 independent data fetchers concurrently, generates the stacked
weekly brief, and optionally posts (or dry-runs) the Slack Block Kit payload.
Individual scripts remain directly runnable for targeted debugging.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

FETCHER_SCRIPTS = [
    "fetch_monthly_series.py",
    "fetch_usaspending.py",
    "fetch_subawards.py",
    "fetch_sam_opportunities.py",
]


def _run_script(
    script_path: Path,
    args: list[str] | None = None,
    cwd: Path | None = None,
) -> tuple[str, int, str, str]:
    """Execute a pipeline script and return (name, returncode, stdout, stderr)."""
    cmd = [sys.executable, str(script_path)] + (args or [])
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return script_path.name, proc.returncode, proc.stdout, proc.stderr


def run_pipeline(
    repo_root: Path,
    *,
    skip_fetch: bool = False,
    allow_partial: bool = False,
    mode: str = "auto",
    save_state: bool = True,
    post: bool = False,
    dry_run: bool = False,
) -> int:
    """Run fetchers concurrently, generate the brief, and optionally post to Slack."""
    scripts_dir = repo_root / "scripts"
    if dry_run:
        save_state = False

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
    if save_state:
        brief_args.append("--save-state")
    name, rc, stdout, stderr = _run_script(scripts_dir / "generate_delta_brief.py", brief_args, repo_root)
    print(f"\n--- {name} (exit {rc}) ---")
    if stdout.strip():
        print(stdout.strip())
    if stderr.strip():
        print(stderr.strip(), file=sys.stderr)
    if rc != 0:
        return rc

    if post or dry_run:
        slack_args = ["--dry-run"] if dry_run else []
        name, rc, stdout, stderr = _run_script(scripts_dir / "post_to_slack.py", slack_args, repo_root)
        print(f"\n--- {name} (exit {rc}) ---")
        if stdout.strip():
            print(stdout.strip())
        if stderr.strip():
            print(stderr.strip(), file=sys.stderr)
        return rc

    return 0


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Run the full UHERO DoD Intel pipeline.")
    parser.add_argument("--skip-fetch", action="store_true", help="Skip API fetchers and rebuild brief from local CSVs")
    parser.add_argument("--allow-partial", action="store_true", help="Continue brief generation even if a fetcher fails")
    parser.add_argument("--mode", choices=["auto", "delta", "baseline"], default="auto")
    parser.add_argument("--no-save-state", action="store_true", help="Do not update brief_state.json or weekly_snapshots.csv")
    parser.add_argument("--post", action="store_true", help="Post generated brief to Slack")
    parser.add_argument("--dry-run", action="store_true", help="Preview Slack Block Kit JSON without posting or saving state")
    args = parser.parse_args()

    rc = run_pipeline(
        repo_root,
        skip_fetch=args.skip_fetch,
        allow_partial=args.allow_partial,
        mode=args.mode,
        save_state=not args.no_save_state and not args.dry_run,
        post=args.post,
        dry_run=args.dry_run,
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
