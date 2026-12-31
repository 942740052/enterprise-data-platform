"""Run on the private compose network. Read one administration request on stdin."""
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import psycopg
from psycopg import sql

REALM = "/auth/realms/platform"
ISSUER = os.environ["EDP_ORIGIN"] + REALM
OWNER = os.environ["OWNER_ID"]
WORKSPACES = {"retail": ("企业数据", "trade", "交易", "trade_day"),
              "techops": ("技术运营", "service_desk", "服务台", "ticket_day")}


def identity(req):
    credentials = urlencode(dict(client_id="platform-provision", grant_type="client_credentials",
                                 client_secret=os.environ["PROVISION_SECRET"])).encode()
    base = "http://keycloak:8080"
    with urlopen(base + REALM + "/protocol/openid-connect/token", credentials, timeout=15) as response:
        token = json.load(response)["access_token"]

    def users(path="", payload=None, method="GET"):
        request = Request(base + "/auth/admin/realms/platform/users" + path,
                          data=None if payload is None else json.dumps(payload).encode(),
                          headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                          method=method)
        with urlopen(request, timeout=20) as response:
            if method == "GET":
                return json.load(response)

    name = req["username"]
    query = "?" + urlencode(dict(username=name, exact="true"))
    password = dict(type="password", value=req["password"], temporary=True)
    if req["action"] == "add-user":
        users("", dict(username=name, firstName=name, lastName="成员", email=req["email"],
                       enabled=True, credentials=[password]), "POST")
    records = users(query)
    if len(records) != 1 or records[0].get("serviceAccountClientId"):
        sys.exit("Account not found")
    subject = records[0]["id"]
    if req["action"] == "reset-password":
        users(f"/{subject}/reset-password", password, "PUT")
        users(f"/{subject}/logout", {}, "POST")
    return subject


def workspace(db, slug, owner):
    name = WORKSPACES[slug][0]
    result = db.execute("INSERT INTO workspace(slug,name,description) VALUES(%s,%s,%s) "
                        "ON CONFLICT DO NOTHING RETURNING id", (slug, name, "企业业务数据与分析")).fetchone()
    if result:
        for table in ("workspace_member", "pipeline_operator", "release_operator", "access_admin"):
            db.execute(sql.SQL("INSERT INTO {}(workspace_id,principal_id) VALUES(%s,%s)").format(
                sql.Identifier(table)), (result[0], owner))
    return db.execute("SELECT id FROM workspace WHERE slug=%s", (slug,)).fetchone()[0]


def domain(db, slug, wid, principal, scopes):
    _, code, title, dataset = WORKSPACES[slug]
    db.execute("INSERT INTO business_domain(workspace_id,slug,name) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
               (wid, code, title))
    definitions = Path(f"/definitions/R__{slug}_metrics.sql").read_text(encoding="utf-8")
    ddl, marker, _ = definitions.partition("INSERT INTO metric_scope_grant")
    if not marker or "principal" in ddl or "$" in ddl:
        sys.exit("Unexpected metric definitions")
    db.execute(ddl)
    key = db.execute("SELECT id FROM metric_dataset WHERE workspace_id=%s AND slug=%s",
                     (wid, dataset)).fetchone()[0]
    for scope in scopes:
        db.execute("INSERT INTO available_scope VALUES(%s,%s) ON CONFLICT DO NOTHING", (key, scope))
        db.execute("INSERT INTO metric_scope_grant(dataset_id,principal_id,scope_key) VALUES(%s,%s,%s) "
                   "ON CONFLICT DO NOTHING", (key, principal, scope))


def main(req):
    if req["action"] in ("add-user", "reset-password"):
        subject, name = identity(req), req["username"]
    else:
        subject, name = OWNER, "platform-owner"
    with psycopg.connect(host="postgres", dbname="platform", user="platform_app",
                         password=os.environ["PLATFORM_DB_PASSWORD"]) as db:
        principal = db.execute(
            "INSERT INTO principal(issuer,subject,display_name) VALUES(%s,%s,%s) "
            "ON CONFLICT(issuer,subject) DO UPDATE SET display_name=excluded.display_name RETURNING id",
            (ISSUER, subject, name)).fetchone()[0]
        if req["action"] in ("bootstrap", "apply-domain"):
            slug = req.get("workspace", "retail")
            wid = workspace(db, slug, principal)
            if req["action"] == "apply-domain":
                domain(db, slug, wid, principal, req["scopes"])
        if req["action"] == "bootstrap" and os.getenv("READER_ID"):
            db.execute("INSERT INTO principal(issuer,subject,display_name,service_account) "
                       "VALUES(%s,%s,'platform-reader',true) ON CONFLICT DO NOTHING",
                       (ISSUER, os.environ["READER_ID"]))
        db.execute("INSERT INTO access_candidate(workspace_id,principal_id) "
                   "SELECT w.id,p.id FROM workspace w CROSS JOIN principal p "
                   "WHERE p.issuer=%s AND (NOT p.service_account OR p.subject=%s) ON CONFLICT DO NOTHING",
                   (ISSUER, os.getenv("READER_ID")))


if __name__ == "__main__":
    try:
        main(json.load(sys.stdin))
    except HTTPError as ex:
        sys.exit(f"Identity service rejected operation (HTTP {ex.code})")
