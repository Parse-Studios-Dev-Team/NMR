"""Build version: git SHA when present, release fallback when it is not."""

from app.domain.build_info import get_build_info


def test_git_sha_from_env_is_short_hex(monkeypatch) -> None:
    monkeypatch.setenv("NMR_GIT_SHA", "9331ab6c0ffee1234567890abcdef")
    monkeypatch.delenv("NMR_GIT_COMMITTED_AT", raising=False)
    info = get_build_info()
    assert info["version"] == "9331ab6"


def test_empty_git_sha_without_repo_falls_back_to_release(monkeypatch) -> None:
    monkeypatch.setenv("NMR_GIT_SHA", "")
    monkeypatch.setenv("NMR_GIT_COMMITTED_AT", "")
    monkeypatch.setattr("app.domain.build_info._repo_root", lambda: None)
    info = get_build_info()
    assert info["version"] == "0.1.0"
    assert info["build_date"] is None


def test_missing_git_sha_and_repo_falls_back_to_release(monkeypatch) -> None:
    monkeypatch.delenv("NMR_GIT_SHA", raising=False)
    monkeypatch.delenv("NMR_GIT_COMMITTED_AT", raising=False)
    monkeypatch.setattr("app.domain.build_info._repo_root", lambda: None)
    info = get_build_info()
    assert info["version"] == "0.1.0"


def test_non_hex_git_sha_falls_back_to_release(monkeypatch) -> None:
    monkeypatch.setenv("NMR_GIT_SHA", "not-a-commit")
    monkeypatch.setattr("app.domain.build_info._repo_root", lambda: None)
    info = get_build_info()
    assert info["version"] == "0.1.0"


def test_unset_env_uses_git_sha_when_repo_is_present(monkeypatch) -> None:
    monkeypatch.delenv("NMR_GIT_SHA", raising=False)
    monkeypatch.delenv("NMR_GIT_COMMITTED_AT", raising=False)
    monkeypatch.setattr("app.domain.build_info._repo_root", lambda: object())
    monkeypatch.setattr(
        "app.domain.build_info._git",
        lambda repo, *args: "abcdef1234567890" if args[:1] == ("rev-parse",) else "2026-09-06T15:31:00+00:00",
    )
    info = get_build_info()
    assert info["version"] == "abcdef1"
    assert info["build_date"] == "2026-09-06T15:31:00Z"
