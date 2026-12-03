"""Unit tests for the small shared UI component helpers (offline, no network)."""

import pytest

pytest.importorskip("streamlit")

from app_ui import components


def test_status_pill_carries_label_and_kind_class():
    markup = components.status_pill("Paused", "paused")
    assert "Paused" in markup  # text conveys meaning, not colour alone
    assert "paused" in markup
    assert "sf-astatus" in markup


def test_status_pill_escapes_dynamic_text():
    markup = components.status_pill("<script>x</script>", "neutral")
    assert "<script>" not in markup
    assert "&lt;script&gt;" in markup


def test_dot_maps_semantic_kind_to_class():
    assert "match" in components.dot("green")
    assert "error" in components.dot("error")
    assert "expired" in components.dot("expired")
    assert "sf-sdot" in components.dot("neutral")
