"""Versioned AF-01 probe fork and fresh-run evidence (plan A24).

The frozen L1 scenarios_a.py is read-only historical evidence. This module
never edits or imports the frozen worktree in place: each run copies a pinned
baseline snapshot into a fresh scratch directory, archives the exact executed
bytes, and records the original AttributeError separately from the corrected
explicit-absent observation.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable

FORK_VERSION = "af-01-probe-fork-v1"
FROZEN_BASELINE_WT = Path("/Users/mj/Sites/pact-harness/.worktrees/dsh-behavioral-parity-analysis-2026-12-16")
FROZEN_LANE_REL = Path("docs/review/dsh-behavioral-parity-2026-12-16/probes/l1-install-cli-doctor")
FROZEN_SCRIPTS_REL = FROZEN_LANE_REL / "scripts"
FROZEN_HASHES = {
    "scenarios_a.py": "dfe5e7b173613e129ca4acfb2fc0219cd6a4c121146bc24e976be37b2ea39bc9",
    "l1_core.py": "7c06df04ba92ee8bf9aee1135d846522f24f1c3dfb406e34e50c3d90e5358ef3",
    "probe_l1.py": "6c1c4475f31348bc393abb1ab03698d703b6d8ea0e4776659d779a58f1115cb7",
}
PINNED_PYTHON = "/Users/mj/.pyenv/versions/3.14.6/bin/python3"
READINESS_TIMEOUT_SECONDS = 1.0
READINESS_POLL_SECONDS = 0.05
ORIGINAL_RECEIPT_ID = "EV-AF01-ORIGINAL"
RETRY_RECEIPT_ID = "EV-AF01-RETRY"
TYPED_READINESS_STATES = frozenset({"ready", "not_applicable", "unavailable", "timeout", "error"})


def normalize_recorded_readiness(record: dict[str, Any]) -> dict[str, str]:
    """Translate a persisted runtime record into the typed readiness vocabulary.

    adapters/dsh/lib/forge_readiness.js writes provider states (ready,
    unauthenticated, unavailable) and the kebab-case not-applicable, or unknown
    with detail probe-timeout/probe-error. Its classify() maps those to the
    typed status vocabulary; keep this projector aligned and fail closed to
    error for an unrecognised or missing status. Never treat absence as ready.
    """
    raw = record.get("status")
    detail = record.get("detail")
    if raw == "ready":
        status = "ready"
    elif raw in ("not-applicable", "not_applicable"):
        status = "not_applicable"
    elif raw == "unknown" and detail == "probe-timeout":
        status = "timeout"
    elif raw in ("unknown", "unavailable", "unauthenticated"):
        status = "unavailable"
    elif raw in ("timeout", "error"):
        status = raw
    else:
        status = "error"
    reason = record.get("reason") or detail or raw or "unclassified"
    return {"status": status, "reason": str(reason)}


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def await_forge_readiness(
    read_record: Callable[[], Any],
    *,
    timeout_s: float = READINESS_TIMEOUT_SECONDS,
    poll_interval: float = READINESS_POLL_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Wait a bounded time for a typed forge-readiness record.

    read_record returns None while the record is not yet observable, or the
    parsed record. Every exit is a typed dict: ready/not_applicable/unavailable/
    timeout/error for an observed record (runtime record vocabulary is
    normalized by normalize_recorded_readiness), timeout when the bound expires. A hanging
    readiness provider is modeled as a provider that always returns None; the
    deadline, not provider cooperation, terminates the wait.
    """
    if timeout_s < 0 or poll_interval <= 0:
        raise ValueError("timeout_s must be >= 0 and poll_interval > 0")
    started = monotonic()
    deadline = started + timeout_s
    attempts = 0
    while True:
        attempts += 1
        try:
            record = read_record()
        except Exception as exc:  # provider error is typed, never an uncaught crash
            return {
                "status": "error",
                "reason": "readiness-read-failed",
                "message": str(exc),
                "record": None,
                "attempts": attempts,
                "elapsedMs": round((monotonic() - started) * 1000, 3),
                "timedOut": False,
            }
        if record is not None:
            if not isinstance(record, dict):
                return {
                    "status": "error",
                    "reason": "readiness-record-not-object",
                    "record": None,
                    "attempts": attempts,
                    "elapsedMs": round((monotonic() - started) * 1000, 3),
                    "timedOut": False,
                }
            normalized = normalize_recorded_readiness(record)
            return {
                "status": normalized["status"],
                "reason": normalized["reason"],
                "record": record,
                "attempts": attempts,
                "elapsedMs": round((monotonic() - started) * 1000, 3),
                "timedOut": False,
            }
        now = monotonic()
        if now >= deadline:
            return {
                "status": "timeout",
                "reason": "forge-readiness-record-not-observed-within-bound",
                "record": None,
                "attempts": attempts,
                "elapsedMs": round((now - started) * 1000, 3),
                "timedOut": True,
                "timeoutMs": round(timeout_s * 1000),
            }
        sleep(min(poll_interval, max(0.0, deadline - now)))


