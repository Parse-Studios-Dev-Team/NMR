"""NMR floor-policy carve-out. Only louis#users.id. Nothing else is a grant."""

from app.domain.floor_write_carveout import floor_writer_allowed, parse_louis_ids


def test_only_louis_user_ids_parse() -> None:
    assert parse_louis_ids(None) == ()
    assert parse_louis_ids("") == ()
    assert parse_louis_ids("   ") == ()
    assert parse_louis_ids("*") == ()
    assert parse_louis_ids("louis#15 ") == ()
    assert parse_louis_ids(" louis#15") == ()
    assert parse_louis_ids("Louis#15") == ()
    assert parse_louis_ids("louis#015") == ()
    assert parse_louis_ids("louis#15=11") == ()
    assert parse_louis_ids("books#15") == ()
    assert parse_louis_ids("louis#15,books#16") == ()
    assert parse_louis_ids("louis#15") == (15,)
    assert parse_louis_ids("louis#15,louis#16") == (15, 16)


def test_floor_writer_allowed_matches_louis_and_that_id(monkeypatch, test_database_url: str) -> None:
    del test_database_url
    monkeypatch.setenv("NMR_FLOOR_WRITE_CARVEOUT", "louis#15")
    assert floor_writer_allowed("louis", 15) is True
    assert floor_writer_allowed("louis", 16) is False
    assert floor_writer_allowed("Louis", 15) is False
    assert floor_writer_allowed("books", 15) is False
    assert floor_writer_allowed("louis", True) is False
    monkeypatch.setenv("NMR_FLOOR_WRITE_CARVEOUT", "books#15")
    assert floor_writer_allowed("books", 15) is False
    assert floor_writer_allowed("louis", 15) is False
