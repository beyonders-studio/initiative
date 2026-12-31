# Moves a self-hoster's database to a newer PostgreSQL (upgrade.sh): the base's
# major version. How to run it is in
# docs/en/running-a-server/backups-and-updates.md.
ARG BASE=pgautoupgrade/pgautoupgrade:18-trixie@sha256:4009d0f1d0c67c15009feacd67cc1922b2dad6a02481e8814952e942cae9fff9
FROM ${BASE}
COPY --chmod=755 upgrade.sh /usr/local/bin/upgrade-postgres
# The owner docker-compose.example.yml makes, and a database every server has.
ENV PGAUTO_ONESHOT=yes POSTGRES_USER=initiative POSTGRES_DB=postgres
ENTRYPOINT ["upgrade-postgres"]
CMD []
