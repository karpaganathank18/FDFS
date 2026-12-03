"""Shared test configuration.

Point the alerts database at a throwaway location for the whole test session so
nothing ever writes to the real per-user data directory. Backend tests still
pass their own explicit temp paths to :class:`AlertStore`; this only affects the
default path used by the Streamlit app's cached store.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True, scope="session")
def _isolated_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("seatfinder-db") / "alerts.db"
    previous = os.environ.get("SEATFINDER_DB_PATH")
    os.environ["SEATFINDER_DB_PATH"] = str(path)
    yield
    if previous is None:
        os.environ.pop("SEATFINDER_DB_PATH", None)
    else:
        os.environ["SEATFINDER_DB_PATH"] = previous


@pytest.fixture(autouse=True, scope="session")
def _isolated_config(tmp_path_factory):
    """Keep per-user config writes (provider choice, theatre catalogue) in a
    throwaway directory so tests never touch the real config dir. Individual
    tests still override ``SEATFINDER_CONFIG_DIR`` for their own isolation."""
    path = tmp_path_factory.mktemp("seatfinder-config")
    previous = os.environ.get("SEATFINDER_CONFIG_DIR")
    os.environ["SEATFINDER_CONFIG_DIR"] = str(path)
    yield
    if previous is None:
        os.environ.pop("SEATFINDER_CONFIG_DIR", None)
    else:
        os.environ["SEATFINDER_CONFIG_DIR"] = previous
