"""A temporary TLS-only PostgreSQL source for the isolated HTTPS acceptance job."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, **kwargs)


if __name__ == "__main__":
    os.umask(0o077)
    path = Path(__file__).resolve().parents[1] / ".runtime/stage"
    if not (path / "acceptance.xlsx").is_file() or (path / "profiles.json").read_text().strip() != "[]":
        sys.exit("Only run after the isolated workbook test on the new stage instance")
    certs = path / "source-tls"
    certs.mkdir()
    subprocess.run(["openssl", "req", "-x509", "-nodes", "-sha256", "-newkey", "rsa:2048",
                    "-days", "2", "-subj", "/CN=edp-stage-source", "-addext",
                    "subjectAltName=DNS:edp-stage-source", "-out", str(certs / "source.crt"),
                    "-keyout", str(certs / "source.key")], stderr=subprocess.PIPE, check=True)
    shutil.copyfile(certs / "source.crt", path / "source-ca.crt")
    os.environ["POSTGRES_PASSWORD"] = secrets.token_hex(28)
    docker("run", "--rm", "-d", "--name", "edp-stage-source", "--network", "edp-stage_default",
           "--network-alias", "mismatched-name", "-e", "POSTGRES_PASSWORD",
           "-v", f"{certs}:/certs:ro", "--entrypoint", "sh", "postgres:17-alpine", "-ec",
           "cp /certs/source.key /certs/source.crt /tmp/; chown postgres /tmp/source.*; "
           "chmod 600 /tmp/source.key; exec docker-entrypoint.sh postgres -c ssl=on "
           "-c ssl_cert_file=/tmp/source.crt -c ssl_key_file=/tmp/source.key")
    for retry in range(45):
        if not subprocess.call(["docker", "exec", "edp-stage-source", "pg_isready", "-U", "postgres",
                                "-h", "127.0.0.1"], stdout=subprocess.DEVNULL):
            break
        time.sleep(1)
    password = secrets.token_hex(28)
    docker("exec", "-i", "edp-stage-source", "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1",
           input=f"""
           CREATE USER inventory_reader PASSWORD '{password}';
           CREATE TABLE inventory(code text, quantity int);
           INSERT INTO inventory VALUES ('001',12),('002',7);
           GRANT SELECT ON inventory TO inventory_reader;
           """.encode())
    # Independent control totals from the source, in a different order than the API.
    with (path / "inventory-control.csv").open("xb") as target:
        docker("exec", "edp-stage-source", "psql", "-X", "-U", "inventory_reader", "-d", "postgres",
               "-v", "ON_ERROR_STOP=1", "-c", "COPY (SELECT code AS dimension, sum(quantity) AS stock "
               "FROM inventory GROUP BY code ORDER BY code DESC) TO STDOUT WITH CSV HEADER", stdout=target)
    profile = dict(id="external", name="库存库", database="postgres", schema="public",
                   host="edp-stage-source", port=5432, user="inventory_reader", passwordEnv="INVENTORY_PASSWORD",
                   tables=dict(inventory=dict(name="库存", columns=dict(code="text", quantity="int4"))))
    (path / "profiles.json").write_text(json.dumps([profile, dict(profile, id="wrong-host", host="mismatched-name")]))
    (path / "intake.env").write_text(f"INVENTORY_PASSWORD={password}\n", encoding="ascii")
