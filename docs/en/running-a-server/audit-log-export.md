---
icon: lucide/file-clock
---

# Audit log export

A community's superadmins can export what the [audit log](configuration.md#standard-output) recorded about their community, from its **Data** tab. Initiative writes that log and keeps no copy of it, so the export is made by a second container, the exporter, which reads the entries back out of wherever you keep them.

## What you need

- **A log store that answers Loki's `query_range` API**, holding the server's audit lines. An export reaches as far back as the store does.
- **An SMTP server**, to send the person who asked their link.
- **A second container** from the Initiative image, the same version as the app.
- **A route in your proxy**, so `/audit-exports/` on your domain reaches it.

## Set it up

1. Add the exporter to your compose file, beside `initiative`:

    ```yaml
      audit-exporter:
        image: ghcr.io/beyonders-studio/initiative:latest
        restart: unless-stopped
        command: ["python", "-m", "app.audit_export"]
        volumes:
          - ./audit-exports:/app/audit-exports
        environment:
          DATABASE_URL: postgresql+asyncpg://${POSTGRES_USER:-initiative}:${POSTGRES_PASSWORD}@db:5432/${POSTGRES_DB:-initiative}
          SECRET_KEY: ${SECRET_KEY}
          APP_URL: ${APP_URL}
          AUDIT_EXPORT_APP_URL: http://initiative:8173
          AUDIT_LOG_QUERY_URL: http://loki:3100
          SMTP_HOST: smtp.example.com
          SMTP_USERNAME: initiative
          SMTP_PASSWORD: ${SMTP_PASSWORD}
          SMTP_FROM_ADDRESS: initiative@example.com
        depends_on:
          initiative:
            condition: service_started
        ports:
          - "8174:8174"
    ```

2. Send `/audit-exports/` to port 8174 in your proxy. In Caddy:

    ```text
    initiative.example.com {
        handle /audit-exports/* {
            reverse_proxy localhost:8174
        }
        handle {
            reverse_proxy localhost:8173
        }
    }
    ```

    In nginx, inside the same `server` block:

    ```nginx
    location /audit-exports/ {
        proxy_pass http://127.0.0.1:8174;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    ```

3. Set `AUDIT_EXPORT_ENABLED=true` on the `initiative` service, and run `docker compose up -d`.
4. Under **Operator dashboard → Communities → Manage → Features**, turn on **Audit log export** for each community that should have it. Every community starts with it off. Where a billing service sets each community's plan, the plan decides.

`GET /healthz` on port 8174 answers `200` while the exporter runs. It stops at the start, naming the setting, when a required one is missing.

## Settings

`AUDIT_EXPORT_ENABLED` is the app's. The rest are the exporter's.

| Variable | Accepted values | Default | What it does |
|---|---|---|---|
| `AUDIT_EXPORT_ENABLED` | `true` or `false` | `false` | Offer the export in the app. Off, nobody sees it and requests are refused. |
| `APP_URL` | The app's own `APP_URL` | Required | Where the emailed link points. |
| `AUDIT_EXPORT_APP_URL` | A URL | `APP_URL` | Where the exporter reaches the app, to ask who is signed in. |
| `AUDIT_LOG_QUERY_URL` | A URL | Required | The log store. The exporter requests `/loki/api/v1/query_range` under it. |
| `AUDIT_LOG_QUERY_SELECTOR` | A LogQL stream selector | `{stream="audit"}` | Which lines in the store are this server's audit lines. Narrow it when the store holds more than one server's. |
| `AUDIT_LOG_QUERY_TOKEN` | Text | Unset | A bearer token sent to the store. |
| `AUDIT_EXPORT_DIR` | A directory | `/app/audit-exports` | Where files wait to be downloaded, with the exporter's own record. Keep it across restarts. |
| `SMTP_HOST`, `SMTP_FROM_ADDRESS` | As in [Email](email.md) | Required | The mail server. The exporter can't read the ones saved in the app. |
| `SMTP_PORT` | A port | `587`, or `465` with `SMTP_SECURE=true` | |
| `SMTP_SECURE`, `SMTP_REJECT_UNAUTHORIZED` | `true` or `false` | `false`, `true` | |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | Text | Unset | |
| `BEHIND_PROXY`, `FORWARDED_ALLOW_IPS` | As for the [app](configuration.md#running-behind-a-reverse-proxy) | `false`, private addresses | |

The exporter works out its database login and the key that reads email addresses from `DATABASE_URL` and `SECRET_KEY`, then restarts itself without either. After [changing `SECRET_KEY`](configuration.md#changing-the-secret-key), restart it with the new one.

??? techspec "Without giving it the secret key"
    Give the exporter these two and leave out `DATABASE_URL` and `SECRET_KEY`:

    | Variable | Value |
    |---|---|
    | `DATABASE_URL_AUDIT_EXPORT` | A connection as `app_audit_exporter`. When you [name the logins yourself](installation.md#naming-the-logins-yourself), set the same URL on the app, which makes the login. |
    | `AUDIT_EXPORT_EMAIL_KEY` | The key email addresses are encrypted with. |

    Print the second from the app's container:

    ```bash
    docker compose exec -T initiative python -c "import os; from app.core.key_derivation import derive_fernet_key as k; print(k(b'email', os.environ['SECRET_KEY']).decode())"
    ```

## What happens to a request

1. The app records it. The exporter checks for new ones every 15 seconds. One that ends less than 10 minutes ago waits until it's 10 minutes old, so the store holds its last entries.
2. The exporter reads the community's current superadmins from the database, and checks that whoever asked has held the seat, with the same email address, for 3 days by its own record. On its first start it counts everybody who already holds a seat.
3. It reads the entries from the store, a day at a time, and writes a CSV or JSON Lines file with names in place of ids.
4. It emails the person who asked a link, and tells the community's other superadmins that an export was made, along with anyone who held the seat in the last 3 days.
5. The link opens only for the person who asked, signed in, while they're a superadmin. It works until the file is deleted after 7 days.

An export holds only entries that name the community, so account sign-ins, which name none, aren't in it. It also leaves out entries kept for platform safety or legal reasons: held content, moderation, evidence, and break-glass access. They all stay in your log. Asking for an export, finishing one and downloading one are each an audit entry.

`app_audit_exporter` reads the names, seats and encrypted email addresses it needs, and writes only how each request went. The app has no address or credentials for the store.