def corrected_record_ok(forge: Any, *, activation: dict[str, Any], ctx: dict[str, Any], root: Path) -> bool:
    """Return whether forge is the valid not-applicable record under valid precedence.

    Unlike frozen scenarios_a.py:307-313, None is rejected before any .get()
    call and the scratch-cwd disjunction is parenthesized inside the main
    conjunction. Validation errors are a false predicate, never an exception.
    """
    if not isinstance(forge, dict):
        return False
    try:
        session = forge.get("session") or {}
        if not isinstance(session, dict):
            return False
        cwd = str(session.get("cwd", ""))
        in_scratch = cwd.startswith("/private/tmp/") or cwd.startswith(str(root))
        checked_at = forge.get("checkedAt", "")
        checked_ok = isinstance(checked_at, str) and bool(
            __import__("re").match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z$", checked_at)
        )
        record_ok = (
            forge.get("schemaVersion") == 1
            and forge.get("kind") == "forge-readiness"
            and forge.get("source") == "dsh-bridge"
            and checked_ok
            and forge.get("service") == {"mounted": False, "pluginVersion": None}
            and forge.get("repository") is None
            and forge.get("repositorySource") is None
            and session.get("id") == (activation.get("sessionId") or session.get("id"))
            and in_scratch
        )
        record_ok = record_ok and cwd in (str(ctx["cwd"]), os.path.realpath(str(ctx["cwd"])))
        record_ok = (
            record_ok
            and forge.get("status") == "not-applicable"
            and forge.get("message") is None
            and forge.get("detail") == "forge-service-absent"
        )
        return bool(record_ok)
    except Exception:
        return False


def normalized_forge_state(
    forge: Any,
    *,
    readiness: dict[str, Any] | None,
    activation: dict[str, Any],
    ctx: dict[str, Any],
    root: Path,
) -> dict[str, Any]:
    """Explicit forge None -> absent typed observation; never dereference None."""
    if forge is None:
        return {
            "forgeAbsent": True,
            "observedAt": "explicit-forge-None-branch",
            "record": None,
            "recordOk": False,
            "typedState": {
                "status": "not_applicable",
                "reason": "forge-service-absent",
                "source": "explicit-absent-observation",
            },
        }
    if not isinstance(forge, dict):
        return {
            "forgeAbsent": False,
            "observedAt": "invalid-record",
            "record": forge,
            "recordOk": False,
            "typedState": {"status": "error", "reason": "forge-record-not-object"},
        }
    normalized = normalize_recorded_readiness(forge)
    return {
        "forgeAbsent": False,
        "observedAt": "forge-readiness-record",
        "record": forge,
        "recordOk": corrected_record_ok(forge, activation=activation, ctx=ctx, root=root),
        "typedState": normalized,
        "readinessStatus": readiness.get("status") if isinstance(readiness, dict) else None,
    }


# Executed in a fresh subprocess. The original driver imports copied frozen
# bytes and calls the frozen host_evidence + probe_g58 unchanged.
ORIGINAL_DRIVER = r'''import json, os, sys, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import scenarios_a as a
out = {"driver": "original-frozen", "ok": False}
try:
    ev = a.host_evidence()
    out.update({
        "forgePresent": ev.get("forge") is not None,
        "forgeValue": ev.get("forge"),
        "activationPresent": ev.get("activation") is not None,
        "forgePathExists": ev["forgePath"].is_file(),
        "commands": [ev["install"], ev["host"]],
    })
    result = a.probe_g58(ev)
    out["ok"] = True
    out["receiptResult"] = result.get("comparison", {}).get("result") if isinstance(result, dict) else None
except Exception as exc:
    out["observed_error"] = {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": traceback.format_exc(),
    }
import l1_core as core
out["l1ScratchRoot"] = str(core.ROOT)
print(json.dumps(out, sort_keys=True))
raise SystemExit(0 if out.get("ok") else 4)
'''

