"""The command line: setting the password and running the server."""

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
from werkzeug.security import check_password_hash

from helpers import ROOT
from pdf_forms import config as configuration


def run(*args, stdin=""):
    return subprocess.run([sys.executable, "-m", "pdf_forms", *args], input=stdin, capture_output=True, text=True,
                          cwd=ROOT, timeout=60)


def test_set_password_writes_only_a_hash(tmp_path):
    path = tmp_path / "etc" / "config.json"
    result = run("set-password", "--config", str(path), stdin="Sehr geheim 2026\n")
    assert result.returncode == 0, result.stderr
    assert "Sehr geheim" not in result.stdout + result.stderr
    raw = path.read_text()
    assert "Sehr geheim" not in raw
    data = json.loads(raw)
    assert check_password_hash(data["password_hash"], "Sehr geheim 2026")
    assert len(data["secret_key"]) >= 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o640

    # a second call changes the password and keeps the rest
    data["port"] = 9000
    path.write_text(json.dumps(data))
    assert run("set-password", "--config", str(path), stdin="Noch geheimer 2027\n").returncode == 0
    again = configuration.load(path)
    assert again.port == 9000 and again.secret_key == data["secret_key"]
    assert check_password_hash(again.password_hash, "Noch geheimer 2027")


def test_short_password_is_refused(tmp_path):
    path = tmp_path / "config.json"
    result = run("set-password", "--config", str(path), stdin="kurz\n")
    assert result.returncode == 1 and "mindestens 8 Zeichen" in result.stderr
    assert not path.exists()


def test_server_does_not_start_without_a_password(tmp_path):
    result = run("serve", "--config", str(tmp_path / "missing.json"))
    assert result.returncode == 2 and "set-password" in result.stderr


def test_broken_configuration_is_reported(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"port": "achttausend"}')
    result = run("serve", "--config", str(path))
    assert result.returncode == 2 and "port" in result.stderr


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_server_runs_and_cleans_up_on_sigterm(tmp_path):
    path = tmp_path / "config.json"
    assert run("set-password", "--config", str(path), stdin="Sehr geheim 2026\n").returncode == 0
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
    assert "Sehr geheim" not in output and data["password_hash"] not in output and data["secret_key"] not in output
