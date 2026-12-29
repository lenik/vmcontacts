# vmcontacts.1 — production instance (s1)

Port base **1798** (`naan -pwm vmcontacts`).

| Service | HTTP | HTTPS |
| --- | --- | --- |
| backend | 7798 | 7799 |
| web | 9798 | 9799 |

Prefer `https://HOST:9799/` for the UI and API.

```bash
make up
make addr
```
