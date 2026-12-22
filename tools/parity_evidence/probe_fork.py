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
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any, Callable

FORK_VERSION = "af-01-probe-fork-v2"
REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ARCHIVE_REL = Path("python/tests/fixtures/frozen-baseline-98959a6.tar.gz")
FIXTURE_ARCHIVE_PATH = REPO_ROOT / FIXTURE_ARCHIVE_REL
FIXTURE_ARCHIVE_SHA256 = "b01e7bbdafa219dc57622971108769fe7a4bf1058555853a0fdb66976b8d9fad"
FIXTURE_ARCHIVE_BYTES = 1550908
FIXTURE_MEMBER_COUNT = 211
FIXTURE_BASELINE_HEAD = "98959a6f2682f71ee35c705dddbdfed29d3964b3"
FROZEN_LANE_REL = Path("docs/review/dsh-behavioral-parity-2026-12-16/probes/l1-install-cli-doctor")
FROZEN_SCRIPTS_REL = FROZEN_LANE_REL / "scripts"
FROZEN_HASHES = {
    "scenarios_a.py": "dfe5e7b173613e129ca4acfb2fc0219cd6a4c121146bc24e976be37b2ea39bc9",
    "l1_core.py": "7c06df04ba92ee8bf9aee1135d846522f24f1c3dfb406e34e50c3d90e5358ef3",
    "probe_l1.py": "6c1c4475f31348bc393abb1ab03698d703b6d8ea0e4776659d779a58f1115cb7",
}
PINNED_PYTHON = "/Users/mj/.pyenv/versions/3.14.6/bin/python3"
FIXTURE_HOST_VERSION = "not-observed-controlled-fixture"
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


# Executed in a fresh subprocess against an extracted baseline fixture. The
# original driver passes a controlled explicit forge=None to the byte-identical
# frozen probe_g58. It does not start the host or measure live timing.
ORIGINAL_DRIVER = r'''import json, sys, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import l1_core as core
import scenarios_a as a

WT = Path(sys.argv[1]).resolve()
CONTROLLED_SESSION_ID = "af01-controlled-explicit-absent-session"
report = {
    "ok": False,
    "mode": "original-frozen",
    "driver": "original",
    "controlledEvidence": True,
    "liveHostTimingMeasured": False,
    "frozenModuleInterpreter": sys.executable,
}
exit_code = 5
try:
    ctx = core.make_env("af01-controlled-absent")
    forge_path = Path(ctx["base"]) / "pact-home" / "pact-harness" / "forge-readiness.json"
    activation = {"sessionId": CONTROLLED_SESSION_ID, "source": "controlled-explicit-absent-input"}
    ev = {
        "ctx": ctx,
        "forge": None,
        "forgePath": forge_path,
        "activation": activation,
        "install": None,
        "host": None,
    }
    report.update({
        "forgePresent": False,
        "forgeInputWasNone": True,
        "activationPresent": True,
        "activationSource": activation["source"],
        "controlledSessionId": CONTROLLED_SESSION_ID,
        "forgePath": str(forge_path),
        "forgePathExists": forge_path.is_file(),
    })
    # Runtime-only portability binding: adapt the loaded frozen module's
    # hardcoded development-interpreter prerequisite to the actual controlled
    # interpreter for this scratch run. Frozen scenarios_a.py source bytes and
    # probe_g58 function code/behavior are unchanged; only this prerequisite
    # attribute is bound here, without rewriting or monkeypatching probe_g58.
    a.PINNED_PYTHON = sys.executable
    # Byte-identical frozen scenarios_a.py: inspect record_ok precedence by
    # calling probe_g58 unchanged. No host_evidence() or live install is run.
    a.probe_g58(ev)
    report.update({"unexpectedCompletion": True, "error": "frozen probe_g58 completed without raising"})
    exit_code = 5
except AttributeError as exc:
    report["observed_error"] = {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": traceback.format_exc(),
    }
    exit_code = 4
except Exception as exc:
    report["observed_error"] = {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": traceback.format_exc(),
    }
    report["unexpectedError"] = True
    exit_code = 5
finally:
    report["l1ScratchRoot"] = str(core.ROOT)
print(json.dumps(report, sort_keys=True))
sys.exit(exit_code)
'''