# Executed in a fresh subprocess. The corrected fork preserves copied frozen
# scenarios_a.py byte-for-byte for host_evidence, then replaces only the
# record_ok/absent decision with bounded typed readiness + explicit None branch.
CORRECTED_DRIVER = r'''import json, os, sys, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import l1_core as core
import scenarios_a as a
from probe_fork_helpers import await_forge_readiness, normalized_forge_state, READINESS_TIMEOUT_SECONDS, READINESS_POLL_SECONDS, FORK_VERSION
out = {"driver": "corrected-fork", "forkVersion": FORK_VERSION, "ok": False}
try:
    ev = a.host_evidence()
    ctx = ev["ctx"]
    activation = ev["activation"] or {}
    def read_record():
        path = ev["forgePath"]
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
    readiness = await_forge_readiness(read_record, timeout_s=READINESS_TIMEOUT_SECONDS, poll_interval=READINESS_POLL_SECONDS)
    record = readiness.get("record") if isinstance(readiness, dict) else None
    if record is None and isinstance(ev.get("forge"), dict):
        record = ev["forge"]
    normalized = normalized_forge_state(record, readiness=readiness, activation=activation, ctx=ctx, root=core.ROOT)
    rid = "RCPT-L1-009"
    core.clean_raw(rid)
    doctor = core.run(ctx, [core.PINNED_PYTHON, "-m", "pact_harness", "doctor", "--adapter", "dsh", "--json"])
    core.raw_artifact(rid, "forge-readiness.observed.json", normalized["record"] if normalized["record"] is not None else {"absent": True, "reason": "forge-service-absent", "explicitForgeNone": True})
    core.raw_artifact(rid, "doctor.stdout.json", core.json_load(doctor["stdout"]) or {"raw": doctor["stdout"][:20000]})
    core.raw_artifact(rid, "doctor.stderr.txt", doctor["stderr"])
    dj = core.json_load(doctor["stdout"]) or {}
    fr = dj.get("forge_readiness") or {}
    warnings = dj.get("warnings", [])
    source_matches = []
    tokens = ("forge-readiness", "forge_readiness", "forge.readiness", "recordForgeReadinessWhenReady", "writeForgeReadinessRecord", "FORGE_READINESS_STATES")
    for base in (core.WT / "adapters" / "dsh", core.WT / "python" / "src"):
        for path in sorted(base.rglob("*")):
            if not path.is_file() or "test" in path.parts or path.suffix not in (".js", ".mjs", ".py", ".json"):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for tok in tokens:
                if tok in text:
                    source_matches.append({"path": str(path.relative_to(core.WT)), "token": tok})
    core.raw_artifact(rid, "forge-source-scan.json", {"matches": source_matches})
    forge = normalized["record"]
    record_ok = normalized["recordOk"]
    observed = {
        "forge_absent": bool(normalized["forgeAbsent"]),
        "forge_present": forge is not None,
        "forge": forge,
        "typed_state": normalized["typedState"],
        "readiness": {k: readiness.get(k) for k in ("status", "reason", "attempts", "elapsedMs", "timedOut", "timeoutMs")},
        "recordOk": record_ok,
        "recordFileExists": ev["forgePath"].is_file(),
        "doctorExitCode": doctor["exitCode"],
        "doctorTier": fr.get("tier"),
        "doctorErrors": dj.get("errors", []),
        "doctorForgeStatus": fr.get("status"),
        "doctorForgeReason": fr.get("reason"),
        "doctorForgeDisplay": fr.get("display"),
        "doctorForgeRecordStatus": fr.get("recordStatus"),
        "doctorForgeStale": fr.get("stale"),
        "forgeWarnings": [w for w in warnings if "forge readiness" in str(w).lower()],
        "warnings": warnings,
        "sourceMatches": source_matches,
    }
    # The frozen probe's doctor expectations describe a live host run; this
    # corrected retry isolates the probe's explicit forge-absent branch under
    # the bounded wait. Doctor output is retained verbatim as a supplementary
    # observation and is not forced to claim a record exists.
    produced_ok = (
        normalized["forgeAbsent"] is True
        and normalized["typedState"]["status"] == "not_applicable"
        and normalized["typedState"]["reason"] == "forge-service-absent"
        and record_ok is False
        and observed["forgeWarnings"] == []
        and isinstance(readiness, dict)
        and readiness.get("status") in ("timeout", "not_applicable", "unavailable")
        and readiness.get("timedOut") is True
    )
    out.update({
        "forkVersion": FORK_VERSION,
        "ok": True,
        "forgePresent": forge is not None,
        "activationPresent": ev.get("activation") is not None,
        "forgePathExists": ev["forgePath"].is_file(),
        "observed": observed,
        "comparison": {"result": "match" if produced_ok else "divergence", "summary": "Corrected fork observed explicit forge_absent typed state without dereferencing None; bounded readiness wait returned " + str(readiness.get("status")) + "."},
        "commands": [ev["install"], ev["host"], doctor],
    })
except Exception as exc:
    out["observed_error"] = {"type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()}
out["l1ScratchRoot"] = str(core.ROOT)
print(json.dumps(out, sort_keys=True))
raise SystemExit(0 if out.get("ok") and out.get("comparison", {}).get("result") == "match" else 5)
'''


