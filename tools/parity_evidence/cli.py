#!/usr/bin/env python3
"""Shared CLI for fresh DSH parity evidence, provenance and dispositions."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import archive, dispositions, receipts


def _emit(data: dict) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True))


def _shared_root(out: str) -> tuple[Path, Path]:
    requested = Path(out).resolve()
    # The two boundary commands receive their own named output directory on the
    # documented command line, while their receipts belong to the shared root.
    root = requested.parent if requested.name in {"af-01-probe", "boundaries"} else requested
    return requested, root


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tools.parity_evidence.cli", description="Fresh DSH parity evidence producer and independent audit CLI")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="execute fresh arms and emit receipts, archive, manifest and audit")
    g.add_argument("--out", required=True)
    g.add_argument("--force", action="store_true", help="replace only this generator's own receipts before regeneration")
    g.add_argument("--worktree", default=None)

    a = sub.add_parser("audit", help="independently audit receipt schema, hashes, environment bindings and archive")
    a.add_argument("--root", default=None)
    a.add_argument("--out", default=None, help="optional JSON report destination")
    a.add_argument("--require-pass", action="store_true")

    ar = sub.add_parser("archive", help="verify retained executed script bytes and receipt bindings")
    ar.add_argument("--verify", nargs="?", const="__DEFAULT__", default=None, metavar="ROOT")
    ar.add_argument("--root", default=None)
    ar.add_argument("root_pos", nargs="?", default=None)

    d = sub.add_parser("dispositions", help="derive A27 findings strictly from frozen artifacts")
    d.add_argument("--out", required=True)
    d.add_argument("--frozen-report", default=None)

    from .verify_closure import REPORT_HELP
    v = sub.add_parser("verify-closure", help="read-only A31 verification of closure report, final-code binding, archive and frozen evidence",
                       formatter_class=argparse.RawDescriptionHelpFormatter, epilog=REPORT_HELP)
    v.add_argument("--evidence", required=True)
    v.add_argument("--report", required=True)
    v.add_argument("--out", default=None, help="optional JSON verification result destination")
    v.add_argument("--worktree", default=None)
    v.add_argument("--frozen-root", default=None)

    pf = sub.add_parser("probe-fork", help="run the fresh F-01 probe-fork witness")
    pf.add_argument("--out", required=True)
    pf.add_argument("--timeout-s", type=float, default=None)

    b = sub.add_parser("boundaries", help="run the fresh A24/A28 boundary witnesses")
    b.add_argument("--out", required=True)
    b.add_argument("--worktree", default=None)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        try:
            result = receipts.generate_evidence(Path(args.out), worktree=Path(args.worktree) if args.worktree else receipts.ROOT, force=args.force)
        except (FileExistsError, ValueError, RuntimeError, AssertionError, OSError, subprocess_error_types()) as exc:
            _emit({"ok": False, "command": "generate", "errorType": type(exc).__name__, "error": str(exc)})
            return 2
        _emit({"ok": result["summary"]["audit_pass"] and result["summary"]["errorCount"] == 0, "command": "generate", **result})
        return 0 if result["summary"]["audit_pass"] and result["summary"]["errorCount"] == 0 else 1

    if args.command == "audit":
        root = Path(args.root).resolve() if args.root else (receipts.ROOT / receipts.NEW_NAMESPACE).resolve()
        # Additive boundary/probe receipts may arrive after generation. Refresh only
        # the manifest's hashed inventory fields before the read-only schema audit.
        if (root / "manifest.json").is_file() and (root / "receipts").is_dir():
            receipts.refresh_manifest_inventory(root)
        result = receipts.audit_receipts(root)
        if args.out:
            receipts._atomic_json(Path(args.out).resolve(), result)
        _emit(result)
        if args.require_pass and not result["pass"]:
            return 1
        return 0

    if args.command == "archive":
        root_value = None
        if args.verify is not None and args.verify != "__DEFAULT__":
            root_value = args.verify
        elif args.root:
            root_value = args.root
        elif args.root_pos:
            root_value = args.root_pos
        root = Path(root_value).resolve() if root_value else (receipts.ROOT / receipts.NEW_NAMESPACE).resolve()
        result = archive.verify_archive(root)
        _emit(result)
        return 0 if result.get("archive_verify") is True else 1

    if args.command == "dispositions":
        frozen_report = Path(args.frozen_report).resolve() if args.frozen_report else None
        try:
            result = dispositions.build_dispositions(frozen_report)
        except (dispositions.DispositionInputError, OSError, ValueError, KeyError) as exc:
            _emit({"ok": False, "command": "dispositions", "errorType": type(exc).__name__, "error": str(exc)})
            return 2
        out = Path(args.out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(out)
        summary = result.get("summary") or {}
        _emit({"ok": bool(summary.get("allClosed")) and bool(summary.get("allVerifiedNotADefect")), "out": str(out),
               "verdict_dependency_count": result.get("verdict_dependency_count"), "summary": summary,
               "closedFindingIds": [f.get("id") for f in result.get("findings", [])]})
        return 0

    if args.command == "verify-closure":
        from . import verify_closure
        try:
            result = verify_closure.verify_closure(Path(args.evidence), Path(args.report),
                                                    worktree=Path(args.worktree) if args.worktree else None,
                                                    frozen_root=Path(args.frozen_root) if args.frozen_root else None)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            _emit({"ok": False, "pass": False, "command": "verify-closure", "errorType": type(exc).__name__, "error": str(exc)})
            return 2
        if args.out:
            receipts._atomic_json(Path(args.out).resolve(), result)
        _emit(result)
        return 0 if result.get("pass") is True else 1

    if args.command == "probe-fork":
        requested, root = _shared_root(args.out)
        # Lazy: boundary-proof owns these modules; imports are resolved only on dispatch.
        from . import probe_fork
        root.mkdir(parents=True, exist_ok=True)
        kw = {} if args.timeout_s is None else {"timeout_s": args.timeout_s}
        result = probe_fork.run_probe_fork(root, **kw)
        _emit(result if isinstance(result, dict) else {"result": result, "root": str(root), "requestedOut": str(requested)})
        return 0 if not isinstance(result, dict) or result.get("pass", True) is not False else 1

    if args.command == "boundaries":
        requested, root = _shared_root(args.out)
        # Lazy: boundary-proof owns these modules; imports are resolved only on dispatch.
        from . import boundaries
        root.mkdir(parents=True, exist_ok=True)
        kw = {} if args.worktree is None else {"worktree": Path(args.worktree).resolve()}
        result = boundaries.run_boundaries(root, **kw)
        _emit(result if isinstance(result, dict) else {"result": result, "root": str(root), "requestedOut": str(requested)})
        return 0 if not isinstance(result, dict) or result.get("pass", True) is not False else 1

    return 2


def subprocess_error_types():
    import subprocess
    return subprocess.SubprocessError


if __name__ == "__main__":
    raise SystemExit(main())
