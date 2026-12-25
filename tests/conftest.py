import os

import pytest

# Tests must never write to a real database named in .env. A variable set here,
# even to nothing, is not replaced when the app loads .env.
os.environ["DATABASE_URL"] = ""


@pytest.fixture(autouse=True)
def fixed_model_order(monkeypatch):
    """Tests check the fixed order; spreading the calls has its own test."""
    from app.fixer import llm

    monkeypatch.setattr(llm, "SPREAD_CALLS", False)