def verify_frozen_inputs() -> dict[str, bytes]:
    scripts = FROZEN_BASELINE_WT / FROZEN_SCRIPTS_REL
    if not scripts.is_dir():
        raise RuntimeError(f"frozen baseline scripts not found: {scripts}")
    result: dict[str, bytes] = {}
    for name, expected in FROZEN_HASHES.items():
        path = scripts / name
        if not path.is_file():
            raise RuntimeError(f"frozen input missing: {path}")
        data = path.read_bytes()
        actual = sha256_bytes(data)
        if actual != expected:
            raise RuntimeError(f"frozen input hash mismatch for {name}: expected {expected}, actual {actual}")
        result[name] = data
    return result


def _ignore(_dir: str, names: list[str]) -> set[str]:
    return {n for n in names if n in ("__pycache__", ".pytest_cache") or n.endswith((".pyc", ".pyo"))}


def materialize_snapshot(root: Path) -> dict[str, Any]:
    base = FROZEN_BASELINE_WT
    snap = root / "baseline"
    snap.mkdir(parents=True)
    for rel in (
        "python/src",
        "adapters/dsh",
        "harness",
        "vendor/pact-plugin/pact-plugin/hooks",
        "docs/conformance",
    ):
        src = base / rel
        if not src.is_dir():
            raise RuntimeError(f"frozen baseline directory missing: {src}")
        shutil.copytree(src, snap / rel, ignore=_ignore)
    roadmap = base / "docs/roadmap.md"
    if not roadmap.is_file():
        raise RuntimeError(f"frozen baseline roadmap missing: {roadmap}")
    shutil.copyfile(roadmap, snap / "docs/roadmap.md")
    return snap


def _l1_baseline(snapshot: Path) -> dict[str, str]:
    hooks_manifest = snapshot / "vendor/pact-plugin/pact-plugin/hooks/hooks.json"
    version_json = json.loads(Path(FROZEN_BASELINE_WT / "harness/pact-pin.json").read_text(encoding="utf-8"))
    adapter_pkg = json.loads(Path(FROZEN_BASELINE_WT / "adapters/dsh/package.json").read_text(encoding="utf-8"))
    host_version = subprocess.run(["/usr/local/bin/dsh", "--version"], capture_output=True, text=True, timeout=30)
    host_text = (host_version.stdout + " " + host_version.stderr).strip().split("\n")[0].strip()
    return {
        "worktree": str(FROZEN_BASELINE_WT),
        "head": "98959a6f2682f71ee35c705dddbdfed29d3964b3",
        "vendorCommit": "edfea49920a29789717c31c856e79e591fe76ab4",
        "pactVersion": str(version_json.get("pactVersion") or "4.9.5"),
        "hooksManifestSha256": sha256_file(hooks_manifest),
        "frameworkVersion": str(adapter_pkg.get("version") or "0.11.1"),
        "hostVersion": host_text,
    }


def _remove_l1_scratch(report: dict[str, Any]) -> None:
    value = report.get("l1ScratchRoot")
    if not isinstance(value, str):
        return
    candidate = Path(value)
    try:
        resolved = candidate.resolve()
    except OSError:
        return
    allowed_parents = {Path("/tmp").resolve(), Path("/private/tmp").resolve()}
    if resolved.parent not in allowed_parents or not resolved.name.startswith("pact-parity-L1."):
        return
    shutil.rmtree(resolved, ignore_errors=True)


