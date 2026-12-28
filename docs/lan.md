# Home LAN bind (NMR-325, NMR-477)

By default Compose publishes the UI, API, and Postgres on **127.0.0.1** only. A phone or another computer on the wifi cannot open NMR until you opt in. Sign-in is still required either way. This is not a public internet tunnel.

## Default bind

| Surface | Bind | Port |
| -- | -- | -- |
| Frontend (compose / nginx) | `127.0.0.1:3010` → container `:80` | `3010` |
| Backend (compose) | `127.0.0.1:8010` → container `:8000` | `8010` |
| Postgres (compose) | `127.0.0.1:5433` → container `:5432` | `5433` |
| Vite (`npm run dev`) | `127.0.0.1` | `3010` |

On this computer:

```
http://127.0.0.1:3010
```

## Opt in for home wifi or a phone

Set this in `.env` and recreate the stack (`docker compose up -d --force-recreate`). For Vite, restart `npm run dev` after exporting the same variable.

Personal mode refuses this while any previously published example secret is still in use (`SECRET_KEY`, the database passwords, `NMR_AGENT_SECRET`, `DEFAULT_ADMIN_PASSWORD`, `NMR_HANDLE_KEYS`, or a URL that contains one of them). Replace those values first. It also refuses to boot while the bootstrap admin's stored password is still that published example, even after the env value has been replaced. That includes the older `change-me-admin-password`. The check is the hash stored on the user row. Change that password first. The user row is not deleted. The default bind stays `127.0.0.1`. Loopback is not refused for this reason.

```
NMR_BIND_HOST=0.0.0.0
```

That publishes the frontend, backend, and Postgres on all interfaces. The default table still lists Postgres as `127.0.0.1:5433` until you opt in. The embedder `8091` stays on `127.0.0.1` even when `NMR_BIND_HOST=0.0.0.0`. Phones and laptops on the wifi open:

```
http://<this-machine-lan-ip>:3010
```

Example: `http://10.0.0.42:3010`. Leave `NMR_BIND_HOST` unset to stay on localhost.

## Settings → Home network

The Connection card shows the LAN URL plus **Copy link**, and it says whether the stack is localhost-only or on the wifi. If you are looking at `localhost` while opted in, set one of these so the card can advertise the wifi address:

```
NMR_LAN_HOST=10.0.0.42
NMR_LAN_PORT=3010
# or the full URL
NMR_LAN_URL=http://10.0.0.42:3010
```

Inside Docker the container cannot see the host’s private LAN address, so `NMR_LAN_HOST` / `NMR_LAN_URL` is the reliable way to fill Settings while you are on the host. Wifi clients already see the LAN host in the address bar. A Docker bridge or Compose address (172.17.0.0 through 172.31.255.255, such as 172.30.0.2) is not a reachable host and is not shown. With the default loopback bind the card says “This computer only” and does not show an On LAN badge.

## Postgres password

`POSTGRES_PASSWORD` is required. Compose does not fall back to a default.

An existing `nmr_v2_postgres` volume keeps the password it was initialized with. Putting a new value in `.env` does not change that password, and the backend will fail to connect. Point `.env` at the password the volume already has, or rotate it.

To rotate the password without deleting the volume:

```bash
docker compose exec postgres psql -U postgres -c "ALTER USER postgres PASSWORD 'the-new-password'"
```

Connect with the current password. Then set `POSTGRES_PASSWORD`, `DATABASE_URL`, and `TEST_DATABASE_URL` to that new password and recreate the backend and backup containers.

Do not remove the `nmr_v2_postgres` volume to clear a password mismatch. That deletes the books. See [ops/database-and-backups.md](./ops/database-and-backups.md).

## Security posture

Default: this computer only. With `NMR_BIND_HOST=0.0.0.0`, anyone on this wifi can open NMR. Sign-in still required. Not exposed to the internet. The embedder `8091` stays on loopback.

`/docs`, `/redoc`, and `/openapi.json` stay off unless `NMR_OPENAPI_ENABLED=1`.

Out of scope: WAN / Tailscale / Cloudflare tunnels, guest or passwordless LAN, offline writes.

## Offline snapshot

On the home network, Settings → Snapshot saves balances, budget/envelopes, and tight warnings in the browser. After you leave wifi, Home browses that copy read-only and shows last synced. Sync again on home wifi to refresh the copy.
