import datetime as dt
import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def golden():
    return json.loads((FIXTURES / "js_golden.json").read_text())


@pytest.fixture(scope="session")
def fixed_now(golden):
    return dt.datetime.fromisoformat(golden["fixed_now"].replace("Z", "+00:00"))
