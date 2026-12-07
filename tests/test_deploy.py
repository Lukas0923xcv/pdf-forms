"""The installer and the systemd unit: syntax and agreement on paths.

A full run of the installer needs root and systemd. It is not part of the
test suite.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import pytest

from helpers import ROOT

INSTALLER = ROOT / "deploy" / "install.sh"
UNIT = ROOT / "deploy" / "pdf-forms.service"


def _constants() -> dict[str, str]:
    """Simple NAME=value assignments at the top of the installer, expanded."""
    values: dict[str, str] = {}
    for line in INSTALLER.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Z_]+)=(\S+)$", line)
        if m and "$(" not in m.group(2):
            values[m.group(1)] = re.sub(r"\$([A-Z_]+)", lambda v: values[v.group(1)], m.group(2))
    return values


def test_installer_is_executable_and_parses():
    assert os.access(INSTALLER, os.X_OK)
    result = subprocess.run(["bash", "-n", str(INSTALLER)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_installer_passes_shellcheck():
    if not shutil.which("shellcheck"):
        pytest.skip("shellcheck is not installed")
    result = subprocess.run(["shellcheck", str(INSTALLER)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_unit_and_installer_agree_on_paths():
    paths = _constants()
    unit = UNIT.read_text(encoding="utf-8")
    assert f"User={paths['APP_USER']}" in unit
    assert f"WorkingDirectory={paths['APP_DIR']}" in unit
    assert f"ExecStart={paths['VENV']}/bin/python -m pdf_forms serve --config {paths['CONFIG']}" in unit
    assert f"Environment=TMPDIR={paths['WORK_DIR']}" in unit
    assert paths["UNIT"].endswith("/" + UNIT.name)


def test_unit_avoids_mount_namespaces():
    # These options keep the service from starting in an unprivileged LXC
    # container without nesting.
    active = [line.split("=")[0] for line in UNIT.read_text(encoding="utf-8").splitlines()
              if line and not line.startswith(("#", "["))]
    for option in ("ProtectSystem", "ProtectHome", "PrivateTmp", "PrivateDevices", "ReadWritePaths",
                   "ReadOnlyPaths", "StateDirectory", "ProtectKernelTunables", "ProtectControlGroups",
                   "PrivateUsers", "PrivateMounts", "TemporaryFileSystem", "BindPaths"):
        assert option not in active, option