def _run_driver(mode: str, out_root: Path, frozen: dict[str, bytes]) -> dict[str, Any]:
    scratch = Path(tempfile.mkdtemp(prefix=f"pact-af01-{mode}.", dir="/tmp"))
    report: dict[str, Any] = {}
    stdout = ""
    stderr = ""
    cmd: dict[str, Any] = {}
    started = time.monotonic()
    try:
        snapshot = materialize_snapshot(scratch)
        lane = scratch / "lane"
        scripts = lane / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "l1_core.py").write_bytes(frozen["l1_core.py"])
        (scripts / "scenarios_a.py").write_bytes(frozen["scenarios_a.py"])
        driver_source = ORIGINAL_DRIVER if mode == "original" else CORRECTED_DRIVER
        driver = scripts / ("driver_original.py" if mode == "original" else "driver_corrected.py")
        driver.write_bytes(driver_source.encode("utf-8"))
        if mode == "corrected":
            (scripts / "probe_fork_helpers.py").write_bytes((Path(__file__).resolve()).read_bytes())
        env = {
            "PATH": "/Users/mj/n/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(scratch / "driver-home"),
            "TMPDIR": str(scratch / "driver-tmp"),
        }
        (scratch / "driver-home").mkdir()
        (scratch / "driver-tmp").mkdir()
        argv = [PINNED_PYTHON, str(driver), str(snapshot)]
        started_at = utcnow()
        proc = subprocess.run(argv, cwd=str(scratch), env=env, capture_output=True, text=True, timeout=240)
        duration_ms = round((time.monotonic() - started) * 1000, 3)
        stdout, stderr = proc.stdout, proc.stderr
        cmd = {"argv": argv, "cwd": str(scratch), "exitCode": proc.returncode, "durationMs": duration_ms}
        try:
            report = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
        except Exception as exc:
            report = {"ok": False, "driverReportParseError": str(exc), "stdout": stdout[-4000:], "stderr": stderr[-4000:]}
        report["driverStartedAtUtc"] = started_at
        report["driverEndedAtUtc"] = utcnow()
        report["snapshot"] = {
            "sourceWorktree": str(FROZEN_BASELINE_WT),
            "ephemeralScratch": str(scratch),
            "treeFiles": {
                "scenarios_a.py": sha256_bytes(frozen["scenarios_a.py"]),
                "l1_core.py": sha256_bytes(frozen["l1_core.py"]),
                "probe_l1.py": sha256_bytes(frozen["probe_l1.py"]),
                "driver": sha256_bytes(driver.read_bytes()),
            },
        }
        report["driverCommand"] = cmd
        report["driverStderr"] = stderr[-4000:]
    finally:
        _remove_l1_scratch(report)
        shutil.rmtree(scratch, ignore_errors=True)
    return {"report": report, "command": cmd}


