# Exact-pinned local bench image.
# Base = official Frappe bench image. Pinned by DIGEST because the `latest` tag
# is a fast-moving target (it changed twice during setup) — a pinned digest is
# what makes "exact" reproducible. Bump deliberately.
FROM frappe/bench@sha256:411d70c0cb2a1535ad4c63163d70463484f7ba3516825e49591d358e5eb9a9f7

USER root
RUN apt-get update \
  && apt-get install -y --no-install-recommends curl ca-certificates \
  && rm -rf /var/lib/apt/lists/*

# The bench lives on a named Docker volume. Creating the folder here, owned by
# `frappe`, makes Docker seed a fresh volume with frappe:frappe ownership —
# without this the first `bench init` dies with EACCES on a root-owned volume.
RUN mkdir -p /home/frappe/frappe-bench && chown -R frappe:frappe /home/frappe/frappe-bench

# The bench image is Debian 13 and ships a MariaDB 11.4+ CLI client whose --ssl
# now DEFAULTS TO ON, while the dev DB has no certificates. Without this,
# `bench new-site` dies with "TLS/SSL error: SSL is required". Local dev DB on a
# private network — plain TCP is correct.
RUN printf '[client]\nssl=0\nssl-verify-server-cert=0\n' \
      > /etc/mysql/mariadb.conf.d/99-frappe-local.cnf

COPY entrypoint.sh /usr/local/bin/frappe-entrypoint.sh
RUN chmod +x /usr/local/bin/frappe-entrypoint.sh

USER frappe
WORKDIR /home/frappe

ENTRYPOINT ["/usr/local/bin/frappe-entrypoint.sh"]
CMD ["bench", "serve", "--port", "8000"]
