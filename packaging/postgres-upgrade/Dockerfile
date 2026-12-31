# docker-compose.example.yml's db-upgrade service (upgrade.sh). The base's major
# version is the one it upgrades to.
ARG BASE=pgautoupgrade/pgautoupgrade:18-trixie@sha256:4009d0f1d0c67c15009feacd67cc1922b2dad6a02481e8814952e942cae9fff9
FROM ${BASE}
COPY --chmod=755 upgrade.sh /usr/local/bin/upgrade-postgres
ENV PGAUTO_ONESHOT=yes
ENTRYPOINT ["upgrade-postgres"]
CMD []
