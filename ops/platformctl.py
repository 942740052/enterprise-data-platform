"""Independent HTTPS deployment. Requires Docker Compose v2, Python 3.10+ and OpenSSL."""
import argparse
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import subprocess
import sys
from urllib.parse import urlsplit
from urllib.request import urlopen
import uuid


ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
PASSWORDS = ("POSTGRES_PASSWORD", "IDENTITY_PASSWORD", "WAREHOUSE_READER_PASSWORD",
             "WAREHOUSE_WRITER_PASSWORD", "PLATFORM_DB_PASSWORD", "RELEASE_WORKER_PASSWORD", "PROVISION_SECRET")
ACCOUNT = r"[a-z][a-z0-9_-]{2,47}"
DATABASES = ("platform", "warehouse", "identity_store")
SETTINGS = ("live.env", "intake.env", "sources.env", "profiles.json", "platform-realm.json",
            "server.crt", "server.key", "source-ca.crt", "reader.secret")
WRITERS = ("frontend", "scheduler", "backfill-worker", "release-worker", "backend", "keycloak")


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(part)
    return checksum.hexdigest()


def temporary():
    return "Aa1!" + secrets.token_urlsafe(24)


def realm(values, email, password, reader_secret):
    # Reuse the browser's protocol mapper only. Never import development clients or users.
    template = json.loads((ROOT / "infra/keycloak/platform-realm.json").read_text(encoding="utf-8"))
    web = next(c for c in template["clients"] if c["clientId"] == "platform-web")
    origin = values["EDP_ORIGIN"]
    web.update(rootUrl=origin, redirectUris=[origin + "/*"], webOrigins=[origin])
    web["attributes"]["post.logout.redirect.uris"] = "+"
    service = "platform-provision"
    reader = dict(clientId="platform-reader", enabled=True, protocol="openid-connect",
                  publicClient=False, clientAuthenticatorType="client-secret", secret=reader_secret,
                  standardFlowEnabled=False, directAccessGrantsEnabled=False, serviceAccountsEnabled=True,
                  fullScopeAllowed=False, protocolMappers=web["protocolMappers"])
    return dict(realm="platform", enabled=True, displayName="数据中台", loginTheme="platform",
                internationalizationEnabled=True, supportedLocales=["zh-CN", "en"], defaultLocale="zh-CN",
                registrationAllowed=False, sslRequired="external", bruteForceProtected=True,
                passwordPolicy="length(12) and digits(1) and upperCase(1) and lowerCase(1) and notUsername",
                clients=[web, reader, dict(clientId=service, enabled=True, protocol="openid-connect",
                                   publicClient=False, clientAuthenticatorType="client-secret",
                                   secret=values["PROVISION_SECRET"], standardFlowEnabled=False,
                                   directAccessGrantsEnabled=False, serviceAccountsEnabled=True)],
                users=[dict(username="platform-owner", id=values["OWNER_ID"], enabled=True,
                            firstName="平台", lastName="管理员", email=email, requiredActions=["UPDATE_PASSWORD"],
                            credentials=[dict(type="password", value=password, temporary=True)]),
                       dict(username="service-account-platform-reader", id=values["READER_ID"], enabled=True,
                            serviceAccountClientId="platform-reader"),
                       dict(username="service-account-" + service, enabled=True, serviceAccountClientId=service,
                            clientRoles={"realm-management": ["manage-users", "query-users", "view-users"]})])


def check_email(email):
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        sys.exit("Invalid email")


def initialize(args, path):
    url = urlsplit(args.origin)
    host = url.hostname or ""
    port = url.port if url.port is not None else 443
    authority = host if port == 443 else f"{host}:{port}"
    if (args.origin != "https://" + authority or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", host)
            or not 1 <= port <= 65535):
        sys.exit("Expected an HTTPS origin, e.g. https://localhost:8443 (no trailing slash)")
    check_email(args.email)
    if (ipaddress.IPv4Address(args.bind) != ipaddress.IPv4Address("127.0.0.1") or host != "localhost"):
        if not args.cert or host == "localhost" or not args.email or args.email.endswith(".invalid"):
            sys.exit("External deployment requires --cert, --key, a real hostname and --email")
    if bool(args.cert) != bool(args.key):
        sys.exit("Provide both --cert and --key")
    ensure_unused(args.instance)
    values = dict(EDP_INSTANCE=args.instance, EDP_HOST=host, EDP_PORT=str(port), EDP_BIND=args.bind,
                  EDP_ORIGIN=args.origin, EDP_AUTHORITY=authority, OWNER_ID=str(uuid.uuid4()), READER_ID=str(uuid.uuid4()))
    values.update({key: secrets.token_hex(32) for key in PASSWORDS})
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    path.mkdir(mode=0o700)
    crt = path / "server.crt"
    key = path / "server.key"
    if args.cert:
        shutil.copyfile(args.cert, crt)
        shutil.copyfile(args.key, key)
    else:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-sha256",
                        "-days", "365", "-subj", "/CN=localhost", "-addext",
                        "subjectAltName=DNS:localhost,IP:127.0.0.1", "-out", str(crt), "-keyout", str(key)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(crt, key, password="")
    subprocess.run(["openssl", "x509", "-in", str(crt), "-noout", "-checkend", "86400"], check=True)
    if args.cert:
        subprocess.run(["openssl", "verify", "-partial_chain", "-trusted", str(crt),
                        "-verify_hostname", host, str(crt)], check=True)
    initial = temporary()
    (path / "platform-owner.initial").write_text(initial + "\n", encoding="ascii")
    (path / "live.env").write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="ascii")
    (path / "sources.env").write_text("PLATFORM_DATASETS=\n", encoding="ascii")
    (path / "intake.env").write_text("", encoding="ascii")
    (path / "profiles.json").write_text("[]\n", encoding="ascii")
    (path / "source-ca.crt").write_text("", encoding="ascii")
    reader_secret = secrets.token_hex(32)
    (path / "reader.secret").write_text(reader_secret + "\n", encoding="ascii")
    registration = realm(values, args.email, initial, reader_secret)
    (path / "platform-realm.json").write_text(json.dumps(registration), encoding="ascii")
    for filename in ("platform-realm.json", "profiles.json", "source-ca.crt"):
        (path / filename).chmod(0o644)  # Container UIDs. Parent remains private on the host.
    print(f"Private installation files in {path}. Sign in as platform-owner and change the initial password.")


