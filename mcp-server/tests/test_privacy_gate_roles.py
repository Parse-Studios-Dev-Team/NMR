"""Role learning for NMR payloads (no pipeline needed)."""

from privacy_gate import learn_rows


def test_roles_from_nmr_shapes():
    payload = {
        "accounts": [{"id": 1, "name": "Maple Ridge Checking", "type": "checking"}],
        "debts": [{"id": 2, "name": "Northwind Card", "apr": "19.99", "notes": "x"}],
        "categories": [{"id": 3, "name": "Groceries"}],
        "entries": [{"id": 4, "payee": "Harbor Lane", "bank_payee_alias": "HARBOR LN", "category": "Rent"}],
        "rules": [{"match_text": "OAKMONT"}],
        "user": {"username": "louis.fake", "email": "a@example.test"},
    }
    rows, labels = learn_rows(payload)
    assert {"account": "Maple Ridge Checking"} in rows
    assert {"payee": "Northwind Card"} in rows
    assert {"payee": "Harbor Lane"} in rows and {"payee": "HARBOR LN"} in rows and {"payee": "OAKMONT"} in rows
    assert {"name": "louis.fake"} in rows and {"email": "a@example.test"} in rows
    assert labels == {"Groceries", "Rent"}
