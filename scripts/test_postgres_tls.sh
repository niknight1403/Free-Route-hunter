#!/usr/bin/env bash
# Disposable, local, TLS-verified PostgreSQL. No external service or account.
set -euo pipefail
umask 077
work="$(mktemp -d)"
name="frh-test-$(openssl rand -hex 6)"
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=FRH ephemeral test CA' -keyout "$work/ca.key" -out "$work/ca.crt" >/dev/null 2>&1
openssl req -new -newkey rsa:2048 -nodes -subj '/CN=localhost' -keyout "$work/server.key" -out "$work/server.csr" >/dev/null 2>&1
printf 'subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n' > "$work/ext"
openssl x509 -req -in "$work/server.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" -CAcreateserial -days 1 -extfile "$work/ext" -out "$work/server.crt" >/dev/null 2>&1
password="$(openssl rand -hex 24)"
docker run -d --name "$name" -p 127.0.0.1::5432 -e "POSTGRES_PASSWORD=$password" -e POSTGRES_DB=frh_test postgres:16 >/dev/null
for attempt in $(seq 1 60); do
  if docker exec "$name" pg_isready -U postgres -d frh_test >/dev/null 2>&1; then break; fi
  sleep 1
done
# Ensure final TCP listener, not the temporary init server, is ready.
for attempt in $(seq 1 60); do
  if docker exec "$name" pg_isready -h 127.0.0.1 -U postgres -d frh_test >/dev/null 2>&1; then break; fi
  sleep 1
done
docker exec "$name" pg_isready -h 127.0.0.1 -U postgres -d frh_test
docker cp "$work/server.key" "$name:/tmp/frh-server.key"
docker cp "$work/server.crt" "$name:/tmp/frh-server.crt"
docker exec -u root "$name" sh -ec 'chown postgres:postgres /tmp/frh-server.key /tmp/frh-server.crt; chmod 600 /tmp/frh-server.key'
docker exec -u postgres "$name" psql -v ON_ERROR_STOP=1 -d frh_test -c "ALTER SYSTEM SET ssl_cert_file = '/tmp/frh-server.crt'"
docker exec -u postgres "$name" psql -v ON_ERROR_STOP=1 -d frh_test -c "ALTER SYSTEM SET ssl_key_file = '/tmp/frh-server.key'"
docker exec -u postgres "$name" psql -v ON_ERROR_STOP=1 -d frh_test -c "ALTER SYSTEM SET ssl = 'on'"
docker restart "$name" >/dev/null
port="$(docker port "$name" 5432/tcp | cut -d: -f2)"
export ROUTER_TEST_POSTGRES_DSN="host=localhost port=$port dbname=frh_test user=postgres password=$password sslrootcert=$work/ca.crt sslmode=verify-full"
for attempt in $(seq 1 60); do
  if python -c 'import os,psycopg; c=psycopg.connect(os.environ["ROUTER_TEST_POSTGRES_DSN"],connect_timeout=1); assert c.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone() == (True,); c.close()' >/dev/null 2>&1; then break; fi
  sleep 1
done
python -c 'import os,psycopg; c=psycopg.connect(os.environ["ROUTER_TEST_POSTGRES_DSN"],connect_timeout=5); assert c.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone() == (True,); c.close()'
python -m pytest -q tests/test_postgres_state.py -rs
