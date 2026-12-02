import pytest

from agent_failure_lab.fakellm import FakeClock


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
