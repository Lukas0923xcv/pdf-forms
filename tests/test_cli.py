"""The command line: settings and running the server."""

from __future__ import annotations

import json
import signal
import socket
import stat
import subprocess
import sys
import time
import urllib.request

import pytest

from helpers import ROOT
from pdf_forms import config as configuration

OPERATOR = ["--operator-name", "Erika Muster", "--operator-address", "Musterweg 1, 8000 Zürich",
            "--operator-email", "kontakt@example.org"]


def run(*args, stdin=""):
    return subprocess.run([sys.executable, "-m", "pdf_forms", *args], input=stdin, capture_output=True, text=True,
                          cwd=ROOT, timeout=60)


def test_configure_writes_the_settings_and_a_cookie_key(tmp_path):
    path = tmp_path / "etc" / "config.json"
    result = run("configure", "--config", str(path), *OPERATOR)
    assert result.returncode == 0, result.stderr
    config = configuration.load(path)
    assert (config.operator_name, config.operator_address, config.operator_email) == \
        ("Erika Muster", "Musterweg 1, 8000 Zürich", "kontakt@example.org")
    assert len(config.secret_key) >= 32 and config.ready
    assert config.secret_key not in result.stdout
    assert "ready=yes" in result.stdout
    assert stat.S_IMODE(path.stat().st_mode) == 0o640

    # a second call keeps the key
    assert run("configure", "--config", str(path), "--operator-name", "Erika  Muster-Beispiel").returncode == 0
    again = configuration.load(path)
    assert again.secret_key == config.secret_key and again.operator_name == "Erika Muster-Beispiel"


def test_configure_refuses_bad_operator_details(tmp_path):
    path = tmp_path / "config.json"
    result = run("configure", "--config", str(path), "--operator-email", "keine-adresse")
    assert result.returncode == 1 and "E-Mail" in result.stderr
    result = run("configure", "--config", str(path), "--operator-email", "")
    assert result.returncode == 1 and "E-Mail" in result.stderr
    result = run("configure", "--config", str(path), "--operator-name", "  ")
    assert result.returncode == 1 and "operator_name" in result.stderr
    assert not path.exists()


def test_postal_address_is_optional(tmp_path):
    path = tmp_path / "config.json"
    result = run("configure", "--config", str(path), "--operator-name", "Erika Muster",
                 "--operator-email", "kontakt@example.org")
    assert result.returncode == 0 and "ready=yes" in result.stdout
    assert run("configure", "--config", str(path), *OPERATOR).returncode == 0
    assert configuration.load(path).operator_address == "Musterweg 1, 8000 Zürich"
    result = run("configure", "--config", str(path), "--operator-address", "")
    assert result.returncode == 0 and "ready=yes" in result.stdout
    assert configuration.load(path).operator_address == ""


def test_settings_from_before_without_operator_details_are_not_ready(tmp_path):
    # written by the version with a password: the hash is ignored
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"password_hash": "scrypt:x", "secret_key": "k" * 64, "port": 9000}))
    config = configuration.load(path)
    assert config.port == 9000 and not config.ready
    assert config.missing == ["operator_name", "operator_email"]
    assert run("configure", "--config", str(path), *OPERATOR).returncode == 0
    data = json.loads(path.read_text())
    assert "password_hash" not in data and data["secret_key"] == "k" * 64


def test_server_does_not_start_without_operator_details(tmp_path):
    result = run("serve", "--config", str(tmp_path / "missing.json"))
    assert result.returncode == 2 and "operator_name" in result.stderr and "configure" in result.stderr


def test_broken_configuration_is_reported(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"port": "achttausend"}')
    result = run("serve", "--config", str(path))
    assert result.returncode == 2 and "port" in result.stderr


