"""Explicit conditional-skip markers for tests that need LOCAL-ONLY resources (R90-102).

A test is skipped only when its named resource is absent, and the skip reason names the resource. Portable tests in
the same modules are never skipped. Production tests are not touched.
"""
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BUNDLE = REPO.parents[0] / "handoff" / "dev_bundle_20261205" / "kalshi.jsonl.gz"
HF_CACHE = Path.home() / ".cache" / "huggingface" / "hub" / "models--amazon--chronos-bolt-tiny"
HEARTBEAT = Path.home() / ".kalshi-research" / "recorder_heartbeat.json"

requires_dev_bundle = pytest.mark.skipif(
    not BUNDLE.exists(), reason=f"local-only resource absent: dev bundle {BUNDLE.name} (not in the repository)")
requires_hf_cache = pytest.mark.skipif(
    not HF_CACHE.exists(), reason="local-only resource absent: Hugging Face cache for chronos-bolt-tiny")
requires_heartbeat = pytest.mark.skipif(
    not HEARTBEAT.exists(), reason="local-only resource absent: recorder heartbeat file (live recorder state)")
