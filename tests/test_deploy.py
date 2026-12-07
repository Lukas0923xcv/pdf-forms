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
SANDBOX = ROOT / "deploy" / "pdf-forms-sandbox.conf"
MOUNT_OPTIONS = ("ProtectSystem", "ProtectHome", "PrivateTmp", "PrivateDevices", "ReadWritePaths",
                 "ReadOnlyPaths", "StateDirectory", "ProtectKernelTunables", "ProtectControlGroups",
                 "PrivateUsers", "PrivateMounts", "TemporaryFileSystem", "BindPaths")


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
    assert "TMPDIR" not in "".join(l for l in unit.splitlines() if not l.startswith("#"))
    assert paths["UNIT"].endswith("/" + UNIT.name)


def test_unit_avoids_mount_namespaces():
    # These options keep the service from starting in an unprivileged LXC
    # container without nesting.
    active = [line.split("=")[0] for line in UNIT.read_text(encoding="utf-8").splitlines()
              if line and not line.startswith(("#", "["))]
    for option in MOUNT_OPTIONS:
        assert option not in active, option


def _options(path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith(("#", "[")):
            name, value = line.split("=", 1)
            found.setdefault(name, []).append(value)
    return found


def test_unit_limits_and_hardening():
    options = _options(UNIT)
    for name, value in (("NoNewPrivileges", "yes"), ("CapabilityBoundingSet", ""), ("KillMode", "control-group"),
                        ("RestrictNamespaces", "user net"), ("UMask", "0077")):
        assert options.get(name) == [value], name
    for name in ("MemoryMax", "TasksMax", "CPUQuota"):
        assert name in options, name
    assert "root" not in options["User"][0]


def test_sandbox_dropin_is_installed_only_after_a_probe():
    options = _options(SANDBOX)
    assert options["PrivateTmp"] == ["yes"] and options["ProtectSystem"] == ["strict"]
    assert options["ReadWritePaths"] == ["@WORK_DIR@"]
    installer = INSTALLER.read_text(encoding="utf-8")
    assert "deploy/pdf-forms-sandbox.conf" in installer and "10-sandbox.conf" in installer
    probe = installer.index("systemd-run --quiet --wait --collect -p PrivateTmp=yes")
    assert probe < installer.index('>"$DROPIN_DIR/10-sandbox.conf"')


def test_installer_records_the_revision_for_the_source_archive():
    installer = INSTALLER.read_text(encoding="utf-8")
    assert 'rev-parse HEAD' in installer and '"$NEW/REVISION"' in installer
    from pdf_forms import web
    assert "REVISION" in web.SOURCE_ITEMS


def test_nftables_rules_parse():
    rules = ROOT / "deploy" / "pdf-forms.nft"
    text = rules.read_text(encoding="utf-8")
    assert 'meta skuid "pdf-forms" ct state established,related accept' in text
    if not shutil.which("nft"):
        pytest.skip("nft is not installed")
    result = subprocess.run(["nft", "-c", "-f", str(rules)], capture_output=True, text=True)
    if "Operation not permitted" in result.stderr or "user" in result.stderr.lower():
        pytest.skip("nft cannot check here: " + result.stderr.strip()[:80])
    assert result.returncode == 0, result.stderr