def test_configure_changes_only_the_named_settings(tmp_path):
    path = tmp_path / "config.json"
    assert run("configure", "--config", str(path), *OPERATOR).returncode == 0
    before = configuration.load(path)

    result = run("configure", "--config", str(path), "--work-dir", "/var/lib/pdf-forms", "--host", "0.0.0.0",
                 "--port", "9100", "--https", "yes", "--trusted-proxy", "10.0.100.10", "--trusted-proxy-count", "2",
                 "--cloudflare", "yes", "--proxy-log-days", "7")
    assert result.returncode == 0, result.stderr
    after = configuration.load(path)
    assert (after.work_dir, after.host, after.port, after.https, after.trusted_proxy, after.trusted_proxy_count,
            after.cloudflare) == ("/var/lib/pdf-forms", "0.0.0.0", 9100, True, "10.0.100.10", 2, True)
    assert after.proxy_log_days == 7
    assert after.secret_key == before.secret_key and after.operator_email == before.operator_email
    assert stat.S_IMODE(path.stat().st_mode) == 0o640

    # the settings are printed, the key is not
    shown = dict(line.split("=", 1) for line in result.stdout.splitlines())
    assert shown == {"work_dir": "/var/lib/pdf-forms", "host": "0.0.0.0", "port": "9100", "https": "yes",
                     "trusted_proxy": "10.0.100.10", "trusted_proxy_count": "2", "operator_name": "Erika Muster",
                     "operator_address": "Musterweg 1, 8000 Zürich", "operator_email": "kontakt@example.org",
                     "cloudflare": "yes", "proxy_log_days": "7", "ready": "yes"}
    assert before.secret_key not in result.stdout

    # an empty value clears the proxy
    assert run("configure", "--config", str(path), "--https", "no", "--trusted-proxy", "").returncode == 0
    again = configuration.load(path)
    assert again.https is False and again.trusted_proxy == "" and again.port == 9100

    # without options the file is only read
    stamp = path.stat().st_mtime_ns
    assert "port=9100" in run("configure", "--config", str(path)).stdout
    assert path.stat().st_mtime_ns == stamp


def test_configure_refuses_a_bad_port_and_proxy_count(tmp_path):
    path = tmp_path / "config.json"
    result = run("configure", "--config", str(path))
    assert result.returncode == 0 and "ready=no" in result.stdout
    assert not path.exists()
    result = run("configure", "--config", str(path), "--port", "70000")
    assert result.returncode == 1 and "Port" in result.stderr
    result = run("configure", "--config", str(path), "--trusted-proxy-count", "0")
    assert result.returncode == 1 and "trusted-proxy-count" in result.stderr
    assert not path.exists()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_server_runs_and_cleans_up_on_sigterm(tmp_path):
    path = tmp_path / "config.json"
    assert run("configure", "--config", str(path), *OPERATOR).returncode == 0
    data = json.loads(path.read_text())
    work = tmp_path / "work"
    port = _free_port()
    data.update(work_dir=str(work), port=port)
    path.write_text(json.dumps(data))
    # left over from a crash; must be gone once the server is up
    stale = work / "abcdefghijklmnopqrstuvwx"
    stale.mkdir(parents=True)

    server = subprocess.Popen([sys.executable, "-m", "pdf_forms", "serve", "--config", str(path)], cwd=ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        url = f"http://127.0.0.1:{port}/healthz"
        for _ in range(100):
            try:
                with urllib.request.urlopen(url, timeout=1) as response:
                    assert json.load(response) == {"status": "ok"}
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("server did not come up")
        assert not stale.exists()
        # stands in for an upload that is still there when the service stops
        left = work / "zyxwvutsrqponmlkjihgfedc"
        left.mkdir()
        (left / "original.pdf").write_bytes(b"%PDF-1.7")
        server.send_signal(signal.SIGTERM)
        assert server.wait(timeout=15) == 0
        assert not left.exists()
    finally:
        if server.poll() is None:
            server.kill()
        output = server.stdout.read()
    assert data["secret_key"] not in output


def test_proxy_log_days_must_be_sensible(tmp_path):
    path = tmp_path / "config.json"
    for days in ("0", "400"):
        result = run("configure", "--config", str(path), "--proxy-log-days", days)
        assert result.returncode == 1 and "--proxy-log-days" in result.stderr
