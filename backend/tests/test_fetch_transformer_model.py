"""Tests for the transformer model fetch script (all HTTP mocked)."""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import urllib.error
import pytest

from backend.benchmarks import fetch_transformer_model as fetch


class _FakeHTTP:
    def __init__(self, payload=b"binary"):
        self._payload = payload
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def read(self, n=-1):
        chunk, self._payload = self._payload, b""
        return chunk


def _urlopen_factory(fail_on):
    def fake_urlopen(req, timeout=0):
        name = req.full_url.rsplit("/", 1)[-1]
        if name in fail_on:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, None)
        return _FakeHTTP()
    return fake_urlopen


def test_optional_404s_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "DEST", str(tmp_path))
    monkeypatch.setattr(fetch.urllib.request, "urlopen", _urlopen_factory(set(fetch.OPTIONAL_FILES)))
    fetch.main()
    for f in fetch.REQUIRED_FILES:
        assert (tmp_path / f).exists(), f"required file missing: {f}"
    for f in fetch.OPTIONAL_FILES:
        assert not (tmp_path / f).exists(), f"optional 404 file should not remain: {f}"


def test_required_404_exits_nonzero(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "DEST", str(tmp_path))
    monkeypatch.setattr(fetch.urllib.request, "urlopen", _urlopen_factory({"model-int8.onnx"}))
    with pytest.raises(SystemExit) as exc:
        fetch.main()
    assert exc.value.code == 1
    assert not (tmp_path / "model-int8.onnx").exists()