class Deployment:
    def __init__(self, instance):
        self.path = RUNTIME / instance
        env = self.path / "live.env"
        if not env.is_file():
            sys.exit("Initialize the instance first")
        self.values = dict(line.split("=", 1) for line in env.read_text(encoding="utf-8").splitlines()
                           if line and not line.startswith("#"))
        if self.values.get("EDP_INSTANCE") != instance:
            sys.exit("Instance directory and settings mismatch")
        self.command = ["docker", "compose", "--project-name", "edp-" + instance,
                        "--env-file", str(env), "-f", "compose.live.yaml"]

    def run(self, *args, **kwargs):
        env = {k: v for k, v in os.environ.items() if k not in self.values and not k.startswith("COMPOSE_")
               and k != "PLATFORM_ALERT_WEBHOOK"}
        return subprocess.run(self.command + list(args), cwd=ROOT, env=env, check=True, **kwargs)

    def provision(self, action, **kwargs):
        self.run("run", "--rm", "-T", "--no-deps", "provision",
                 input=json.dumps(dict(action=action, **kwargs)).encode())

    def up(self):
        if (self.path / "restoring").exists():
            sys.exit("Incomplete restore. Use another empty instance.")
        self.run("up", "--build", "-d", "--wait", "--wait-timeout", "240")
        self.provision("bootstrap")
        self.check()

    def check(self):
        origin = self.values["EDP_ORIGIN"]
        ctx = ssl.create_default_context()
        ctx.load_verify_locations(cafile=str(self.path / "server.crt"))
        def get(url):
            with urlopen(url, context=ctx, timeout=12) as response:
                return json.load(response)
        issuer = origin + "/auth/realms/platform"
        if (get(origin + "/actuator/health").get("status") != "UP" or
                get(issuer + "/.well-known/openid-configuration").get("issuer") != issuer):
            sys.exit("Health or OIDC issuer verification failed")
        running = set(self.run("ps", "--status", "running", "--services",
                               stdout=subprocess.PIPE, text=True).stdout.split())
        missing = {"postgres", *WRITERS} - running
        if missing:
            sys.exit("Not running: " + ", ".join(sorted(missing)))
        self.check_schedule()
        print(f"HTTPS, API and identity verified at {origin}")

    def check_schedule(self):
        domains = set(self.run("exec", "-T", "postgres", "psql", "-U", "platform_root",
                               "-d", "platform", "-Atc", "SELECT DISTINCT w.slug FROM workspace w "
                               "JOIN metric_dataset d ON d.workspace_id=w.id", stdout=subprocess.PIPE,
                               text=True).stdout.split())
        enabled = set(self.run("exec", "-T", "scheduler", "printenv", "PLATFORM_DATASETS",
                               stdout=subprocess.PIPE, text=True).stdout.strip().split(",")) - {""}
        if domains - enabled:
            print("Manual pipelines only (not in PLATFORM_DATASETS): " + ", ".join(sorted(domains - enabled)))
        if enabled - domains:
            sys.exit("Scheduler has unregistered domains: " + ", ".join(sorted(enabled - domains)))

    def user(self, args):
        if (not re.fullmatch(ACCOUNT, args.username) or args.username.startswith("service-account-")
                or args.username in ("platform-reader", "platform-provision")):
            sys.exit("Invalid username")
        if args.email:
            check_email(args.email)
        password = temporary()
        self.provision(args.action, username=args.username, password=password, email=args.email)
        dest = self.path / (args.username + ".initial")
        dest.write_text(password + "\n", encoding="ascii")
        print(f"One-time password written to {dest}")

    def backup(self):
        running = set(self.run("ps", "--status", "running", "--services",
                               stdout=subprocess.PIPE, text=True).stdout.split())
        if running != {"postgres", *WRITERS}:
            sys.exit("Start the deployment and wait for any one-off jobs to finish before backup")
        target = self.path / "backups" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        target.mkdir(parents=True, exist_ok=False)
        try:
            self.run("stop", "-t", "30", *WRITERS)
            for db in DATABASES:
                with (target / (db + ".dump")).open("xb") as stream:
                    self.run("exec", "-T", "postgres", "pg_dump", "-U", "platform_root",
                             "-Fc", "-d", db, stdout=stream)
            for name in SETTINGS:
                shutil.copyfile(self.path / name, target / name)
            files = {p.name: digest(p) for p in target.iterdir()}
            (target / "manifest.json").write_text(json.dumps(files, indent=2), encoding="ascii")
        finally:
            self.run("up", "-d", "--no-build", "--wait", "--wait-timeout", "240")
        self.check()
        print(f"Backup includes confidential configuration. Store it securely: {target}")


