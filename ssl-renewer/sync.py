import argparse
import base64
import hashlib
import json
import os
import re
import socket
import ssl
import subprocess
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


CLOUD = "https://cloud.api.selcloud.ru"
LE_CERTS = "https://api.selectel.ru/certs/le/"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


http = build_opener(NoRedirect)


def request(url, headers, body=None):
    data = json.dumps(body).encode() if body is not None else None
    with http.open(Request(url, data=data, headers=headers), timeout=45) as response:
        return response.read()


def authenticate():
    user = {
        "domain": {"name": os.environ["SEL_ACCOUNT"]},
        "name": os.environ["SEL_IAM_USER"],
        "password": base64.b64decode(os.environ["SEL_IAM_PASSWORD_B64"], validate=True).decode(),
    }
    auth = {
        "identity": {"methods": ["password"], "password": {"user": user}},
        "scope": {"project": {"id": os.environ["SEL_PROJECT_ID"]}},
    }
    headers = {"Content-Type": "application/json"}
    login = Request(f"{CLOUD}/identity/v3/auth/tokens", json.dumps({"auth": auth}).encode(), headers)
    with http.open(login, timeout=30) as response:
        headers["X-Auth-Token"] = response.headers["X-Subject-Token"]
    return headers


def storage_url(headers):
    locations = json.loads(request(f"{CLOUD}/capabilities/v2/products/s3/locations", headers))
    masters = [
        pool["id"] for pool in locations["pools"]
        if pool["meta"].get("namespace") == "russia" and pool["meta"].get("is_master")
    ]
    if len(masters) != 1 or not re.fullmatch(r"ru-[0-9]+", masters[0]):
        raise RuntimeError("Cannot identify the Russian S3 master pool")
    return f"https://api.{masters[0]}.storage.selcloud.ru/v2/ssl"


def managed_version(headers, domains):
    name = os.environ.get("SEL_CERT_NAME", "s3_alavenir")
    certificates = json.loads(request(LE_CERTS, headers))["items"]
    matches = [
        item for item in certificates
        if item["name"] == name and item["status"] == "active" and set(item["domains"]) == domains
    ]
    if len(matches) != 1:
        raise RuntimeError("Expected one active managed certificate with the configured name and domains")
    url = f"{CLOUD}/certificate-manager/v1/cert/{matches[0]['knox_cert_id']}"
    meta = json.loads(request(url, headers))
    if not meta["is_managed"] or set(meta["dns_names"]) != domains:
        raise RuntimeError("Unexpected certificate metadata")
    expiry = datetime.fromisoformat(meta["validity"]["notAfter"])
    return f"{url}/versions/{meta['version']}", expiry


def upload(headers, url, version, expiry, domains):
    chain = request(f"{version}/ca_chain", headers)
    leaf = chain.split(b"-----END CERTIFICATE-----", 1)[0] + b"-----END CERTIFICATE-----\n"
    details = subprocess.check_output(
        ["openssl", "x509", "-noout", "-enddate", "-ext", "subjectAltName"], input=leaf
    ).decode()
    date = details.splitlines()[0].removeprefix("notAfter=")
    names = set(re.findall(r"DNS:([^,\s]+)", details))
    if names != domains or ssl.cert_time_to_seconds(date) != expiry.timestamp():
        raise RuntimeError("Certificate contents differ from the selected version")
    fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf.decode())).hexdigest()
    key = request(f"{version}/private_key", headers)
    public = subprocess.check_output(["openssl", "x509", "-pubkey", "-noout"], input=leaf)
    if public != subprocess.check_output(["openssl", "pkey", "-pubout"], input=key, stderr=subprocess.DEVNULL):
        raise RuntimeError("Certificate and key do not match")
    response = json.loads(request(url, headers, {
        "name": f"ssl_managed_{fingerprint[:16]}",
        "certificate": chain.decode(),
        "private_key": key.decode(),
    }))
    if not response.get("id") or response.get("badge_status") == "error":
        raise RuntimeError("S3 rejected the certificate")
    print(f"Submitted certificate expiring {expiry.isoformat()} for S3 validation")


def verify_hosts(hosts, expiry):
    context = ssl.create_default_context()
    for host in hosts:
        with socket.create_connection((host, 443), timeout=10) as connection:
            with context.wrap_socket(connection, server_hostname=host) as secure:
                served = ssl.cert_time_to_seconds(secure.getpeercert()["notAfter"])
                if served < expiry.timestamp():
                    raise RuntimeError(f"{host} still serves an older certificate")


def sync(check_only):
    names = [name.strip() for name in os.environ["CERT_DOMAINS"].split(",") if name.strip()]
    domains = set(names)
    if len(domains) < 2:
        raise RuntimeError("Configure the zone and at least one S3 hostname")
    headers = authenticate()
    url = storage_url(headers)
    version, expiry = managed_version(headers, domains)
    if expiry <= datetime.now(timezone.utc) + timedelta(days=14):
        raise RuntimeError("Managed certificate expires within 14 days; check Selectel renewal")
    certificates = json.loads(request(url, headers))
    for item in certificates:
        if item["badge_status"] in ("expired", "error") or not domains.intersection(item.get("domains") or []):
            continue
        if not item.get("not_after"):
            raise RuntimeError("Waiting for S3 to validate the uploaded certificate")
        installed = datetime.fromisoformat(item["not_after"]).replace(tzinfo=timezone.utc)
        if installed >= expiry:
            if not domains.issubset(item["domains"]):
                raise RuntimeError("A newer S3 certificate covers only some configured names")
            if item["badge_status"] != "active":
                raise RuntimeError("S3 certificate validation pending")
            verify_hosts(names[1:], installed)
            print(f"Verified {len(names) - 1} S3 hosts, valid until {installed.isoformat()}")
            return 43200
    if check_only:
        raise RuntimeError("S3 needs a newer certificate")
    upload(headers, url, version, expiry, domains)
    return 300


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Check once without uploading")
    args = parser.parse_args()
    while True:
        try:
            delay = sync(args.check)
        except (URLError, OSError, subprocess.SubprocessError, ValueError, KeyError, RuntimeError) as error:
            reason = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            if isinstance(error, HTTPError):
                reason = f"{error.url.split('/')[2]} HTTP {error.code}"
            print(f"Certificate sync: {reason}")
            if args.check:
                raise SystemExit(1)
            delay = 900
        if args.check:
            return
        time.sleep(delay)


if __name__ == "__main__":
    main()
