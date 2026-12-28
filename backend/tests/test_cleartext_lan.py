"""Home-network HTTP cannot carry a login or a bearer token. Public hosts still can."""

from app.auth.cleartext_lan import refuses_cleartext_credentials


def test_lan_http_refuses_login_and_bearer_tokens() -> None:
    for host in ("10.2.0.20", "10.2.0.20:3010", "10.1.2.3", "172.16.0.4", "169.254.1.1", "nas.local", "[fe80::1]:3010"):
        assert refuses_cleartext_credentials(
            host=host, scheme="http", method="POST", path="/api/auth/login", authorization=None
        )
        assert refuses_cleartext_credentials(
            host=host, scheme="http", method="GET", path="/api/health", authorization="Bearer token"
        )


def test_forwarded_https_is_not_trusted_for_a_lan_host() -> None:
    assert refuses_cleartext_credentials(
        host="10.2.0.20",
        scheme="http",
        method="POST",
        path="/api/auth/login",
        authorization=None,
    )


def test_localhost_public_hosts_and_lan_https_are_allowed() -> None:
    assert not refuses_cleartext_credentials(
        host="localhost:3010", scheme="http", method="POST", path="/api/auth/login", authorization=None
    )
    assert not refuses_cleartext_credentials(
        host="testserver", scheme="http", method="POST", path="/api/auth/login", authorization=None
    )
    assert not refuses_cleartext_credentials(
        host="app.example.com", scheme="http", method="GET", path="/api/accounts", authorization="Bearer token"
    )
    assert not refuses_cleartext_credentials(
        host="backend:8000", scheme="http", method="POST", path="/api/auth/login", authorization=None
    )
    assert not refuses_cleartext_credentials(
        host="10.2.0.20", scheme="https", method="POST", path="/api/auth/login", authorization=None
    )


def test_lan_http_without_credentials_stays_open() -> None:
    assert not refuses_cleartext_credentials(
        host="10.2.0.20", scheme="http", method="GET", path="/api/health", authorization=None
    )