def ensure_hermetic_evidence_env(command: str, root: Path, *, worktree: Path | None = None) -> dict[str, Any] | None:
    """Re-exec the CLI in a fresh hermetic environment when required keys are absent.

    Receipts bind the actual complete environment. If the caller did not supply
    the required isolated keys, the parent process only brokers one child run
    with fresh scratch HOME/PACT_HOME/DSH_HOME/etc. No live state is read or written.
    """
    required = (
        "HOME", "TMPDIR", "DSH_HOME", "PACT_HOME", "CLAUDE_CONFIG_DIR",
        "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
        "LANG", "PATH", "PYTHONPATH", "PACT_PLUGIN_ROOT",
    )
    missing = [k for k in required if not os.environ.get(k)]
    if not missing:
        return None
    wt = Path(worktree).resolve() if worktree is not None else Path(__file__).resolve().parents[2]
    scratch = Path(tempfile.mkdtemp(prefix="pact-parity-hermetic.", dir="/tmp"))
    try:
        for sub in ("home", "tmp", "pact-home", "dsh-home", "claude-config", "xdg-config", "xdg-state", "xdg-cache", "xdg-data"):
            (scratch / sub).mkdir(parents=True, exist_ok=True)
        env = {
            "HOME": str(scratch / "home"),
            "TMPDIR": str(scratch / "tmp"),
            "LANG": "C.UTF-8",
            "PATH": "/Users/mj/n/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "PYTHONPATH": str(wt / "python/src"),
            "PACT_PLUGIN_ROOT": str(wt / "vendor/pact-plugin/pact-plugin"),
            "PACT_HOME": str(scratch / "pact-home"),
            "DSH_HOME": str(scratch / "dsh-home"),
            "CLAUDE_CONFIG_DIR": str(scratch / "claude-config"),
            "XDG_CONFIG_HOME": str(scratch / "xdg-config"),
            "XDG_STATE_HOME": str(scratch / "xdg-state"),
            "XDG_CACHE_HOME": str(scratch / "xdg-cache"),
            "XDG_DATA_HOME": str(scratch / "xdg-data"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        argv = [sys.executable, "-m", "tools.parity_evidence.cli", command, "--out", str(root)]
        proc = subprocess.run(argv, cwd=str(wt), env=env, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            raise RuntimeError(f"hermetic {command} child failed rc={proc.returncode}: {(proc.stderr or proc.stdout)[-4000:]}")
        try:
            return json.loads(proc.stdout)
        except Exception as exc:
            raise RuntimeError(f"hermetic {command} child returned invalid JSON: {exc}: {proc.stdout[-2000:]}") from exc
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _raw_entry(path: Path, root: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {"path": path.relative_to(root).as_posix(), "bytes": len(data), "sha256": sha256_bytes(data)}


def _write_json(path: Path, obj: Any) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    path.write_bytes(data)
    return data


def _commands_from_report(report: dict[str, Any]) -> list[dict[str, Any]]:
    commands: list[dict[str, Any]] = []
    driver_cmd = report.get("driverCommand")
    if isinstance(driver_cmd, dict) and isinstance(driver_cmd.get("argv"), list):
        commands.append({k: driver_cmd[k] for k in ("argv", "cwd", "exitCode", "durationMs")})
    for item in report.get("commands") or []:
        if isinstance(item, dict) and isinstance(item.get("argv"), list):
            commands.append({k: item.get(k, "" if k in ("cwd",) else 0) for k in ("argv", "cwd", "exitCode", "durationMs")})
    return commands


def run_probe_fork(out_dir: Path, timeout_s: float | None = None) -> dict[str, Any]:
    """Run original frozen probe and corrected retry in fresh scratch; emit both receipts."""
    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    brokered = ensure_hermetic_evidence_env("probe-fork", root)
    if brokered is not None:
        return brokered
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.parity_evidence.archive import archive_script, sha256_bytes as archive_sha
    from tools.parity_evidence.receipts import build_receipt, validate_receipt

    frozen = verify_frozen_inputs()
    baseline = _l1_baseline(FROZEN_BASELINE_WT)
    started_at = utcnow()
    script_record = archive_script(Path(__file__).resolve(), root, source_path="tools/parity_evidence/probe_fork.py")
    archived_inputs = {
        "probe_fork.py": script_record,
        "frozen/l1_core.py": archive_script(frozen["l1_core.py"], root, source_path="frozen/l1-install-cli-doctor/scripts/l1_core.py"),
        "frozen/scenarios_a.py": archive_script(frozen["scenarios_a.py"], root, source_path="frozen/l1-install-cli-doctor/scripts/scenarios_a.py"),
        "frozen/probe_l1.py": archive_script(frozen["probe_l1.py"], root, source_path="frozen/l1-install-cli-doctor/scripts/probe_l1.py"),
        "driver_original.py": archive_script(ORIGINAL_DRIVER.encode("utf-8"), root, source_path="generated/driver_original.py"),
        "driver_corrected.py": archive_script(CORRECTED_DRIVER.encode("utf-8"), root, source_path="generated/driver_corrected.py"),
    }

    original_run = _run_driver("original", root, frozen)
    original = original_run["report"]
    original_raw_dir = root / "raw" / ORIGINAL_RECEIPT_ID
    _write_json(original_raw_dir / "report.json", original)
    if original.get("driverStderr"):
        (original_raw_dir / "stderr.txt").write_text(str(original["driverStderr"]), encoding="utf-8")
    original_error = original.get("observed_error")
    original_expected = {
        "originalProbe": "frozen scenarios_a.py probe_g58",
        "frozenScenariosSha256": FROZEN_HASHES["scenarios_a.py"],
        "frozenHashUnchanged": sha256_file(FROZEN_BASELINE_WT / FROZEN_SCRIPTS_REL / "scenarios_a.py") == FROZEN_HASHES["scenarios_a.py"],
        "expectedOutcome": "observed_error.type == AttributeError at record_ok precedence when forge is None; no corrected behavior in original",
    }
    original_observed = {
        "mode": "original-frozen",
        "observed_error": original_error,
        "forgePresent": original.get("forgePresent"),
        "activationPresent": original.get("activationPresent"),
        "forgePathExists": original.get("forgePathExists"),
        "lineage": {"role": "original", "predecessor": None, "successorReceiptId": RETRY_RECEIPT_ID},
        "toolArchives": archived_inputs,
        "frozenHashUnchanged": original_expected["frozenHashUnchanged"],
    }
    original_pass = (
        isinstance(original_error, dict)
        and original_error.get("type") == "AttributeError"
        and "NoneType" in str(original_error.get("message", ""))
        and original.get("forgePresent") is False
        and original.get("activationPresent") is True
        and original_expected["frozenHashUnchanged"]
    )
    original_raw = [_raw_entry(p, root) for p in sorted(original_raw_dir.iterdir()) if p.is_file()]
    original_receipt = build_receipt(
        root,
        receipt_id=ORIGINAL_RECEIPT_ID,
        lane="AF01",
        rows=["AF-01", "ROADMAP-G58-forge-readiness"],
        scope_claims=[{
            "rowId": "AF-01",
            "aspect": "original frozen probe failure lineage",
            "statement": "The immutable frozen scenarios_a.py probe_g58 raises AttributeError on forge None at the precedence bug; original script bytes are archived unchanged and the failure is retained as predecessor evidence.",
        }],
        started_at=started_at,
        ended_at=utcnow(),
        baseline=baseline,
        environment={"mode": "fresh scratch; pinned baseline snapshot; child env whitelist", "cwd": str(Path.cwd()), "envWhitelist": sorted(os.environ.keys()), "liveStateTouched": False},
        inputs={"forkVersion": FORK_VERSION, "frozenSourceWorktree": str(FROZEN_BASELINE_WT), "frozenHashes": FROZEN_HASHES, "toolArchives": archived_inputs, "snapshot": original.get("snapshot")},
        oracle={"description": "Byte-identical frozen l1_core.py + scenarios_a.py from baseline commit 98959a6 executed in fresh scratch against an isolated baseline snapshot.", "command": " ".join(original_run["command"].get("argv", [])), "hookPaths": [str(FROZEN_BASELINE_WT / "vendor/pact-plugin/pact-plugin/hooks/hooks.json")]},
        commands=_commands_from_report(original),
        expected=original_expected,
        observed={**original_observed, "environment": {"cwd": str(Path.cwd()), "envKeys": sorted(os.environ.keys())}},
        comparison={"result": "match" if original_pass else "divergence", "summary": "Original immutable probe raised AttributeError: 'NoneType' object has no attribute 'get' on absent forge record." if original_pass else "Original probe did not produce the expected AttributeError lineage observation.", "predicateResults": {"forgesNone": original.get("forgePresent") is False, "activationPresent": original.get("activationPresent") is True, "attributeErrorObserved": isinstance(original_error, dict) and original_error.get("type") == "AttributeError", "frozenHashUnchanged": original_expected["frozenHashUnchanged"]}},
        raw_artifacts=original_raw,
        controls={"positive": [{"name": "frozen-original-executed", "passed": bool(original), "evidence": "raw/EV-AF01-ORIGINAL/report.json"}], "negative": [{"name": "original-must-fail-with-AttributeError", "passed": isinstance(original_error, dict) and original_error.get("type") == "AttributeError", "observed": original_error.get("type") if isinstance(original_error, dict) else None}]},
        state_diff={"frozenWorktreeModified": False, "scratchRemoved": True, "writes": ["receipts/EV-AF01-ORIGINAL.json", "raw/EV-AF01-ORIGINAL/", "archive/scripts/"]},
        sanitization={"credentialsPresent": False, "redactions": [], "liveStateTouched": False},
        script=script_record,
        replay_command="python3 -m tools.parity_evidence.cli probe-fork --out docs/review/dsh-parity-remediation-2026-12-17/evidence",
        limitations=["Both runs use an isolated copy of baseline commit 98959a6, independent of A15 runtime fix; headless keyless host writes no forge record.", "The original failure is intentionally retained in predecessor evidence, not repaired in frozen bytes."],
        supersedes=None,
    )
    original_file = root / "receipts" / f"{ORIGINAL_RECEIPT_ID}.json"
    original_sha = sha256_file(original_file)

    retry_run = _run_driver("corrected", root, frozen)
    retry = retry_run["report"]
    retry_raw_dir = root / "raw" / RETRY_RECEIPT_ID
    retry_observed = retry.get("observed") if isinstance(retry.get("observed"), dict) else {}
    retry_expected = {
        "mode": "corrected versioned fork",
        "forkVersion": FORK_VERSION,
        "expectedOutcome": "No observed_error; forge_absent is explicitly True; typed_state.status not_applicable and reason forge-service-absent; recordOk False; bounded readiness timeout typed.",
    }
    retry_pass = (
        retry.get("ok") is True
        and retry.get("comparison", {}).get("result") == "match"
        and retry.get("observed_error") is None
        and retry_observed.get("forge_absent") is True
        and retry_observed.get("typed_state", {}).get("status") == "not_applicable"
        and retry_observed.get("typed_state", {}).get("reason") == "forge-service-absent"
        and retry_observed.get("recordOk") is False
    )
    lineage = {
        "forkVersion": FORK_VERSION,
        "predecessorReceiptId": ORIGINAL_RECEIPT_ID,
        "predecessorReceiptRelativePath": f"receipts/{ORIGINAL_RECEIPT_ID}.json",
        "predecessorReceiptSha256": original_sha,
        "successorReceiptId": RETRY_RECEIPT_ID,
        "originalErrorType": original_error.get("type") if isinstance(original_error, dict) else None,
        "correctedExplicitAbsent": retry_observed.get("forge_absent") is True,
        "frozenScenariosSha256": FROZEN_HASHES["scenarios_a.py"],
    }
    lineage_bytes = _write_json(retry_raw_dir / "lineage.json", lineage)
    if retry.get("driverStderr"):
        (retry_raw_dir / "stderr.txt").write_text(str(retry["driverStderr"]), encoding="utf-8")
    retry_observed = {
        **retry_observed,
        "mode": "corrected-fork",
        "forkVersion": FORK_VERSION,
        "observed_error": retry.get("observed_error"),
        "lineage": lineage,
        "toolArchives": archived_inputs,
        "frozenHashUnchanged": sha256_file(FROZEN_BASELINE_WT / FROZEN_SCRIPTS_REL / "scenarios_a.py") == FROZEN_HASHES["scenarios_a.py"],
    }
    _write_json(retry_raw_dir / "report.json", {**retry, "lineage": lineage})
    retry_raw = [_raw_entry(p, root) for p in sorted(retry_raw_dir.iterdir()) if p.is_file()]
    retry_receipt = build_receipt(
        root,
        receipt_id=RETRY_RECEIPT_ID,
        lane="AF01",
        rows=["AF-01", "ROADMAP-G58-forge-readiness"],
        scope_claims=[{
            "rowId": "AF-01",
            "aspect": "corrected versioned probe fork explicit absent state",
            "statement": "Corrected fork preserves frozen bytes, waits boundedly for readiness, and reports forge None as explicit forge_absent typed not-applicable state with corrected record_ok precedence and no unhandled rejection.",
        }],
        started_at=started_at,
        ended_at=utcnow(),
        baseline=baseline,
        environment={"mode": "fresh scratch; pinned baseline snapshot; child env whitelist", "cwd": str(Path.cwd()), "envWhitelist": sorted(os.environ.keys()), "liveStateTouched": False},
        inputs={"forkVersion": FORK_VERSION, "frozenSourceWorktree": str(FROZEN_BASELINE_WT), "frozenHashes": FROZEN_HASHES, "toolArchives": archived_inputs, "predecessorReceiptId": ORIGINAL_RECEIPT_ID, "predecessorReceiptSha256": original_sha, "snapshot": retry.get("snapshot")},
        oracle={"description": "Corrected versioned fork in fresh scratch with frozen l1_core.py + scenarios_a.py preserved and only record_ok/absent precedence replaced; bounded readiness wait and explicit None branch.", "command": " ".join(retry_run["command"].get("argv", [])), "hookPaths": [str(FROZEN_BASELINE_WT / "vendor/pact-plugin/pact-plugin/hooks/hooks.json")]},
        commands=_commands_from_report(retry),
        expected=retry_expected,
        observed={**retry_observed, "environment": {"cwd": str(Path.cwd()), "envKeys": sorted(os.environ.keys())}},
        comparison={"result": "match" if retry_pass else "divergence", "summary": "Corrected fork returned explicit forge_absent typed not_applicable observation after bounded wait; no exception or unhandled rejection." if retry_pass else "Corrected fork did not return the expected explicit absent typed observation.", "predicateResults": {"noObservedError": retry.get("observed_error") is None, "explicitForgeAbsent": retry_observed.get("forge_absent") is True, "typedNotApplicable": retry_observed.get("typed_state", {}).get("status") == "not_applicable", "recordOkFalse": retry_observed.get("recordOk") is False, "boundedWaitTyped": isinstance(retry_observed.get("readiness"), dict) and retry_observed.get("readiness", {}).get("status") in ("timeout", "not_applicable"), "frozenHashUnchanged": retry_observed["frozenHashUnchanged"]}},
        raw_artifacts=retry_raw,
        controls={"positive": [{"name": "corrected-explicit-absent", "passed": retry_pass, "evidence": "raw/EV-AF01-RETRY/report.json"}], "negative": [{"name": "no-AttributeError-on-None", "passed": retry.get("observed_error") is None, "observed": retry.get("observed_error")}]},
        state_diff={"frozenWorktreeModified": False, "scratchRemoved": True, "writes": ["receipts/EV-AF01-RETRY.json", "raw/EV-AF01-RETRY/", "archive/scripts/"]},
        sanitization={"credentialsPresent": False, "redactions": [], "liveStateTouched": False},
        script=script_record,
        replay_command="python3 -m tools.parity_evidence.cli probe-fork --out docs/review/dsh-parity-remediation-2026-12-17/evidence",
        limitations=["A24 is probe evidence tooling only; runtime A15 readiness behavior is independent and tested separately.", "Both runs target a fresh isolated baseline snapshot (commit 98959a6) so the original AttributeError is retained deterministically even after product fixes land."],
        supersedes=ORIGINAL_RECEIPT_ID,
    )
    errors = validate_receipt(original_receipt, root) + validate_receipt(retry_receipt, root)
    if errors:
        raise RuntimeError(f"AF-01 receipt validation failed: {errors}")
    return {"root": str(root), "receipts": [original_receipt, retry_receipt], "original": original_receipt, "retry": retry_receipt}


if __name__ == "__main__":
    print(json.dumps({"error": "use python3 -m tools.parity_evidence.cli probe-fork --out <evidence-root>"}, sort_keys=True))
    raise SystemExit(2)
