"""Small server-to-server client. Use a scoped credential file outside the project's web root."""
import argparse
import json
from pathlib import Path
import ssl
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, HTTPSHandler, Request


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def shared_reports(origin, secret_file, ca=None, report=None):
    parts = urlsplit(origin)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.path or parts.query or parts.fragment:
        raise ValueError("Use the HTTPS origin without a trailing slash")
    context = ssl.create_default_context()
    if ca:
        context.load_verify_locations(cafile=str(ca))
    client = build_opener(NoRedirect, HTTPSHandler(context=context))
    payload = urlencode(dict(client_id="platform-reader", grant_type="client_credentials",
                             client_secret=Path(secret_file).read_text(encoding="ascii").strip()))
    token_url = origin + "/auth/realms/platform/protocol/openid-connect/token"
    with client.open(token_url, payload.encode(), timeout=15) as response:
        access = json.load(response)["access_token"]
    url = origin + "/api/v1/shared-reports"
    if report is not None:
        url += "/" + str(int(report))
    request = Request(url, headers={"Authorization": "Bearer " + access, "Accept": "application/json"})
    with client.open(request, timeout=30) as response:
        return json.load(response)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--origin", required=True)
    cli.add_argument("--secret-file", type=Path, required=True)
    cli.add_argument("--ca", type=Path)
    cli.add_argument("--report", type=int)
    try:
        print(json.dumps(shared_reports(**vars(cli.parse_args())), ensure_ascii=False, indent=2))
    except HTTPError as error:
        sys.exit(f"Platform HTTP {error.code}. Check the service credential, membership and current share.")
