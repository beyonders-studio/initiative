---
icon: lucide/save
---

# Backups & updates

Running your own server comes with two chores: keeping a copy of everything, and keeping current. Neither takes long, and both matter far more than they feel like they do, right up until the afternoon one of them matters enormously.

## What to back up

| What | Where it is | Why |
|---|---|---|
| The database | Dumped every day into `./backups` beside the compose file | Every project, task, comment, document and setting, and the logins and per-community roles they're granted to |
| Uploads | `./uploads` beside the compose file, unless they're in [object storage](object-storage.md) | Every file people attached or uploaded |
| `SECRET_KEY` | Your `.env` | Without it, a restored database can't read what it encrypted |

Copy `./backups` and `./uploads` somewhere that isn't the server, on a schedule. Keep `SECRET_KEY` somewhere safe and separate, with your other secrets. An export Initiative wrote to `EXPORT_DESTINATION_DIR` is yours to collect too; Initiative never deletes it.

On a [native package](native-packages.md), the dumps are in `/var/lib/initiative/backups`, the uploads in `/var/lib/initiative/uploads`, and the settings, `SECRET_KEY` included, in `/etc/initiative/server.env`.

### The database

Initiative dumps its own database once a day and keeps the newest 14. The first dump is taken within an hour of starting. Each one is a gzipped SQL file named for when it was taken, in UTC, such as `initiative-2026-11-07T030412Z.sql.gz`, and only the user Initiative runs as can read it.

A dump holds the server's roles, the logins and per-community roles Initiative grants its database to, and then that one database. Other databases on the same PostgreSQL server aren't in it. It takes a consistent snapshot while Initiative runs, so there's no need to stop anything. It leaves out the roles' passwords: Initiative sets its logins' passwords again when it starts. It still holds everything people wrote, so keep it as safe as `SECRET_KEY`.

