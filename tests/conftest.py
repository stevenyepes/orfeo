import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

_PRIVATE_XDG = ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME")
_ROOT = pytest.StashKey[Path]()


def pytest_configure(config: pytest.Config) -> None:
    """Before any test module is imported: one builds its catalog at import, which
    reads `[plugins] enabled` (D-119), before the autouse fixtures below can run."""
    root = Path(tempfile.mkdtemp(prefix="orfeo-tests-"))
    config.stash[_ROOT] = root
    for name in _PRIVATE_XDG:
        os.environ[name] = str(root / name.lower())


def pytest_unconfigure(config: pytest.Config) -> None:
    if (root := config.stash.get(_ROOT, None)) is not None:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(autouse=True)
def private_state(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """No test writes the real history or misroute log, whatever it runs."""
    state = tmp_path_factory.mktemp("state")
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    return state


@pytest.fixture(autouse=True)
def private_config(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """No test reads the user's real config.toml; each starts without one (M6)."""
    config = tmp_path_factory.mktemp("config")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    return config


@pytest.fixture(autouse=True)
def private_cache(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """No test writes the real earcon cache (D-055)."""
    cache = tmp_path_factory.mktemp("cache")
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    return cache


@pytest.fixture(autouse=True)
def private_runtime(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """No test reaches the real daemon socket.

    Not under `tmp_path`: a Unix socket path must fit in 108 bytes, and pytest's
    per-test directories can be longer than that.
    """
    runtime = Path(tempfile.mkdtemp(prefix="orfeo-"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    yield runtime
    shutil.rmtree(runtime, ignore_errors=True)


@pytest.fixture(autouse=True)
def private_data(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No test reads the real model store, except those marked `models` (D-052)."""
    node: pytest.Item = request.node  # pyright: ignore[reportAny]
    if node.get_closest_marker("models") is None:
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path_factory.mktemp("data")))
