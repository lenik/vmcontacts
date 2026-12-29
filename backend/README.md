# vmcontacts cloud backend

SQLite libraries keyed by user. Sign in with username and password on the web
UI or the API, then create access keys for desktop and mobile sync.

Port base `N = naan -pwm vmcontacts` is **1798**. Local listen ports are
backend **3798** and web **5798**. Published ports are backend **7798** /
**7799** and web **9798** / **9799**. Prefer HTTPS.

```bash
export CLOUD_USER=bot
export CLOUD_PASSWORD="$(kdp generate -ubot -Pbot -c vmcontacts)"
DATA_DIR=/tmp/vmcontacts-cloud PORT=3798 python3 backend/server.py

curl -sS -X POST http://127.0.0.1:3798/api/v1/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"bot","password":"'"$CLOUD_PASSWORD"'"}'
```

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness |
| POST | `/api/v1/login` | Username and password → session token |
| POST | `/api/v1/logout` | End the session |
| GET | `/api/v1/me` | Current user |
| GET/POST/DELETE | `/api/v1/keys` | Access keys for the signed-in user |
| GET/POST/PATCH/DELETE | `/api/v1/users` | Admin user management |
| GET | `/api/v1/library` | Snapshot `{rev, library, tombstones}` |
| PUT | `/api/v1/library` | Replace the signed-in user's library |
| POST | `/api/v1/sync` | Push a library and return the snapshot |
| GET/POST/PUT/DELETE | `/api/v1/contacts` | Contact records |
| GET | `/api/v1/history` | Import, query, and export history for this user |
| GET/POST/DELETE | `/api/v1/ssh-keys` | Per-user SSH public and private keys |
| POST/DELETE | `/api/v1/sessions` | Web terminal, VNC, RDP, and file sessions |
| GET | `/api/v1/sessions/{id}/files` | Remote file browser for a session |
| GET | `/api/v1/sessions/{id}/ws` | WebSocket for terminal, VNC, or RDP |

Send a session token or access key as `Authorization: Bearer …` or `X-Api-Key`.
HTTP Basic username:password also works. Key management requires a password
login (session or Basic), not an access key.