# Corrected retry: same controlled explicit forge=None and frozen l1_core.py
# bytes, but explicit absent normalization and the bounded readiness waiter.
CORRECTED_DRIVER = r'''import json, sys, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import l1_core as core
from probe_fork_helpers import (
    await_forge_readiness,
    normalized_forge_state,
    corrected_record_ok,
    READINESS_TIMEOUT_SECONDS,
    READINESS_POLL_SECONDS,
    FORK_VERSION,
)

WT = Path(sys.argv[1]).resolve()
CONTROLLED_SESSION_ID = "af01-controlled-explicit-absent-session"
report = {
    "ok": False,
    "mode": "corrected-fork",
    "driver": "corrected",
    "forkVersion": FORK_VERSION,
    "controlledEvidence": True,
    "liveHostTimingMeasured": False,
    "observed_error": None,
}
exit_code = 6
try:
    ctx = core.make_env("af01-controlled-absent")
    forge_path = Path(ctx["base"]) / "pact-home" / "pact-harness" / "forge-readiness.json"
    activation = {"sessionId": CONTROLLED_SESSION_ID, "source": "controlled-explicit-absent-input"}
    forge = None

    def read_record():
        if not forge_path.is_file():
            return None
        return json.loads(forge_path.read_text(encoding="utf-8"))

    readiness = await_forge_readiness(
        read_record,
        timeout_s=READINESS_TIMEOUT_SECONDS,
        poll_interval=READINESS_POLL_SECONDS,
    )
    normalized = normalized_forge_state(
        forge,
        readiness=readiness,
        activation=activation,
        ctx=ctx,
        root=core.ROOT,
    )
    safe_none_precedence = corrected_record_ok(None, activation=activation, ctx=ctx, root=core.ROOT)
    observed = {
        "forge_absent": normalized["forgeAbsent"],
        "typed_state": normalized["typedState"],
        "observedAt": normalized["observedAt"],
        "recordOk": normalized["recordOk"],
        "corrected_record_ok_none": safe_none_precedence,
        "forgePresent": forge is not None,
        "controlledInput": {
            "forge": "explicit Python None",
            "forgePath": str(forge_path),
            "forgePathExists": forge_path.is_file(),
            "sessionId": activation["sessionId"],
            "activationSource": activation["source"],
        },
        "readiness": readiness,
        "readinessTimeoutSeconds": READINESS_TIMEOUT_SECONDS,
        "readinessPollSeconds": READINESS_POLL_SECONDS,
        "liveHostTimingMeasured": False,
        "controlledEvidence": True,
        "no_unhandled_rejection": True,
    }
    timed_out_ms = readiness.get("timeoutMs")
    bounded = (
        readiness.get("status") == "timeout"
        and readiness.get("timedOut") is True
        and readiness.get("reason") == "forge-readiness-record-not-observed-within-bound"
        and timed_out_ms == round(READINESS_TIMEOUT_SECONDS * 1000)
        and readiness.get("attempts", 0) >= 2
        and isinstance(readiness.get("elapsedMs"), (int, float))
        and timed_out_ms <= readiness.get("elapsedMs", -1) <= timed_out_ms + 1000
    )
    predicates = {
        "noObservedError": report["observed_error"] is None,
        "explicitForgeAbsent": observed["forge_absent"] is True,
        "typedNotApplicable": observed["typed_state"].get("status") == "not_applicable",
        "typedReasonForgeServiceAbsent": observed["typed_state"].get("reason") == "forge-service-absent",
        "recordOkFalse": observed["recordOk"] is False and safe_none_precedence is False,
        "boundedWaitTypedTimeout": bounded,
        "controlledEvidenceDisclosed": observed["controlledEvidence"] is True,
        "liveHostTimingMeasuredFalse": observed["liveHostTimingMeasured"] is False,
    }
    all_ok = all(predicates.values())
    report.update({
        "ok": all_ok,
        "observed": observed,
        "comparison": {"result": "match" if all_ok else "divergence", "predicateResults": predicates},
        "forgePresent": False,
        "activationPresent": True,
        "observedAt": normalized["observedAt"],
    })
    exit_code = 0 if all_ok else 6
except Exception as exc:
    report["observed_error"] = {
        "type": type(exc).__name__,
        "message": str(exc),
        "traceback": traceback.format_exc(),
    }
    exit_code = 6
finally:
    report["l1ScratchRoot"] = str(core.ROOT)
print(json.dumps(report, sort_keys=True))
sys.exit(exit_code)
'''


def fixture_archive_path() -> Path:
    override = os.environ.get("PACT_AF01_FIXTURE_ARCHIVE")
    return Path(override).resolve() if override else FIXTURE_ARCHIVE_PATH


