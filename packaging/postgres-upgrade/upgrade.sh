#!/usr/bin/env bash
# Moves the database in /var/lib/postgresql to this image's PostgreSQL version,
# and exits. The database is copied to /backups first, and put back from that
# copy if the upgrade fails.
set -euo pipefail

stop() {
  echo "$1" >&2
  exit 1
}

cd /var/lib/postgresql
target=${PGTARGET%%.*}

if compgen -G '*/upgrade_in_progress.lock' > /dev/null; then
  stop "An upgrade was cut off. Restore the newest backups/before-postgres-$target-*.tar.gz: see Upgrading PostgreSQL in the docs."
fi

# 17 and older fill the volume itself; newer ones, <version>/docker.
data=.
if [ ! -s PG_VERSION ]; then
  data=$(compgen -G '[0-9]*/docker' | sort -n | tail -n 1) || true
fi
[ -s "$data/PG_VERSION" ] \
  || stop "There is no database in this volume. Check its name with docker volume ls."
version=$(cat "$data/PG_VERSION")
if [ "$version" = "$target" ]; then
  echo "The database is on PostgreSQL $target already."
  exit 0
fi
[ "$version" -lt "$target" ] \
  || stop "The database is PostgreSQL $version, newer than the $target this image upgrades to."

# Left by a running server, or one that was killed. pgautoupgrade would delete
# it and carry on.
[ ! -e "$data/postmaster.pid" ] \
  || stop "PostgreSQL $version didn't shut down. Start it with your previous compose file, run docker compose down, and try again."

umask 077
copy=/backups/before-postgres-$target-$(date -u +%Y-%m-%dT%H%M%SZ).tar.gz
echo "Copying the PostgreSQL $version database to $copy"
if ! tar -czf "$copy.partial" .; then
  rm -f "$copy.partial"
  stop "The copy failed, so nothing was upgraded. Is the disk full?"
fi
mv "$copy.partial" "$copy"

if ! docker-entrypoint.sh postgres; then
  find . -mindepth 1 -delete
  tar -xzf "$copy" \
    || stop "The upgrade failed, and so did putting the database back. It is whole in $copy."
  stop "The upgrade failed. The database is back as it was, on PostgreSQL $version."
fi
echo "The database is on PostgreSQL $target."
