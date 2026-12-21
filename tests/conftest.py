"""Fixtures for testing."""

import shutil

import pytest

from custom_components.eplucon.eplucon_api import eplucon_client


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations."""
    return


@pytest.fixture
def fixture_dir(tmp_path, monkeypatch):
    """Serve a copy of the shipped mocks, so a test can break one."""
    shutil.copytree(eplucon_client.MOCK_DIR, tmp_path, dirs_exist_ok=True)
    monkeypatch.setattr(eplucon_client, "MOCK_DIR", tmp_path)
    return tmp_path
