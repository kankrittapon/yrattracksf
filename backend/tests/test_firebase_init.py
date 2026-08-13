from types import SimpleNamespace

from app.firebase_init import init_firebase, shutdown_firebase


def _settings(**overrides):
    base = dict(firebase_project_id="", firebase_database_url="", firebase_credentials_path="")
    base.update(overrides)
    return SimpleNamespace(**base)


def test_init_without_credentials_is_degraded_not_fatal() -> None:
    """PHASE 19.1: missing Firebase config must not raise - backend startup
    must be able to continue in degraded mode."""
    state = init_firebase(_settings())

    assert state.available is False
    assert state.app is None
    assert state.init_error is not None
    shutdown_firebase(state)  # must not raise on a never-initialized state


def test_init_with_invalid_credentials_path_is_degraded_not_fatal() -> None:
    state = init_firebase(_settings(
        firebase_project_id="tracker-e732d",
        firebase_credentials_path="/nonexistent/path/does-not-exist.json",
    ))

    assert state.available is False
    assert state.init_error is not None
    shutdown_firebase(state)
