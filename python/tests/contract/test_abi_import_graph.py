"""W-ABI-4: the ABI core is structurally independent of any platform adapter.

engine.py, contract/ and runtime/ must not import a concrete adapter module;
engine.py may use only the composition seam (adapters.registry) and the ABI
interface (adapters.base), and only inside functions. The spec-only host and
Kimi adapter may import the ABI interface but never another concrete adapter.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "pact_harness"


def _antigravity_adapter_paths() -> list[Path]:
    return sorted(
        path
        for path in (PACKAGE / "adapters").glob("*antigravity*.py")
        if path.is_file()
    )


def _antigravity_adapter_modules() -> set[str]:
    return {f"pact_harness.adapters.{path.stem}" for path in _antigravity_adapter_paths()}


CONCRETE_ADAPTERS = {
    "pact_harness.adapters.dsh",
    "pact_harness.adapters.claude_code",
    "pact_harness.adapters.kimi_code",
    "pact_harness.adapters.portable",
} | _antigravity_adapter_modules()


def module_name(path: Path) -> str:
    relative = path.relative_to(PACKAGE.parent).with_suffix("")
    parts = list(relative.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def imports_of(path: Path) -> list[tuple[str, bool]]:
    """(absolute module, is_module_level) for every import in one file.

    is_module_level is true only when the import's direct parent is the module
    body; an import inside a function or a conditional is not module level.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    try:
        package = module_name(path)
    except ValueError:
        package = None
    in_package = path.is_relative_to(PACKAGE)
    anchor = None
    if package is not None:
        anchor = package if path.name == "__init__.py" else package.rsplit(".", 1)[0]
    found: list[tuple[str, bool]] = []

    def resolve(node: ast.ImportFrom) -> str:
        if not node.level:
            return node.module or ""
        assert anchor is not None and in_package, f"relative import in {path}"
        base = anchor.split(".")
        if node.level > 1:
            base = base[: -(node.level - 1)]
        if node.module:
            base = base + node.module.split(".")
        return ".".join(base)

    def walk(node: ast.AST) -> None:
        top = isinstance(node, ast.Module)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Import):
                for alias in child.names:
                    found.append((alias.name, top))
            elif isinstance(child, ast.ImportFrom):
                found.append((resolve(child), top))
            walk(child)

    walk(tree)
    return found


def files_under(directory: Path) -> list[Path]:
    return sorted(path for path in directory.rglob("*.py") if "__pycache__" not in path.parts)


def test_contract_and_runtime_import_no_platform_adapter_module() -> None:
    # The design invariant is: the ABI core is adapter-free. The one exception
    # is the composition seam -- runtime/warm.py resolves the configured adapter
    # through adapters.registry inside a function -- and even that may never
    # import a concrete platform adapter. Module-level adapter imports are
    # forbidden everywhere in the core.
    allowed_lazy = {
        "pact_harness.adapters.base",
        "pact_harness.adapters.registry",
    }
    for directory in (PACKAGE / "contract", PACKAGE / "runtime"):
        for path in files_under(directory):
            for target, level in imports_of(path):
                if not target.startswith("pact_harness.adapters"):
                    continue
                assert not level, f"{path} imports {target} at module level"
                assert target in allowed_lazy, f"{path} imports a concrete adapter: {target}"


def test_engine_imports_only_the_composition_seam_and_the_interface() -> None:
    imports = imports_of(PACKAGE / "engine.py")
    module_level = {target for target, level in imports if level}
    assert not any(target.startswith("pact_harness.adapters") for target in module_level), (
        "engine.py must not import an adapter module at module level"
    )
    allowed_lazy = {
        "pact_harness.adapters.base",
        "pact_harness.adapters.registry",
    }
    for target, level in imports:
        if target.startswith("pact_harness.adapters"):
            assert not level, f"engine.py imports {target} at module level"
            assert target in allowed_lazy, f"engine.py imports a concrete adapter: {target}"
        assert target not in CONCRETE_ADAPTERS, f"engine.py imports {target}"


def test_spec_only_host_never_imports_a_shipped_adapter() -> None:
    host = Path(__file__).resolve().parent / "spec_only_host.py"
    for target, _level in imports_of(host):
        assert target not in CONCRETE_ADAPTERS, (
            f"the spec-only host imports {target}; it must be written from the spec"
        )
        if target.startswith("pact_harness.adapters."):
            assert target == "pact_harness.adapters.base", (
                f"the spec-only host imports {target}; only the ABI interface is allowed"
            )


def test_antigravity_adapter_imports_no_other_concrete_adapter() -> None:
    ag_paths = _antigravity_adapter_paths()
    assert len(ag_paths) >= 2
    ag_modules = _antigravity_adapter_modules()
    assert {
        "pact_harness.adapters.antigravity",
        "pact_harness.adapters.antigravity_bridge",
    } <= ag_modules
    other_adapters = CONCRETE_ADAPTERS - ag_modules
    for module_path in ag_paths:
        for target, _level in imports_of(module_path):
            assert target not in other_adapters and not any(
                target.startswith(other + ".") for other in other_adapters
            ), (
                f"adapters/{module_path.name} imports {target}; "
                "it must implement the ABI independently"
            )


def test_kimi_adapter_never_imports_another_concrete_adapter() -> None:
    path = PACKAGE / "adapters" / "kimi_code.py"
    for target, _level in imports_of(path):
        assert target not in CONCRETE_ADAPTERS - {"pact_harness.adapters.kimi_code"}
        if target.startswith("pact_harness.adapters."):
            assert target == "pact_harness.adapters.base"


def test_importing_the_abi_core_loads_no_concrete_adapter() -> None:
    # A fresh interpreter is the honest check: this pytest process imports the
    # DSH/Claude adapters for the equivalence witness, which would mask it.
    concrete_repr = repr(sorted(CONCRETE_ADAPTERS))
    script = (
        "import sys;"
        "import pact_harness.engine, pact_harness.contract, pact_harness.runtime.abi;"
        "import pact_harness.adapters.base;"
        "import spec_only_host;"
        "spec_only_host.SpecOnlyAdapter();"
        f"forbidden = set({concrete_repr});"
        "bad = [m for m in sys.modules if m in forbidden or m.startswith('pact_harness.adapters._antigravity')];"
        "assert not bad, bad;"
        "print('ABI_CORE_CLEAN')"
    )
    env = dict(os.environ)
    src = str(PACKAGE.parent)
    tests_contract = str(Path(__file__).resolve().parent)
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (src, tests_contract, env.get("PYTHONPATH", "")) if part
    )
    env.pop("CLAUDE_CONFIG_DIR", None)
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "ABI_CORE_CLEAN" in result.stdout
