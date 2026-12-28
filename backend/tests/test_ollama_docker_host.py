"""Ollama stays on this computer. Docker may use host.docker.internal only."""

import re
from pathlib import Path

from app.domain.generate import OllamaHostRefused, ollama_url
from app.domain.privacy import PrivacyInputs, _generate_sentence


def _inputs(host: str) -> PrivacyInputs:
    return PrivacyInputs(
        bind_host="127.0.0.1",
        public_url=None,
        lan_url=None,
        public_registration_enabled=False,
        backup_age_recipient_set=False,
        rag_generate_off=False,
        embedding_provider="hash",
        embedding_note=None,
        ollama_host=host,
    )


def test_host_docker_internal_is_allowed_and_other_hosts_stay_refused(monkeypatch) -> None:
    """The lab container reaches Ollama on the Mac. Arbitrary hosts still refuse."""
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://host.docker.internal:11434/")
    assert ollama_url() == "http://host.docker.internal:11434"
    monkeypatch.setenv("NMR_OLLAMA_URL", "https://HOST.DOCKER.INTERNAL:11434")
    assert ollama_url() == "https://HOST.DOCKER.INTERNAL:11434"

    refused = (
        "http://10.1.2.3:11434",
        "http://ollama.example:11434",
        "http://host.docker.internal.evil:11434",
        "http://evil.host.docker.internal:11434",
        "http://host.docker.internal.attacker.com:11434",
        "http://user:pass@host.docker.internal:11434",
        "http://host.docker.internal:11434/api",
        "http://host.docker.internal:11434/?x=1",
        "http://169.254.169.254:11434",
        "http://0.0.0.0:11434",
    )
    for url in refused:
        monkeypatch.setenv("NMR_OLLAMA_URL", url)
        try:
            ollama_url()
        except OllamaHostRefused:
            continue
        raise AssertionError(f"expected refusal for {url}")


def test_privacy_wording_treats_docker_ollama_as_this_computer() -> None:
    """host.docker.internal is the Mac, not an outside model host."""
    sentence = _generate_sentence(_inputs("host.docker.internal"))
    assert "host.docker.internal" in sentence
    assert "this computer" in sentence
    assert "not this computer" not in sentence
    assert "not another machine" in sentence

    loopback = _generate_sentence(_inputs("127.0.0.1"))
    assert "this computer" in loopback
    assert "not this computer" not in loopback

    outside = _generate_sentence(_inputs("ollama.example"))
    assert "not this computer" in outside


def test_nginx_accountant_proxy_waits_past_the_default_60_seconds() -> None:
    """A cold 14B answer must not die on nginx's 60s proxy_read_timeout."""
    conf = (Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf").read_text()
    block = _location_block(conf, "/api/accountant/")
    timeout = _directive_seconds(block, "proxy_read_timeout")
    assert timeout >= 180
    send = _directive_seconds(block, "proxy_send_timeout")
    assert send >= 180


def test_nginx_accountant_proxy_does_not_buffer_sse() -> None:
    """Safari must see accountant SSE chunks as they leave the API."""
    conf = (Path(__file__).resolve().parents[2] / "frontend" / "nginx.conf").read_text()
    block = _location_block(conf, "/api/accountant/")
    assert "proxy_buffering off" in block
    assert "proxy_cache off" in block
    assert "proxy_read_timeout" in block


def _location_block(conf: str, location: str) -> str:
    marker = f"location {location}"
    start = conf.find(marker)
    assert start >= 0, conf
    brace = conf.find("{", start)
    depth = 0
    for index in range(brace, len(conf)):
        if conf[index] == "{":
            depth += 1
        elif conf[index] == "}":
            depth -= 1
            if depth == 0:
                return conf[start : index + 1]
    raise AssertionError("unclosed location")


def _directive_seconds(block: str, name: str) -> int:
    match = re.search(rf"{name}\s+(\d+)s\s*;", block)
    assert match is not None, block
    return int(match.group(1))