def load_fixture(archive: Path | None = None) -> tuple[dict[str, bytes], dict[str, Any]]:
    """Verify the committed baseline archive and read regular members in memory.

    Fails closed on missing/tampered archives, links or special tar members,
    absolute or parent-traversing names, duplicates, and pinned script hash
    mismatches. Nothing is extracted to the filesystem here.
    """
    path = Path(archive).resolve() if archive is not None else fixture_archive_path()
    if not path.is_file():
        raise RuntimeError(f"pinned baseline fixture archive missing: {path}")
    data = path.read_bytes()
    actual = sha256_bytes(data)
    if actual != FIXTURE_ARCHIVE_SHA256 or len(data) != FIXTURE_ARCHIVE_BYTES:
        raise RuntimeError(
            f"pinned baseline fixture mismatch: expected sha256 {FIXTURE_ARCHIVE_SHA256} / {FIXTURE_ARCHIVE_BYTES} bytes, "
            f"actual {actual} / {len(data)} bytes"
        )
    members: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    raise RuntimeError(f"fixture archive member is not a regular file: {member.name!r} type={member.type!r}")
                name = member.name
                posix = PurePosixPath(name)
                if (
                    not name
                    or name.startswith("/")
                    or "\\" in name
                    or any(part in ("", ".", "..") for part in posix.parts)
                    or posix.as_posix() != name
                ):
                    raise RuntimeError(f"unsafe fixture archive member name: {name!r}")
                if name in members:
                    raise RuntimeError(f"duplicate fixture archive member: {name}")
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise RuntimeError(f"fixture archive member unreadable: {name}")
                with extracted:
                    payload = extracted.read()
                if len(payload) != member.size:
                    raise RuntimeError(f"fixture archive member length mismatch: {name}")
                members[name] = payload
    except tarfile.TarError as exc:
        raise RuntimeError(f"pinned baseline fixture is not a valid gzip tar: {exc}") from exc
    if len(members) != FIXTURE_MEMBER_COUNT:
        raise RuntimeError(f"fixture member count mismatch: expected {FIXTURE_MEMBER_COUNT}, actual {len(members)}")
    for name, expected in FROZEN_HASHES.items():
        member_path = (FROZEN_SCRIPTS_REL / name).as_posix()
        if member_path not in members:
            raise RuntimeError(f"fixture missing frozen script member: {member_path}")
        member_sha = sha256_bytes(members[member_path])
        if member_sha != expected:
            raise RuntimeError(f"frozen input hash mismatch for {name}: expected {expected}, actual {member_sha}")
    try:
        logical = path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        logical = path.name
    info: dict[str, Any] = {
        "archivePath": logical,
        "absoluteArchivePath": str(path),
        "archiveSha256": actual,
        "archiveBytes": len(data),
        "archiveMemberCount": len(members),
        "uncompressedBytes": sum(len(v) for v in members.values()),
        "baselineCommit": FIXTURE_BASELINE_HEAD,
        "frozenScriptMemberPaths": {name: (FROZEN_SCRIPTS_REL / name).as_posix() for name in FROZEN_HASHES},
    }
    return members, info


def verify_frozen_inputs(fixture_archive: Path | None = None) -> dict[str, bytes]:
    """Return pinned frozen scripts read from the verified committed archive."""
    members, _info = load_fixture(fixture_archive)
    return {name: members[(FROZEN_SCRIPTS_REL / name).as_posix()] for name in FROZEN_HASHES}