def ensure_unused(instance):
    path = RUNTIME / instance
    project = "edp-" + instance
    volumes = subprocess.check_output(["docker", "volume", "ls", "-q"], text=True).splitlines()
    containers = subprocess.check_output(["docker", "ps", "-aq", "--filter",
                                          "label=com.docker.compose.project=" + project], text=True)
    if path.exists() or project + "_pgdata" in volumes or containers.strip():
        sys.exit("Instance files, volume or containers already exist. Reuse original settings or restore to a new name.")


def restore(instance, source):
    ensure_unused(instance)
    path = RUNTIME / instance
    manifest = json.loads((source / "manifest.json").read_text(encoding="ascii"))
    expected = {*SETTINGS, *(db + ".dump" for db in DATABASES)}
    if set(manifest) != expected or any(digest(source / name) != manifest[name] for name in expected):
        sys.exit("Incomplete or corrupt backup")
    path.mkdir(mode=0o700, parents=True)
    marker = path / "restoring"
    marker.touch()
    for name in SETTINGS:
        shutil.copyfile(source / name, path / name)
    for name in ("platform-realm.json", "profiles.json", "source-ca.crt"):
        (path / name).chmod(0o644)
    env = path / "live.env"
    env.write_text(re.sub(r"(?m)^EDP_INSTANCE=.*$", "EDP_INSTANCE=" + instance,
                          env.read_text(encoding="utf-8")), encoding="utf-8")
    app = Deployment(instance)
    app.run("up", "-d", "--wait", "--wait-timeout", "150", "postgres")
    app.run("run", "--no-deps", "--rm", "-T", "warehouse-init")
    for db in DATABASES:
        with (source / (db + ".dump")).open("rb") as stream:
            app.run("exec", "-T", "postgres", "pg_restore", "-U", "platform_root", "--clean",
                    "--if-exists", "--exit-on-error", "--single-transaction", "-d", db, stdin=stream)
    marker.unlink()
    print(f"Restored private databases for {instance}. Stop the old deployment before starting the new one.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", default="live")
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init")
    init.add_argument("--origin", default="https://localhost:8443")
    init.add_argument("--email", default="owner@example.invalid")
    init.add_argument("--bind", default="127.0.0.1")
    init.add_argument("--cert", type=Path)
    init.add_argument("--key", type=Path)
    for action in ("up", "status", "stop", "backup"):
        commands.add_parser(action)
    commands.add_parser("restore").add_argument("backup", type=Path)
    commands.add_parser("run").add_argument("workspace", choices=["retail", "techops"])
    for action in ("add-user", "reset-password"):
        user = commands.add_parser(action)
        user.add_argument("username")
        user.add_argument("--email", required=action == "add-user")
    domain = commands.add_parser("apply-domain")
    domain.add_argument("workspace", choices=["retail", "techops"])
    domain.add_argument("--scopes", nargs="+", required=True)
    args = parser.parse_args()
    if not re.fullmatch("[a-z][a-z0-9-]{0,29}", args.instance):
        sys.exit("Invalid instance name")
    if args.action == "init":
        initialize(args, RUNTIME / args.instance)
        return
    if args.action == "restore":
        restore(args.instance, args.backup)
        return
    app = Deployment(args.instance)
    if args.action == "up":
        app.up()
    elif args.action == "status":
        app.run("ps")
        app.check()
    elif args.action == "stop":
        app.run("stop")
    elif args.action == "backup":
        app.backup()
    elif args.action == "run":
        app.run("run", "--rm", "--no-deps", "-T", "pipeline", "run", args.workspace)
    elif args.action == "apply-domain":
        if not all(re.fullmatch(r"[\w.-]{1,64}", s) for s in args.scopes):
            sys.exit("Invalid scope")
        app.provision(args.action, workspace=args.workspace, scopes=args.scopes)
        app.check_schedule()
    else:
        app.user(args)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"{exc.cmd[0]} exited with {exc.returncode}")
