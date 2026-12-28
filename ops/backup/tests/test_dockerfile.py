"""NMR-350: sidecar must not useradd Debian's reserved backup account."""

from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[1] / "Dockerfile"

# Names that already exist on python:3.12-slim (Debian).
DEBIAN_RESERVED = frozenset({"backup", "daemon", "nobody", "www-data"})


def _user_instructions() -> list[str]:
    names: list[str] = []
    for line in DOCKERFILE.read_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("USER "):
            names.append(stripped.split()[1])
        if "useradd" in stripped:
            bits = stripped.split()
            if "-m" in bits:
                names.append(bits[bits.index("-m") + 1])
    return names


def test_image_smoke_builds_entrypoint_and_seals() -> None:
    script = (DOCKERFILE.parent / "image_smoke.sh").read_text()
    assert "nmr-backup-entrypoint" in script
    assert "import nmr_backup" in script
    assert "postgres:16" in script
    assert "check_sealed" in script
    assert "cms_sole_recipient" in script
    assert "recipient.mlkem1024.pub" in script
    assert "backup-recipient.sha256" in script
    assert "pytest.skip" not in script


def test_image_installs_the_package_so_isolated_python_can_import_it() -> None:
    text = DOCKERFILE.read_text()
    assert "pip install --no-cache-dir --no-deps ." in text
    entry = (DOCKERFILE.parent / "entrypoint.sh").read_text()
    assert "python -I" in entry


def test_sidecar_user_is_not_a_debian_reserved_name() -> None:
    names = _user_instructions()
    assert names, "Dockerfile must create and switch to a runtime user"
    reserved = DEBIAN_RESERVED.intersection(names)
    assert not reserved, f"Debian already has {sorted(reserved)}; useradd exits 9"


def test_sidecar_image_has_openssl_for_sealing() -> None:
    text = DOCKERFILE.read_text()
    install = next(line for line in text.splitlines() if "apt-get install" in line)
    assert " openssl " in f" {install} "


def test_age_tarball_is_pinned_to_a_sha256_and_checked_before_use() -> None:
    text = DOCKERFILE.read_text()
    assert "sha256sum -c -" in text
    assert "7df45a6cc87d4da11cc03a539a7470c15b1041ab2b396af088fe9990f7c79d50" in text
    assert "57fd79a7ece5fe501f351b9dd51a82fbee1ea8db65a8839db17f5c080245e99f" in text
    check = text.index("sha256sum -c -")
    extract = text.index("tar -xz")
    assert check < extract