def materialize_snapshot(root: Path, members: dict[str, bytes]) -> Path:
    """Write validated fixture members into a fresh scratch baseline snapshot."""
    snap = root / "baseline"
    snap.mkdir(parents=True)
    for name in sorted(members):
        destination = snap.joinpath(*PurePosixPath(name).parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(members[name])
    return snap


def _l1_baseline(members: dict[str, bytes], fixture: dict[str, Any]) -> dict[str, str]:
    hooks_manifest = members["vendor/pact-plugin/pact-plugin/hooks/hooks.json"]
    version_json = json.loads(members["harness/pact-pin.json"].decode("utf-8"))
    adapter_pkg = json.loads(members["adapters/dsh/package.json"].decode("utf-8"))
    # This is a controlled run over committed fixture bytes, not a live-host
    # observation.  Never borrow an ambient installed CLI version for its
    # baseline: an explicit unavailable marker is deterministic on every host
    # and does not misrepresent the installed host as part of the fixture.
    return {
        "worktree": f"committed-fixture://{fixture['archivePath']}",
        "head": FIXTURE_BASELINE_HEAD,
        "vendorCommit": "edfea49920a29789717c31c856e79e591fe76ab4",
        "pactVersion": str(version_json.get("pactVersion") or "4.9.5"),
        "hooksManifestSha256": sha256_bytes(hooks_manifest),
        "frameworkVersion": str(adapter_pkg.get("version") or "0.11.1"),
        "hostVersion": FIXTURE_HOST_VERSION,
    }


def _controlled_python() -> tuple[str, str]:
    """Select the controlled driver interpreter without claiming a live host.

    Prefer the pinned development interpreter only when that path exists
    (including a present-but-broken executable, which must fail rather than be
    silently replaced).  Otherwise use the interpreter already running this
    process.  The caller records both the actual path and observed version.
    """
    if Path(PINNED_PYTHON).is_file():
        return PINNED_PYTHON, "pinned-existing-path"
    executable = sys.executable
    if not executable:
        raise RuntimeError("no interpreter available for the controlled fixture driver")
    return str(Path(executable).resolve()), "current-sys-executable-fallback"


def _runtime_search_path(current_path: str | None = None) -> str:
    """Build a restricted PATH from existing runtime and host directories only.

    Include the selected interpreter's directory, a discoverable Node runtime
    directory, then existing entries from the caller's PATH and conventional
    system directories.  Relative entries and nonexistent directories (such as
    macOS-only locations on Linux) are never placed in the child environment.
    """
    inherited = os.environ.get("PATH", "") if current_path is None else current_path
    candidates: list[str] = []
    executable = sys.executable
    if executable:
        candidates.append(str(Path(executable).resolve().parent))
    if Path(PINNED_PYTHON).is_file():
        candidates.append(str(Path(PINNED_PYTHON).parent))
    node = shutil.which("node", path=inherited)
    if node:
        candidates.append(str(Path(node).resolve().parent))
    for entry in inherited.split(os.pathsep):
        if entry and os.path.isabs(entry):
            candidates.append(entry)
    candidates.extend(["/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    result: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if os.path.isdir(candidate) and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)
    return os.pathsep.join(result)


def _observe_interpreter(executable: str, selection: str, env: dict[str, str]) -> dict[str, Any]:
    """Record the interpreter that actually ran the controlled fixture driver."""
    version_proc = subprocess.run([executable, "--version"], env=env, capture_output=True, text=True, timeout=30)
    version_text = (version_proc.stdout + " " + version_proc.stderr).strip().split("\n")[0].strip()
    if version_proc.returncode != 0 or not version_text:
        raise RuntimeError(f"controlled interpreter version observation failed rc={version_proc.returncode}")
    return {"path": executable, "version": version_text, "selection": selection,
            "versionObservationExitCode": version_proc.returncode}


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


def _run_driver(mode: str, out_root: Path, frozen: dict[str, bytes], members: dict[str, bytes], fixture: dict[str, Any]) -> dict[str, Any]:
    if mode not in ("original", "corrected"):
        raise ValueError(f"unsupported driver mode: {mode}")
    scratch = Path(tempfile.mkdtemp(prefix=f"pact-af01-{mode}.", dir="/tmp"))
    report: dict[str, Any] = {}
    stdout = ""
    stderr = ""
    cmd: dict[str, Any] = {}
    started = time.monotonic()
    try:
        snapshot = materialize_snapshot(scratch, members)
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
            "PATH": _runtime_search_path(),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(scratch / "driver-home"),
            "TMPDIR": str(scratch / "driver-tmp"),
        }
        (scratch / "driver-home").mkdir()
        (scratch / "driver-tmp").mkdir()
        executable, selection = _controlled_python()
        runtime = _observe_interpreter(executable, selection, env)
        argv = [executable, str(driver), str(snapshot)]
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
            "fixtureArchive": fixture["archivePath"],
            "fixtureSha256": fixture["archiveSha256"],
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
        report["driverRuntime"] = runtime
        report["fixtureHostVersionObserved"] = False
        report["controlledEvidence"] = True
        report["liveHostTimingMeasured"] = False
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
            "PATH": _runtime_search_path(),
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
    from tools.parity_evidence.archive import archive_script
    from tools.parity_evidence.receipts import build_receipt, validate_receipt

    members, fixture = load_fixture()
    frozen = {name: members[(FROZEN_SCRIPTS_REL / name).as_posix()] for name in FROZEN_HASHES}
    baseline = _l1_baseline(members, fixture)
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
    controlled_evidence = {
        "controlledEvidence": True,
        "liveHostTimingMeasured": False,
        "input": "Controlled explicit forge=None passed to byte-identical frozen probe_g58; no live DSH host invocation and no measurement of installed-host readiness timing.",
        "hostVersion": {
            "value": FIXTURE_HOST_VERSION,
            "observation": "not-observed: controlled fixture generation invokes no installed host or dsh executable; this value is an explicit unavailable marker, not a claimed installed version.",
        },
        "fixture": fixture,
    }

    original_run = _run_driver("original", root, frozen, members, fixture)
    original = original_run["report"]
    controlled_evidence["driverRuntime"] = original.get("driverRuntime")
    original_raw_dir = root / "raw" / ORIGINAL_RECEIPT_ID
    _write_json(original_raw_dir / "report.json", original)
    if original.get("driverStderr"):
        (original_raw_dir / "stderr.txt").write_text(str(original["driverStderr"]), encoding="utf-8")
    original_error = original.get("observed_error")
    original_error_tb = str(original_error.get("traceback", "")) if isinstance(original_error, dict) else ""
    frozen_unchanged_original = (
        sha256_bytes(members[(FROZEN_SCRIPTS_REL / "scenarios_a.py").as_posix()]) == FROZEN_HASHES["scenarios_a.py"]
        and original.get("snapshot", {}).get("treeFiles", {}).get("scenarios_a.py") == FROZEN_HASHES["scenarios_a.py"]
    )
    original_predicates = {
        "attributeErrorObserved": isinstance(original_error, dict) and original_error.get("type") == "AttributeError",
        "noneTypeGetMessage": isinstance(original_error, dict) and original_error.get("type") == "AttributeError" and "NoneType" in str(original_error.get("message", "")) and "get" in str(original_error.get("message", "")),
        "tracebackLine313InProbeG58": "line 313" in original_error_tb and "in probe_g58" in original_error_tb,
        "controlledForgeNone": original.get("forgePresent") is False and original.get("forgeInputWasNone") is True and original.get("forgePathExists") is False,
        "activationPresent": original.get("activationPresent") is True,
        "controlledEvidenceDisclosed": original.get("controlledEvidence") is True,
        "liveHostTimingMeasuredFalse": original.get("liveHostTimingMeasured") is False,
        "fixtureArchiveHashPinned": fixture["archiveSha256"] == FIXTURE_ARCHIVE_SHA256 and fixture["archiveMemberCount"] == FIXTURE_MEMBER_COUNT,
        "frozenHashUnchanged": frozen_unchanged_original,
        "frozenModuleInterpreterMatchesDriverRuntime": (
            isinstance(original.get("frozenModuleInterpreter"), str)
            and original.get("frozenModuleInterpreter") == original.get("driverRuntime", {}).get("path")
            and original.get("frozenModuleInterpreter") == original.get("driverCommand", {}).get("argv", [None])[0]
        ),
    }
    original_pass = all(original_predicates.values()) and original.get("driverCommand", {}).get("exitCode") == 4
    original_expected = {
        "originalProbe": "byte-identical frozen scenarios_a.py probe_g58 called with controlled explicit forge=None",
        "frozenScenariosSha256": FROZEN_HASHES["scenarios_a.py"],
        "fixtureArchiveSha256": FIXTURE_ARCHIVE_SHA256,
        "controlledEvidence": True,
        "liveHostTimingMeasured": False,
        "frozenHashUnchanged": frozen_unchanged_original,
        "expectedOutcome": "observed_error.type == AttributeError at record_ok precedence line 313 when forge is None; no corrected behavior in original",
        "frozenRuntimeBinding": "Driver-only runtime binding of the loaded frozen module attribute PINNED_PYTHON to sys.executable adapts its hardcoded development-interpreter prerequisite so controlled explicit forge=None reaches the original scenarios_a.py:313 record_ok precedence. Frozen file bytes and the constant on disk are unchanged.",
    }
    original_observed = {
        "mode": "original-frozen",
        "controlledEvidence": controlled_evidence,
        "observed_error": original_error,
        "frozenModuleInterpreter": original.get("frozenModuleInterpreter"),
        "forgePresent": original.get("forgePresent"),
        "forgeInputWasNone": original.get("forgeInputWasNone"),
        "activationPresent": original.get("activationPresent"),
        "forgePathExists": original.get("forgePathExists"),
        "liveHostTimingMeasured": False,
        "frozenHashUnchanged": frozen_unchanged_original,
        "lineage": {"role": "original", "predecessor": None, "successorReceiptId": RETRY_RECEIPT_ID},
        "toolArchives": archived_inputs,
    }
    original_raw = [_raw_entry(p, root) for p in sorted(original_raw_dir.iterdir()) if p.is_file()]
    original_receipt = build_receipt(
        root,
        receipt_id=ORIGINAL_RECEIPT_ID,
        lane="AF01",
        rows=["AF-01", "ROADMAP-G58-forge-readiness"],
        scope_claims=[{
            "rowId": "AF-01",
            "aspect": "original frozen probe failure lineage",
            "statement": "The immutable frozen scenarios_a.py probe_g58 raises AttributeError on controlled explicit forge None at the precedence bug; original script bytes are archived unchanged and the failure is retained as predecessor evidence. Only the original driver binds the loaded frozen module attribute PINNED_PYTHON to its actual controlled interpreter at runtime. This is controlled explicit-absence input, not a live host timing measurement.",
        }],
        started_at=started_at,
        ended_at=utcnow(),
        baseline=baseline,
        environment={"mode": "fresh scratch extraction of committed baseline fixture; controlled explicit-absence input; child env whitelist", "cwd": str(Path.cwd()), "envWhitelist": sorted(os.environ.keys()), "liveStateTouched": False},
        inputs={"forkVersion": FORK_VERSION, "controlledEvidence": controlled_evidence, "fixture": fixture, "frozenHashes": FROZEN_HASHES, "toolArchives": archived_inputs, "snapshot": original.get("snapshot")},
        oracle={"description": "Byte-identical frozen l1_core.py + scenarios_a.py layers from the committed baseline fixture 98959a6, materialized into fresh scratch; frozen probe_g58 invoked with controlled forge=None (no live host invocation).", "command": " ".join(original_run["command"].get("argv", [])), "hookPaths": [f"fixture:{fixture['archivePath']}!/{fixture['frozenScriptMemberPaths']['scenarios_a.py']}"]},
        commands=_commands_from_report(original),
        expected=original_expected,
        observed={**original_observed, "environment": {"cwd": str(Path.cwd()), "envKeys": sorted(os.environ.keys())}},
        comparison={"result": "match" if original_pass else "divergence", "summary": "Original immutable probe raised AttributeError: 'NoneType' object has no attribute 'get' at scenarios_a.py:313 on controlled explicit forge None." if original_pass else "Original probe did not produce the expected AttributeError lineage observation for the controlled input.", "predicateResults": original_predicates},
        raw_artifacts=original_raw,
        controls={"positive": [{"name": "frozen-original-executed-from-pinned-fixture", "passed": bool(original) and original_predicates["frozenHashUnchanged"], "evidence": "raw/EV-AF01-ORIGINAL/report.json"}], "negative": [{"name": "original-must-fail-with-AttributeError-at-line-313", "passed": original_predicates["attributeErrorObserved"] and original_predicates["tracebackLine313InProbeG58"], "observed": original_error.get("type") if isinstance(original_error, dict) else None}]},
        state_diff={"frozenWorktreeModified": False, "fixtureArchiveModified": False, "scratchRemoved": True, "writes": ["receipts/EV-AF01-ORIGINAL.json", "raw/EV-AF01-ORIGINAL/", "archive/scripts/"]},
        sanitization={"credentialsPresent": False, "redactions": [], "liveStateTouched": False},
        script=script_record,
        replay_command="python3 -m tools.parity_evidence.cli probe-fork --out docs/review/dsh-parity-remediation-2026-12-17/evidence",
        limitations=[
            "Controlled explicit-absence evidence: forge=None is supplied deliberately to the byte-identical frozen probe_g58. No live DSH host, install, forge service or readiness timing is measured here.",
            "The baseline fixture is a pinned, committed 98959a6 snapshot independent of A15 runtime changes and external read-only worktrees; baseline doctor and source-scan outputs are supplementary to the scored AttributeError lineage.",
            "The original failure is intentionally retained in predecessor evidence, never repaired in frozen bytes.",
            "Driver-only runtime portability binding: before invoking probe_g58, the original driver assigns the loaded frozen module attribute PINNED_PYTHON to sys.executable, the actual controlled interpreter. This adapts the frozen module's hardcoded development-interpreter prerequisite so controlled forge=None reaches the original record_ok precedence at scenarios_a.py:313; frozen scenarios_a.py bytes and the constant on disk are unchanged.",
        ],
        supersedes=None,
    )
    original_file = root / "receipts" / f"{ORIGINAL_RECEIPT_ID}.json"
    original_sha = sha256_file(original_file)

    retry_run = _run_driver("corrected", root, frozen, members, fixture)
    retry = retry_run["report"]
    retry_raw_dir = root / "raw" / RETRY_RECEIPT_ID
    retry_observed_raw = retry.get("observed") if isinstance(retry.get("observed"), dict) else {}
    readiness = retry_observed_raw.get("readiness") if isinstance(retry_observed_raw.get("readiness"), dict) else {}
    retry_error = retry.get("observed_error")
    retry_driver_predicates = retry.get("comparison", {}).get("predicateResults", {}) if isinstance(retry.get("comparison"), dict) else {}
    frozen_unchanged_retry = (
        sha256_bytes(members[(FROZEN_SCRIPTS_REL / "scenarios_a.py").as_posix()]) == FROZEN_HASHES["scenarios_a.py"]
        and retry.get("snapshot", {}).get("treeFiles", {}).get("scenarios_a.py") == FROZEN_HASHES["scenarios_a.py"]
    )
    retry_predicates = {
        "noObservedError": retry_error is None,
        "explicitForgeAbsent": retry_observed_raw.get("forge_absent") is True,
        "typedNotApplicable": isinstance(retry_observed_raw.get("typed_state"), dict) and retry_observed_raw.get("typed_state", {}).get("status") == "not_applicable",
        "typedReasonForgeServiceAbsent": isinstance(retry_observed_raw.get("typed_state"), dict) and retry_observed_raw.get("typed_state", {}).get("reason") == "forge-service-absent",
        "recordOkFalse": retry_observed_raw.get("recordOk") is False and retry_observed_raw.get("corrected_record_ok_none") is False,
        "boundedWaitTypedTimeout": readiness.get("status") == "timeout" and readiness.get("timedOut") is True and readiness.get("reason") == "forge-readiness-record-not-observed-within-bound",
        "readinessTimedOutWithinBound": readiness.get("timeoutMs") == round(READINESS_TIMEOUT_SECONDS * 1000) and isinstance(readiness.get("elapsedMs"), (int, float)) and round(READINESS_TIMEOUT_SECONDS * 1000) <= readiness.get("elapsedMs", -1) <= round(READINESS_TIMEOUT_SECONDS * 1000) + 1000 and readiness.get("attempts", 0) >= 2,
        "driverPredicatesAllTrue": bool(retry_driver_predicates) and all(v is True for v in retry_driver_predicates.values()),
        "controlledEvidenceDisclosed": retry.get("controlledEvidence") is True and retry_observed_raw.get("controlledEvidence") is True,
        "liveHostTimingMeasuredFalse": retry.get("liveHostTimingMeasured") is False and retry_observed_raw.get("liveHostTimingMeasured") is False,
        "fixtureArchiveHashPinned": fixture["archiveSha256"] == FIXTURE_ARCHIVE_SHA256,
        "frozenHashUnchanged": frozen_unchanged_retry,
    }
    retry_pass = (
        retry.get("ok") is True
        and retry.get("driverCommand", {}).get("exitCode") == 0
        and retry.get("comparison", {}).get("result") == "match"
        and all(retry_predicates.values())
    )
    retry_expected = {
        "mode": "corrected versioned fork",
        "forkVersion": FORK_VERSION,
        "controlledEvidence": True,
        "liveHostTimingMeasured": False,
        "fixtureArchiveSha256": FIXTURE_ARCHIVE_SHA256,
        "expectedOutcome": "No observed_error; forge_absent is explicitly True; typed_state.status not_applicable and reason forge-service-absent; recordOk False; bounded readiness wait on controlled missing record path returns typed timeout.",
    }
    lineage = {
        "forkVersion": FORK_VERSION,
        "predecessorReceiptId": ORIGINAL_RECEIPT_ID,
        "predecessorReceiptRelativePath": f"receipts/{ORIGINAL_RECEIPT_ID}.json",
        "predecessorReceiptSha256": original_sha,
        "successorReceiptId": RETRY_RECEIPT_ID,
        "originalErrorType": original_error.get("type") if isinstance(original_error, dict) else None,
        "correctedExplicitAbsent": retry_observed_raw.get("forge_absent") is True,
        "frozenScenariosSha256": FROZEN_HASHES["scenarios_a.py"],
        "fixtureArchiveSha256": fixture["archiveSha256"],
        "controlledEvidence": True,
    }
    _write_json(retry_raw_dir / "lineage.json", lineage)
    if retry.get("driverStderr"):
        (retry_raw_dir / "stderr.txt").write_text(str(retry["driverStderr"]), encoding="utf-8")
    retry_observed = {
        **retry_observed_raw,
        "mode": "corrected-fork",
        "forkVersion": FORK_VERSION,
        "observed_error": retry_error,
        "controlledEvidence": controlled_evidence,
        "liveHostTimingMeasured": False,
        "lineage": lineage,
        "toolArchives": archived_inputs,
        "frozenHashUnchanged": frozen_unchanged_retry,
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
            "statement": "Corrected fork preserves frozen bytes, waits boundedly for readiness, and reports controlled forge None as explicit forge_absent typed not-applicable state with corrected parenthesized record_ok precedence and no unhandled rejection. Controlled evidence only; no live installed-host timing is claimed.",
        }],
        started_at=started_at,
        ended_at=utcnow(),
        baseline=baseline,
        environment={"mode": "fresh scratch extraction of committed baseline fixture; controlled explicit-absence input; child env whitelist", "cwd": str(Path.cwd()), "envWhitelist": sorted(os.environ.keys()), "liveStateTouched": False},
        inputs={"forkVersion": FORK_VERSION, "controlledEvidence": controlled_evidence, "fixture": fixture, "frozenHashes": FROZEN_HASHES, "toolArchives": archived_inputs, "predecessorReceiptId": ORIGINAL_RECEIPT_ID, "predecessorReceiptSha256": original_sha, "snapshot": retry.get("snapshot")},
        oracle={"description": "Corrected versioned fork helper in fresh scratch with frozen l1_core.py + scenarios_a.py bytes from the committed fixture preserved; controlled forge=None explicit normalization with a bounded readiness waiter; no live host invocation.", "command": " ".join(retry_run["command"].get("argv", [])), "hookPaths": [f"fixture:{fixture['archivePath']}!/{fixture['frozenScriptMemberPaths']['scenarios_a.py']}"]},
        commands=_commands_from_report(retry),
        expected=retry_expected,
        observed={**retry_observed, "environment": {"cwd": str(Path.cwd()), "envKeys": sorted(os.environ.keys())}},
        comparison={"result": "match" if retry_pass else "divergence", "summary": "Corrected fork returned explicit forge_absent typed not_applicable observation and typed timeout after bounded wait on controlled explicit forge=None; no exception or unhandled rejection." if retry_pass else "Corrected fork did not return the expected explicit absent typed observation on the controlled input.", "predicateResults": retry_predicates},
        raw_artifacts=retry_raw,
        controls={"positive": [{"name": "corrected-explicit-absent", "passed": retry_pass, "evidence": "raw/EV-AF01-RETRY/report.json"}, {"name": "bounded-readiness-wait-typed-timeout", "passed": readiness.get("status") == "timeout" and readiness.get("timedOut") is True, "observed": {"status": readiness.get("status"), "timeoutMs": readiness.get("timeoutMs"), "elapsedMs": readiness.get("elapsedMs")}}], "negative": [{"name": "no-AttributeError-on-controlled-None", "passed": retry_error is None, "observed": retry_error}]},
        state_diff={"frozenWorktreeModified": False, "fixtureArchiveModified": False, "scratchRemoved": True, "writes": ["receipts/EV-AF01-RETRY.json", "raw/EV-AF01-RETRY/", "archive/scripts/"]},
        sanitization={"credentialsPresent": False, "redactions": [], "liveStateTouched": False},
        script=script_record,
        replay_command="python3 -m tools.parity_evidence.cli probe-fork --out docs/review/dsh-parity-remediation-2026-12-17/evidence",
        limitations=[
            "Controlled explicit-absence evidence: the input forge=None and an absent readiness record path are deliberate. This receipt does not claim live DSH host invocation, installed-host readiness timing, or A15 runtime behavior.",
            "The corrected fork keeps frozen l1_core.py and scenarios_a.py bytes unchanged in fresh scratch; only its separate versioned helpers supply the explicit None branch, parenthesized record_ok validation, and bounded readiness waiter.",
            "Readiness returned typed timeout because the controlled record path stays absent; independently, the explicit forge=None branch yields typed_state not_applicable / forge-service-absent with recordOk False and no exception.",
        ],
        supersedes=ORIGINAL_RECEIPT_ID,
    )
    errors = validate_receipt(original_receipt, root) + validate_receipt(retry_receipt, root)
    if errors:
        raise RuntimeError(f"AF-01 receipt validation failed: {errors}")
    return {"root": str(root), "receipts": [original_receipt, retry_receipt], "original": original_receipt, "retry": retry_receipt}


if __name__ == "__main__":
    print(json.dumps({"error": "use python3 -m tools.parity_evidence.cli probe-fork --out <evidence-root>"}, sort_keys=True))
    raise SystemExit(2)
