import pytest

from app.agent import MaintenancePlanner
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore


class FakeClock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


@pytest.fixture
def store():
    s = MemoryStore()
    seed(s)
    return s


@pytest.fixture
def settings():
    return Settings(max_retries=2)


def make_planner(store, settings, fault=None):
    return MaintenancePlanner(store, OfflineModel(), settings, fault=fault, clock=FakeClock())


@pytest.fixture
def planner(store, settings):
    return make_planner(store, settings)
