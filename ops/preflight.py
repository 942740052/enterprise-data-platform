"""Read-only checks for the standalone deployment. Never echo rendered settings."""
import ipaddress
import json
import re
import ssl
import subprocess
from urllib.parse import urlsplit


class InvalidSetting(ValueError):
    """Only fixed diagnostic text belongs here. Values can include credentials."""


def require(valid, message):
    if not valid:
        raise InvalidSetting(message)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "JSON 中存在重复字段")
    return obj


def check_entry(values, realm, production):
    host = values["EDP_HOST"]
    port = int(values["EDP_PORT"])
    bind = ipaddress.IPv4Address(values["EDP_BIND"])
    require(re.fullmatch(r"[a-z0-9][a-z0-9.-]*", host) and 1 <= port <= 65535
            and str(port) == values["EDP_PORT"], "请检查 EDP_HOST、EDP_PORT")
    authority = host if port == 443 else f"{host}:{port}"
    origin = "https://" + authority
    require(values["EDP_ORIGIN"] == origin and values["EDP_AUTHORITY"] == authority,
            "入口地址与主机、端口不一致")
    require(host != "localhost" or str(bind) == "127.0.0.1", "localhost 只能绑定 127.0.0.1")
    if production:
        require(not (host == "localhost" or host.endswith((".localhost", ".invalid")))
                and not bind.is_loopback and not bind.is_unspecified,
                "企业入口需要正式域名和指定的非回环监听地址")
    web, = [c for c in realm["clients"] if c["clientId"] == "platform-web"]
    require(realm["realm"] == "platform" and web["rootUrl"] == origin
            and web["redirectUris"] == [origin + "/*"] and web["webOrigins"] == [origin],
            "登录回调与当前入口不一致，请核对初始身份配置")


def check_certificate(path, host, days):
    crt = str(path / "server.crt")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(crt, path / "server.key", password="")
    # Check name and dates against the installed certificate, including local self-signed certs.
    # This does not establish trust on a client machine.
    for args in (["verify", "-partial_chain", "-trusted", crt, "-verify_hostname", host, crt],
                 ["x509", "-in", crt, "-noout", "-checkend", str(days * 86400)]):
        result = subprocess.run(["openssl", *args], capture_output=True, timeout=15)
        require(result.returncode == 0, f"证书主机名或有效期异常，请确保剩余有效期超过 {days} 天")


def check_profiles(profiles, api, worker):
    require(isinstance(profiles, list), "profiles.json 顶层应是数组")
    seen = set()
    identifier = re.compile(r"[a-z][a-z0-9_]{0,62}")
    for index, profile in enumerate(profiles, 1):
        label = f"第 {index} 个 PostgreSQL 预设"
        require(set(profile) == {"id", "name", "host", "port", "database", "user", "schema", "passwordEnv", "tables"},
                label + "字段不完整或有多余字段，密码应放入 intake.env")
        uid = profile["id"]
        require(re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", uid) and uid != "csv-upload" and uid not in seen,
                label + "的 id 无效或重复")
        seen.add(uid)
        require(profile["name"].strip() and re.fullmatch(r"[A-Za-z0-9.-]+", profile["host"])
                and type(profile["port"]) is int and 1 <= profile["port"] <= 65535
                and re.fullmatch(r"[A-Za-z0-9_-]+", profile["database"]) and identifier.fullmatch(profile["schema"])
                and profile["user"].strip() and profile["user"].isprintable(), label + "的连接参数无效")
        key = profile["passwordEnv"]
        require(re.fullmatch(r"[A-Z][A-Z0-9_]*", key) and api.get(key, "").strip() and api[key] == worker.get(key),
                label + "的 passwordEnv 未正确注入 API 与同步进程，请核对 intake.env")
        require(profile["tables"], label + "未配置可读表")
        for table, spec in profile["tables"].items():
            require(identifier.fullmatch(table) and set(spec) == {"name", "columns"}
                    and spec["name"].strip() and spec["columns"], label + "的表或字段定义不完整")
            for column, kind in spec["columns"].items():
                require(identifier.fullmatch(column) and column not in {"oid", "ctid", "xmin", "xmax", "cmin", "cmax", "tableoid"}
                        and kind in {"text", "int8", "int4", "numeric", "timestamptz", "date", "bool"},
                        label + "的列名或类型不受支持")


def https(value):
    url = urlsplit(value)
    return (value.startswith("https://") and url.hostname and url.username is None and not url.fragment
            and (url.port is None or url.port > 0) and not re.search(r"\s", value))


def check_services(path, profiles, services):
    api = services["backend"]["environment"]
    worker = services["backfill-worker"]["environment"]
    scheduler = services["scheduler"]["environment"]
    webhook = api.get("PLATFORM_ALERT_WEBHOOK", "")
    require(not webhook or https(webhook), "通知地址必须使用 HTTPS，不能包含用户信息和片段")
    check_profiles(profiles, api, worker)
    domains = {v for v in scheduler["PLATFORM_DATASETS"].split(",") if v}
    require(domains <= {"retail", "techops"}, "PLATFORM_DATASETS 中存在未支持的业务域")
    if domains:
        require(https(scheduler.get("S3_ENDPOINT", "")) and scheduler.get("RAW_BUCKET", "").strip(),
                "开启业务域自动调度前请配置 HTTPS 对象存储及 RAW_BUCKET")
    for name, keys in (("retail", ("SOURCE_HOST", "SOURCE_DATABASE", "SOURCE_USER", "RETAIL_SOURCE_PASSWORD")),
                       ("techops", ("TICKET_BUCKET", "TICKET_MANIFEST"))):
        if name in domains:
            require(all(scheduler.get(k, "").strip() for k in keys), name + " 调度缺少源设置，请检查 sources.env")
    if profiles or "retail" in domains:
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cafile=str(path / "source-ca.crt"))
        except OSError:
            raise InvalidSetting("请在 source-ca.crt 配置 PostgreSQL 签发 CA") from None
    return len(profiles), len(domains)


def run(app, settings, production):
    path = app.path
    stage = "实例文件"
    try:
        require(not (path / "restoring").exists(), "恢复未完成，请勿启动该实例")
        for name in settings:
            require((path / name).is_file(), f"缺少 {name}")
        stage = "入口与登录回调"
        check_entry(app.values, json.loads((path / "platform-realm.json").read_text(encoding="utf-8"),
                                           object_pairs_hook=unique), production)
        stage = "站点证书、私钥与 OpenSSL"
        days = 30 if production else 1
        check_certificate(path, app.values["EDP_HOST"], days)
        stage = "Compose 环境变量与挂载配置"
        # Use the same Compose interpolation rules as up, including env_file quoting.
        rendered = app.run("config", "--format", "json", capture_output=True, timeout=45)
        services = json.loads(rendered.stdout)["services"]
        stage = "数据源、调度与通知"
        profiles = json.loads((path / "profiles.json").read_text(encoding="utf-8"), object_pairs_hook=unique)
        count, domains = check_services(path, profiles, services)
    except InvalidSetting as exc:
        raise SystemExit(f"检查未通过（{stage}）{exc}") from None
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise SystemExit(f"检查未通过（{stage}）请核对文件、配置格式和本机依赖") from None
    mode = "企业" if production else "常规"
    print(f"{mode}配置检查通过。站点证书剩余有效期超过 {days} 天，PostgreSQL 预设 {count} 个，自动调度域 {domains} 个。")
    print("未连接外部数据源或发送通知。请另行验证客户端证书信任、源库连通性及访问范围。")
