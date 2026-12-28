"""Preview then write. Apply refuses a write that was not just previewed."""


def confirmed_apply(client, headers, body):
    preview_body = dict(body)
    preview_body["dry_run"] = True
    preview_body.pop("preview_token", None)
    preview = client.post("/api/projection/apply", headers=headers, json=preview_body)
    if preview.status_code != 200:
        return preview
    write_body = dict(body)
    write_body["dry_run"] = False
    write_body["preview_token"] = preview.json()["preview_token"]
    return client.post("/api/projection/apply", headers=headers, json=write_body)
