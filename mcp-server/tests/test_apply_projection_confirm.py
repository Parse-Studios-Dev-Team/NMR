"""apply_projection must not mint a preview and write it in the same call."""

from client import NmrHttpClient


class _Http:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def post(self, _route, **kwargs):
        body = kwargs.get("json") or {}
        self.calls.append(body)
        missing_token = body.get("dry_run") is False and not body.get("preview_token")

        class _Response:
            status_code = 422 if missing_token else 200
            text = "Preview this apply before writing" if missing_token else "{}"

            def json(self):
                if missing_token:
                    return {"detail": "Preview this apply before writing"}
                return {"dry_run": body.get("dry_run"), "retired": []}

        return _Response()


def test_apply_without_a_preview_token_does_not_write() -> None:
    http = _Http()
    client = NmrHttpClient(http=http, token="suite-token")
    result = client.apply_projection({"account_id": 1, "dry_run": False, "to": "2030-06-30"})
    assert len(http.calls) == 1
    assert http.calls[0].get("preview_token") in (None, "")
    assert result["status"] == 400
    assert result["code"] == "CONFIRM_REQUIRED"


def test_apply_with_a_preview_token_writes_once() -> None:
    http = _Http()
    client = NmrHttpClient(http=http, token="suite-token")
    client.apply_projection(
        {
            "account_id": 1,
            "dry_run": False,
            "to": "2030-06-30",
            "preview_token": "preview-2030",
        }
    )
    assert len(http.calls) == 1
    assert http.calls[0]["dry_run"] is False
    assert http.calls[0]["preview_token"] == "preview-2030"