| Variable | Accepted values | Default | What it does |
|---|---|---|---|
| `BACKUPS_DIR` | A folder | `backups`, which is `/app/backups` in the image | Where the dumps go. Initiative never makes this folder. |
| `DATABASE_BACKUPS_KEPT` | A whole number, 0 or more | `14` | How many dumps to keep. `0` turns the daily dump off, for a server you back up another way. Read at start. |
| `DATABASE_URL_BACKUP` | A database URL | Made from `DATABASE_URL` | The login the dump runs as. Set it only when you [name the logins yourself](installation.md#naming-the-logins-yourself); without it, a server with named logins takes no daily dump. |

The compose file mounts `./backups` at `/app/backups`. Without that line, there's no folder to write to, so Initiative takes no dump and tells the platform's owners once, in the bell, which line to add under the `initiative` service's `volumes`:

```yaml
      - ./backups:/app/backups
```

The image has no `/app/backups` of its own, so a dump never lands inside the container to vanish the next time it's recreated.

When a dump fails, the platform's owners get one bell notice carrying PostgreSQL's error. Initiative tries again a day later and says nothing more while the trouble lasts. The next dump that works takes the notice out of the bell, so a later failure is told again. The details:

| What | How it goes |
|---|---|
| When | Initiative looks every hour and dumps once the last attempt is 23.5 hours old, whether that attempt worked or not. |
| Several copies of Initiative | They take turns on a lock in the database, so a shared folder gets one dump a day. |
| A table another statement holds | The dump waits up to 10 minutes for it, then fails. A migration that changes a table waits for a dump in progress. |
| A dump cut short | It's written under a hidden name ending `.partial` and renamed when finished, so a half-written dump is never one of the 14. The next attempt deletes it. |
| The login | `app_backup`, which reads every table and writes none. With one `DATABASE_URL`, Initiative makes it at every start, its password derived from `SECRET_KEY`. |
| The client | The image carries PostgreSQL 19's `pg_dump` and `pg_dumpall`. They have to be the server's major version or newer, so they dump 17, 18 and 19. |

On a [native package](native-packages.md), the package makes `/var/lib/initiative/backups`, owned by the `initiative` account with mode `0750`, and depends on the system's PostgreSQL client: PostgreSQL 19's on Alpine, and Debian 13's own, which is 17. To dump a newer server from Debian, install its client, such as `postgresql-client-19`, from the [PostgreSQL apt repository](https://www.postgresql.org/download/linux/debian/); Debian runs the newest client installed.

For a dump right now, say before an update, run this from the folder with your compose file, with the user and database the compose file uses (`initiative`, unless you set `POSTGRES_USER` or `POSTGRES_DB`). It takes what a daily dump takes, and lands beside the compose file rather than in `./backups`, so the daily dumps never count it among their 14:

```bash
{ docker compose exec -T db pg_dumpall -U initiative --roles-only --no-role-passwords
  docker compose exec -T db pg_dump -U initiative --create initiative
} | gzip > initiative-$(date +%F).sql.gz
```

### Uploads

From the same folder, with `sudo` in front if the folder belongs to the container's user rather than yours:

```bash
tar -czf uploads-$(date +%F).tar.gz uploads
```

With [S3-compatible storage](object-storage.md), back up the bucket with your store's own versioning or replication. With [stored files encrypted](object-storage.md#encrypting-stored-files) under `local`, the copies open only with the same `SECRET_KEY`.

## Restoring

Restore a backup once, on another machine or a VM, so you know it works before the day you need it. Into a fresh setup with the same compose file and the same `.env`:

1. Start only the database:

    ```bash
    docker compose up -d db
    ```

2. Put the database back, roles and all:

    ```bash
    gunzip -c backups/initiative-2026-11-07T030412Z.sql.gz | docker compose exec -T db psql -U initiative -d postgres
    ```

    For a dump you took yourself, give its name instead, such as `initiative-2026-11-07.sql.gz`.

    It says role `initiative` and database `initiative` already exist, which is fine: the compose file made both when the database first started, with the password in `.env`, which is why the restore wants the same `.env`.

3. Put the uploads back beside the compose file:

    ```bash
    tar -xzf uploads-2026-11-07.tar.gz
    ```

4. Start Initiative:

    ```bash
    docker compose up -d
    ```

At start, Initiative sets its logins' passwords again from `SECRET_KEY` and repairs any grant the restore didn't bring back, then runs whatever migrations the image is newer than. An image older than the backup refuses to start and says so (see [If it won't start](#if-it-wont-start)).

## Updating

```bash
docker compose pull
docker compose up -d
```

Back up first. It's one command and the cheapest insurance you'll ever buy.

Migrations run by themselves at start, before Initiative serves anything. Copies starting together take turns, so only one runs them. Migrations only go forward: going back to an older version means restoring the backup you took before updating.

A database from a release older than 0.75.0 first needs one start on 0.75.0 or a later release older than the one you're updating to, such as `ghcr.io/beyonders-studio/initiative:0.75.2`, and then the new one. The start-up message says which if that's you.

Initiative follows semantic versioning, and the [changelog](https://github.com/beyonders-studio/initiative/blob/main/CHANGELOG.md) lists what changed in each release. Which tag to follow (`latest`, `stable`, or a pinned version) is under [Docker images](installation.md#docker-images).

### Upgrading PostgreSQL

You can skip this for as long as your version is one Initiative is [tested on](installation.md#what-the-compose-file-runs). `docker compose pull` never moves your database to another PostgreSQL version, and a new server starts on the right one.

PostgreSQL won't start on data an older version wrote, so moving up takes one command. From the folder with your compose file:

1. Stop everything, with the compose file you have now:

    ```bash
    docker compose down
    ```

2. Find the database's volume. It's named after the folder, such as `initiative_postgres_data`:

    ```bash
    docker volume ls -q | grep postgres_data
    ```

3. Upgrade it, with your volume's name in the first `-v`:

    ```bash
    docker run --rm --network none \
      -v initiative_postgres_data:/var/lib/postgresql \
      -v "$PWD/backups:/backups" \
      ghcr.io/beyonders-studio/initiative:postgres-upgrade-18
    ```

    If you set `POSTGRES_USER` in `.env`, add `-e POSTGRES_USER=` and its value before the image's name.

4. Take the new [`docker-compose.example.yml`](https://github.com/beyonders-studio/initiative/blob/main/docker-compose.example.yml) in place of yours. If you've changed yours, set two lines under `db` instead: `image: postgres:18`, and `- postgres_data:/var/lib/postgresql` under `volumes`, without the `/data` it had on the end.

5. Start it:

    ```bash
    docker compose up -d
    ```

Step 3 copies the database's folder to `./backups` first, as `before-postgres-18-2026-12-31T201500Z.tar.gz`, then upgrades it and rebuilds the indexes. It needs free disk space for that copy, and takes longer the more you store. Initiative never deletes the copy, so delete it yourself once you're happy. It holds everything the database does, so keep it as safe as a dump.

If step 3 stops, the last line says why:

| It says | What to do |
|---|---|
| There is no database in this volume | Check the volume's name. Docker made an empty volume under the name you typed, which you can remove with `docker volume rm`. |
| The copy failed | Free some disk space and run it again. Your database wasn't touched. |
| The upgrade failed. The database is back as it was | Run `docker compose up -d` with your current compose file to go on using the older version. The lines above the message say what PostgreSQL refused. |
| The upgrade failed, and so did putting the database back | [Go back](#going-back-to-the-older-postgresql) from the copy it names. |
| PostgreSQL didn't shut down | Start your compose file, run `docker compose down`, and try again. |
| An upgrade was cut off | The machine stopped partway. [Go back](#going-back-to-the-older-postgresql), then try again. |
| The database is newer than this image upgrades to | Use a compose file that names its version or a newer one. PostgreSQL doesn't go backwards. |

#### Going back to the older PostgreSQL

This puts the database back as it was when the copy was taken. Anything added since is lost. Run `docker compose down`, then this, with your volume's name and the copy's own name:

```bash
docker run --rm --network none \
  -v initiative_postgres_data:/var/lib/postgresql \
  -v "$PWD/backups:/backups" \
  --entrypoint bash ghcr.io/beyonders-studio/initiative:postgres-upgrade-18 -c \
  'gzip -t "$0" && find . -mindepth 1 -delete && tar -xzf "$0"' \
  /backups/before-postgres-18-2026-12-31T201500Z.tar.gz
```

Then put your previous compose file back and run `docker compose up -d`.

#### If the database isn't in our compose file

| Your setup | What to do |
|---|---|
| Extra PostgreSQL extensions | Upgrade it yourself: this image carries only the ones PostgreSQL ships with. |
| Your own PostgreSQL server, or the one beside a [native package](native-packages.md) | Upgrade it with your system's tools, such as `pg_upgradecluster` on Debian. Stop Initiative first. |
| A managed database | Use your provider's upgrade. Stop Initiative first. |

### Knowing what's running

| Where | What it says |
|---|---|
| `/api/v1/version` | `{"version": "0.78.0"}` |
| The version in the sidebar's footer | Opens **Version Information**: the version running, the newest release, **Update available** or **Up to date**, and the changelog |

The newest release comes from the project's GitHub releases, asked once every 6 hours and shared by everybody on your server. A server that can't reach GitHub shows it as **Unavailable** and asks again 15 minutes later.

When the server is updated, people with the app open are told a new version is ready and reload into it.

### The phone and desktop apps

The apps take the web part of each release from your server, so updating the server updates them on their next launch, with no app store involved. Each update is signed by the project, and an app accepts only a signed one. An image you built yourself carries none, so the apps stay on the version they have and say so.

Now and then a release changes the apps' native part too. The server then tells an app that's too old to update from its store or the release's APK (or, on a computer, the latest desktop download), and the app keeps its current version until it's updated. The phone apps and the desktop app each have their own minimum, so a change to one never makes the other's users reinstall.

## If it won't start

It's rare, and recoverable. First, read the end of the log:

```bash
docker compose logs initiative | tail -n 40
```

If the last thing it says is a message framed in lines of `=` telling you what to do, that message is the whole answer. The usual ones:

| Message | What to do |
|---|---|
| `This image is older than the database.` | Start the release that last upgraded the database, or a newer one. If it keeps starting the old image after a pull, look for a container left behind by an unfinished upgrade (Compose renames it to `<12 hex characters>_initiative`), remove it, and run `docker compose up -d` again. |
| `This database is from before v0.75.0` | Start once on the release it names first, as above. |
| `DATABASE_URL_ADMIN connects as …, which does not hold the BYPASSRLS attribute.` | Give Initiative its owner connection and restart, or run the `ALTER ROLE` it prints as a superuser. |

A setting that stops it starting is named too, with the reason and without its value.

Otherwise, find the report it wrote. The log is one JSON object per line and the container keeps retrying, so there may be several. This prints the most recent as plain text, and needs `jq`, which your package manager has:

```bash
docker compose logs --no-log-prefix initiative \
  | grep 'Initiative could not start' | tail -n 1 | jq -r .msg
```

It lists the version, how the database is set up, the PostgreSQL version, where the migrations stopped, and the error. The passwords and keys the server is configured with are taken out, but read it over before you post it. Then paste it into [an issue](https://github.com/beyonders-studio/initiative/issues).

The fix is almost always a newer release, which picks up exactly where this one stopped. Going back to the older version means restoring the backup you took before updating. You took one. It was one command.
