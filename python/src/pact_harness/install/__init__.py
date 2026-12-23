"""Installers that put PACT into a host platform."""

from __future__ import annotations

from .antigravity import (
    AntigravityInstallError,
    AntigravityInstallResult,
    AntigravityUninstallResult,
    install_antigravity,
    resolve_antigravity_home,
    resolve_plugin_target,
    uninstall_antigravity,
)
from .dsh import (
    InstallResult,
    UninstallResult,
    install_dsh,
    resolve_adapter_dir,
    resolve_dsh_cli,
    resolve_dsh_home,
    uninstall_dsh,
)

__all__ = [
    "AntigravityInstallError",
    "AntigravityInstallResult",
    "AntigravityUninstallResult",
    "InstallResult",
    "UninstallResult",
    "install_antigravity",
    "install_dsh",
    "resolve_adapter_dir",
    "resolve_antigravity_home",
    "resolve_dsh_cli",
    "resolve_dsh_home",
    "resolve_plugin_target",
    "uninstall_antigravity",
    "uninstall_dsh",
]
