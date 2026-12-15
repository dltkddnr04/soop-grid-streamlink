# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (c) 2026 source.soop contributors
"""Portable guard coverage; plugin/runtime tests remain enabled on every OS."""

import importlib.util
from pathlib import Path
import time
from types import SimpleNamespace

import pytest


@pytest.fixture
def verifier():
    path = Path(__file__).resolve().parents[1] / "tools" / "verify_recording.py"
    spec = importlib.util.spec_from_file_location("recording_verifier_platform", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_unknown_platform_verification_never_spawns_or_claims_success(verifier, monkeypatch, tmp_path):
    monkeypatch.setattr(verifier, "os", SimpleNamespace(name="unsupported"))

    def unexpected_spawn(*args, **kwargs):
        pytest.fail("unsupported platform spawned a subprocess")

    monkeypatch.setattr(verifier.subprocess, "Popen", unexpected_spawn)
    with pytest.raises(verifier.ValidationError, match="^validation_platform_unsupported$"):
        verifier.run_process([], lambda chunk: None, time.monotonic() + 1)
    result = verifier.verify(tmp_path / "missing.ts")
    assert result["verdict"] == "fail" and not result["passed"]
    assert result["failures"] == ["validation_platform_unsupported"]


def test_bounded_dual_pipe_output_and_deadline(verifier):
    import sys

    data = bytearray()
    status = verifier.run_process(
        [sys.executable, "-c", "import sys; sys.stderr.write('x'*131072); sys.stdout.write('y'*131072)"],
        data.extend,
        time.monotonic() + 15,
    )
    assert data == b"y" * 131072
    assert status["exit_code"] == 0 and status["diagnostic_lines"] == 1
    status = verifier.run_process(
        [sys.executable, "-c", "import time; time.sleep(10)"], data.extend, time.monotonic() + 0.5
    )
    assert status["timed_out"] and status["exit_code"] is None
