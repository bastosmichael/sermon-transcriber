"""CLI entrypoints mirroring the youtube-bulk-uploader command style."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

from sermon_transcriber import __version__
from sermon_transcriber import core


def _set_state_dir(path: Optional[str]) -> None:
    if not path:
        return
    state = Path(path).expanduser().resolve()
    core.STATE_DIR = state
    core.LOG_PATH = state / "process.log"
    core.PROGRESS_PATH = state / "progress.json"
    core.FAILED_PATH = state / "failed.jsonl"


def cmd_scan(args: argparse.Namespace) -> int:
    root = Path(args.dir).expanduser().resolve()
    files = core.discover_audio(root)
    print(f"Found {len(files)} media files under {root}")
    for p in files[: args.limit or len(files)]:
        try:
            rel = p.relative_to(root)
        except ValueError:
            rel = p
        done = core.outputs_complete(p)
        print(f"  [{'done' if done else 'todo'}] {rel}")
    if args.limit and len(files) > args.limit:
        print(f"  … and {len(files) - args.limit} more")
    complete = sum(1 for p in files if core.outputs_complete(p))
    print(f"complete={complete} pending={len(files) - complete}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    root = Path(args.dir).expanduser().resolve() if args.dir else Path.cwd()
    files = core.discover_audio(root)
    complete = [p for p in files if core.outputs_complete(p)]
    pending = [p for p in files if not core.outputs_complete(p)]
    print("=== Transcription status ===")
    print(f"  root     : {root}")
    print(f"  media    : {len(files)}")
    print(f"  complete : {len(complete)}")
    print(f"  pending  : {len(pending)}")
    print(f"  pct      : {100.0 * len(complete) / max(len(files), 1):.1f}%")
    print(f"  state    : {core.STATE_DIR}")
    if args.verbose:
        print("\nNext pending:")
        for p in pending[:20]:
            try:
                print(f"  {p.relative_to(root)}")
            except ValueError:
                print(f"  {p}")
    # worker pids if any
    pids = sorted(core.STATE_DIR.glob("worker_*.pid")) if core.STATE_DIR.exists() else []
    if pids:
        print("\nWorkers:")
        for pf in pids:
            try:
                pid = int(pf.read_text().strip())
                running = (Path(f"/proc/{pid}").exists() if sys.platform.startswith("linux")
                           else os.system(f"kill -0 {pid} 2>/dev/null") == 0)
                print(f"  {pf.name}: pid {pid} {'RUNNING' if running else 'stopped'}")
            except Exception as e:
                print(f"  {pf.name}: {e}")
    logs = sorted(core.STATE_DIR.glob("process.w*.log")) if core.STATE_DIR.exists() else []
    if logs and args.verbose:
        for log in logs[-3:]:
            print(f"\n=== {log.name} (tail) ===")
            try:
                lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
                for line in lines[-6:]:
                    print(line)
            except Exception as e:
                print(e)
    return 0


def cmd_process(args: argparse.Namespace) -> int:
    """One pass over pending media (like ytbulk upload)."""
    root = Path(args.dir).expanduser().resolve() if args.dir else Path.cwd()
    core.ROOT = root
    argv = _build_core_argv(args, continuous=False)
    sys.argv = ["sermon-transcriber"] + argv
    return core.main()


def cmd_run(args: argparse.Namespace) -> int:
    """
    Continuous multi-pass processing (like ytbulk run).

    With --workers N>1, launches N background workers and waits; otherwise
    runs the continuous loop in-process.
    """
    root = Path(args.dir).expanduser().resolve() if args.dir else Path.cwd()
    core.ROOT = root
    if args.workers > 1 and args.worker is None:
        return _launch_workers(args)
    argv = _build_core_argv(args, continuous=True)
    sys.argv = ["sermon-transcriber"] + argv
    return core.main()


def _build_core_argv(args: argparse.Namespace, continuous: bool) -> List[str]:
    # core.main re-parses argv; map our flags onto process_sermons flags
    root = Path(args.dir).expanduser().resolve() if args.dir else Path.cwd()
    argv = [
        "--root", str(root),
        "--model", args.model,
        "--device", args.device,
        "--compute-type", args.compute_type,
        "--cpu-threads", str(args.cpu_threads),
        "--workers", str(getattr(args, "workers", 1) or 1),
        "--worker", str(0 if getattr(args, "worker", None) is None else args.worker),
        "--priority", args.priority or "",
    ]
    if args.limit:
        argv += ["--limit", str(args.limit)]
    if args.force:
        argv.append("--force")
    if args.only:
        argv += ["--only", args.only]
    if getattr(args, "start_after", None):
        argv += ["--start-after", args.start_after]
    # continuous loop is always on in core.main; limit disables multi-pass
    if not continuous and not args.limit:
        # single pass: use huge limit after scan by setting limit 0 and... 
        # core always loops until empty. That's fine for process too.
        pass
    return argv


def _launch_workers(args: argparse.Namespace) -> int:
    import subprocess
    import time

    core.STATE_DIR.mkdir(parents=True, exist_ok=True)
    n = args.workers
    print(f"Starting {n} workers | model={args.model} device={args.device} "
          f"compute={args.compute_type} threads={args.cpu_threads}")
    root = Path(args.dir).expanduser().resolve() if args.dir else Path.cwd()
    procs = []
    for w in range(n):
        cmd = [
            sys.executable, "-m", "sermon_transcriber",
            "--state-dir", str(core.STATE_DIR),
            "run",
            "--dir", str(root),
            "--model", args.model,
            "--device", args.device,
            "--compute-type", args.compute_type,
            "--cpu-threads", str(args.cpu_threads),
            "--workers", str(n),
            "--worker", str(w),
            "--priority", args.priority or "",
        ]
        if args.force:
            cmd.append("--force")
        if args.only:
            cmd += ["--only", args.only]
        logf = core.STATE_DIR / f"worker_{w}.stdout.log"
        fh = open(logf, "w", encoding="utf-8")
        p = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=str(Path.cwd()))
        (core.STATE_DIR / f"worker_{w}.pid").write_text(str(p.pid), encoding="utf-8")
        print(f"  worker {w} pid {p.pid} log {logf}")
        procs.append((p, fh))
        time.sleep(2)
    print("Workers launched. Monitor with: sermon-tx status -v")
    if args.detach:
        return 0
    rc = 0
    for p, fh in procs:
        r = p.wait()
        fh.close()
        if r != 0:
            rc = r
    return rc


def cmd_export(args: argparse.Namespace) -> int:
    root = Path(args.dir).expanduser().resolve() if args.dir else Path.cwd()
    files = core.discover_audio(root)
    out = Path(args.output) if args.output else None
    fh = open(out, "w", encoding="utf-8") if out else sys.stdout
    try:
        for p in files:
            try:
                rel = str(p.relative_to(root))
            except ValueError:
                rel = str(p)
            row = {
                "path": rel,
                "absolute": str(p),
                "complete": core.outputs_complete(p),
                "meta": core.parse_meta_from_path(p),
            }
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    finally:
        if out:
            fh.close()
            print(f"Wrote {len(files)} rows → {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sermon-tx",
        description=(
            "Bulk-transcribe sermon audio/video with faster-whisper. "
            "Resumable, multi-worker, writes lyrics + transcript + notes."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"sermon-transcriber v{__version__}",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument(
        "--state-dir",
        default=str(Path.cwd() / ".sermon_transcriber"),
        help="Directory for logs/progress (default: ./.sermon_transcriber)",
    )

    sub = p.add_subparsers(dest="cmd", required=True)

    def add_model_flags(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--model", default=os.environ.get("WHISPER_MODEL", "base"),
                        help="faster-whisper model size (tiny/base/small/medium/…)")
        sp.add_argument("--device", default=os.environ.get("WHISPER_DEVICE", "cpu"))
        sp.add_argument(
            "--compute-type",
            default=os.environ.get("WHISPER_COMPUTE", "int8"),
            help="int8, int8_float32, float16, float32, …",
        )
        sp.add_argument(
            "--cpu-threads",
            type=int,
            default=int(os.environ.get("WHISPER_CPU_THREADS", "4")),
        )

    s = sub.add_parser("scan", help="Discover local media files (offline)")
    s.add_argument("--dir", default=".", help="Media root directory")
    s.add_argument("--limit", type=int, default=50, help="Max paths to print")
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("status", help="Show transcription progress")
    s.add_argument("--dir", default=".", help="Media root directory")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser(
        "process",
        help="Process pending media once (like ytbulk upload)",
    )
    s.add_argument("--dir", default=".", help="Media root directory")
    s.add_argument("--only", default="", help="Substring filter on path")
    s.add_argument("--limit", type=int, default=0, help="Max files this pass")
    s.add_argument("--force", action="store_true", help="Re-transcribe even if complete")
    s.add_argument("--start-after", default="")
    s.add_argument("--priority", default=os.environ.get("PRIORITY_PATHS", ""))
    s.add_argument("--workers", type=int, default=1)
    s.add_argument("--worker", type=int, default=None)
    add_model_flags(s)
    s.set_defaults(func=cmd_process)

    s = sub.add_parser(
        "run",
        help="Continuous multi-pass processing (like ytbulk run); supports --workers N",
    )
    s.add_argument("--dir", default=".", help="Media root directory")
    s.add_argument("--only", default="")
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--force", action="store_true")
    s.add_argument("--start-after", default="")
    s.add_argument("--priority", default=os.environ.get("PRIORITY_PATHS", ""))
    s.add_argument("--workers", type=int, default=1, help="Parallel workers to launch")
    s.add_argument(
        "--worker",
        type=int,
        default=None,
        help="This worker index when already launched (internal)",
    )
    s.add_argument(
        "--detach",
        action="store_true",
        help="With --workers N, return immediately after launching",
    )
    add_model_flags(s)
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("export", help="Export media inventory as JSONL")
    s.add_argument("--dir", default=".")
    s.add_argument("-o", "--output", default=None)
    s.set_defaults(func=cmd_export)

    return p


def main(argv: Optional[list] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _set_state_dir(args.state_dir)
    core.STATE_DIR.mkdir(parents=True, exist_ok=True)
    return int(args.func(args) or 0)
