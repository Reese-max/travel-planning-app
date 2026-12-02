from contextlib import nullcontext
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import check_runtime


@pytest.mark.parametrize("failed_step", [None, "docker_build", "compose_up", "cleanup"])
def test_runtime_receipt(tmp_path, monkeypatch, failed_step):
    receipt_path = tmp_path / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["check_runtime.py", "--out", str(receipt_path)])
    monkeypatch.setattr(check_runtime.tempfile, "TemporaryDirectory", lambda **_: nullcontext(tmp_path))
    monkeypatch.setattr(check_runtime.subprocess, "check_output", lambda *a, **k: "test-commit\n")
    cleanup_statuses = []

    def run(command, **kwargs):
        step = {
            "build": "docker_build",
            "up": "compose_up",
            "exec": "backend_compile",
            "down": "cleanup",
        }.get(command[command.index("-f") + 2] if "-f" in command else command[2])
        if step == "cleanup":
            cleanup_statuses.append(json.loads(receipt_path.read_text())["status"])
        return SimpleNamespace(returncode=int(step is not None and step == failed_step))

    monkeypatch.setattr(check_runtime.subprocess, "run", run)
    conn = Mock()
    responses = [(200, b'{"version": "1"}'), (200, b"<html>"), (200, b'{"access_token": "test"}')]
    trip = None

    def respond():
        nonlocal trip
        method, path = conn.request.call_args.args
        if path == "/api/trips" and method == "POST":
            trip = json.loads(conn.request.call_args.kwargs["body"]) | {"id": 1}
            status, body = 200, json.dumps(trip).encode()
        elif path == "/api/trips/1":
            status, body = (404, b"") if trip is None else (200, json.dumps(trip).encode())
            if method == "DELETE":
                trip = None
        else:
            status, body = responses.pop(0)
        return SimpleNamespace(status=status, read=lambda: body)

    conn.getresponse.side_effect = respond
    monkeypatch.setattr(check_runtime.http.client, "HTTPConnection", lambda *a, **k: conn)

    assert check_runtime.main() == int(failed_step is not None)
    receipt = json.loads(receipt_path.read_text())
    assert receipt["status"] == ("FAIL" if failed_step else "PASS")
    checks = dict.fromkeys(check_runtime.STEPS, "PASS")
    if failed_step:
        for step in check_runtime.STEPS[check_runtime.STEPS.index(failed_step) + 1:]:
            checks[step] = "NOT_RUN"
        checks[failed_step] = "FAIL"
    if failed_step == "compose_up":
        checks["cleanup"] = "PASS"
    assert receipt["checks"] == checks
    assert cleanup_statuses == {
        None: ["RUNNING"],
        "docker_build": [],
        "compose_up": ["RUNNING"],
        "cleanup": ["RUNNING"],
    }[failed_step]
