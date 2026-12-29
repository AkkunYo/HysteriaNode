"""Optional ISP subscription built from the latency-ranked, verified URI export."""

import base64
import concurrent.futures
import contextlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import time
import urllib.parse

import run


FILL_TARGET = 10
BATCH_SIZE = 256  # Reuse one core across up to 8 waves, bounding open listener sockets.
EXIT_WORKERS = 32
LOOKUP_WORKERS = 3
LOOKUP_BUDGET = 25  # Anonymous ProxyCheck allows 100 lookups/day, four scheduled runs.
TIMEOUT = 5
CLOUD = re.compile(r"hosting|cloud|alibaba|aliyun|ovh|datacamp|microsoft|google|digital[ -]?ocean|scaleway", re.I)


class RateLimited(Exception):
    pass


def rename(link, *, name=None, suffix=""):
    """Change only the display name, including the embedded VMess ps field."""
    if link.startswith("vmess://"):
        data = json.loads(base64.b64decode(link[8:], validate=True))
        data["ps"] = name if name is not None else data["ps"] + suffix
        return "vmess://" + base64.b64encode(json.dumps(data).encode()).decode()
    base, _, label = link.partition("#")
    label = urllib.parse.unquote(label) + suffix if name is None else name
    return base + "#" + urllib.parse.quote(label, safe="")


def _ports(count):
    # Reserve all ports together so the OS cannot hand out the same one twice.
    with contextlib.ExitStack() as stack:
        ports = []
        for _ in range(count):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            ports.append(sock.getsockname()[1])
        return ports


def _get(host, path, *, port=None, headers=None):
    # Explicit CONNECT, verified TLS, no redirects, ambient proxies or cookies.
    conn = (http.client.HTTPSConnection("127.0.0.1", port, timeout=TIMEOUT) if port
            else http.client.HTTPSConnection(host, timeout=TIMEOUT))
    try:
        if port:
            conn.set_tunnel(host, 443, headers={"Host": host + ":443"})
        conn.request("GET", path, headers={"Host": host, "User-Agent": "HysteriaNode/1.0", **(headers or {})})
        res = conn.getresponse()
        if res.status == 429 and not port:
            raise RateLimited
        if res.status != 200:
            raise ValueError("Unexpected HTTP status")
        body = res.read(65537)
        if len(body) > 65536:
            raise ValueError("Response too large")
        return body.decode().strip()
    finally:
        conn.close()


def check_exit(port):
    try:
        ip = ipaddress.ip_address(_get("api.ipify.org", "/", port=port))
        if not ip.is_global or ip.is_multicast or ip.is_reserved or "%" in str(ip):
            return None
        info = json.loads(_get("api.ipquery.io", "/?format=json", port=port))
        if ipaddress.ip_address(info["ip"]) != ip:
            return None
        # A proxy label alone says nothing about the access network.
        if any(info["risk"].get(k) is not False for k in ("is_datacenter", "is_mobile", "is_vpn", "is_tor")):
            return None
        return str(ip)
    except (OSError, http.client.HTTPException, ValueError, KeyError, AttributeError, TypeError):
        return None


def probe_batch(binary, links):
    controller, *ports = _ports(len(links) + 1)
    cfg = {
        "external-controller": f"127.0.0.1:{controller}",
        "log-level": "silent", "rules": ["MATCH,REJECT"], "profile": {"store-selected": False},
        "proxy-providers": {"nodes": {"type": "file", "path": "./nodes.txt", "health-check": {"enable": False}}},
        "proxy-groups": [], "listeners": [],
    }
    feed = []
    for i, (port, link) in enumerate(zip(ports, links)):
        feed.append(rename(link, name=f"uri{i}"))
        cfg["proxy-groups"].append({
            "name": f"group{i}", "type": "select", "use": ["nodes"],
            "filter": f"^uri{i}$", "empty-fallback": "REJECT",
        })
        cfg["listeners"].append({
            "name": f"local{i}", "type": "http", "listen": "127.0.0.1",
            "port": port, "proxy": f"group{i}",
        })

    with tempfile.TemporaryDirectory(prefix="mihomo_isp_") as directory:
        Path(directory, "nodes.txt").write_text("\n".join(feed) + "\n", encoding="utf-8")
        with run.mihomo_controller(binary, directory, cfg) as controller_url:
            groups = run._controller_json(controller_url + "/proxies")["proxies"]
            # Never probe a fallback route if a provider failed to import a URI.
            routes = [(port, links[i]) for i, port in enumerate(ports)
                      if groups.get(f"group{i}", {}).get("now") == f"uri{i}"]
            with concurrent.futures.ThreadPoolExecutor(max_workers=EXIT_WORKERS) as pool:
                addresses = pool.map(check_exit, (port for port, _ in routes))
                return [(ip, link) for ip, (_, link) in zip(addresses, routes) if ip]


def unique_exits(binary, links):
    # subscribe.txt already ranks by worst observed latency. Preserve input order
    # across batches and threads, so each address keeps its fastest verified URI.
    exits = {}
    for start in range(0, len(links), BATCH_SIZE):
        for ip, link in probe_batch(binary, links[start:start + BATCH_SIZE]):
            exits.setdefault(ip, link)
    return exits


def isp_evidence(ip):
    key = os.environ.get("IPAPI_IS_KEY", "").strip()
    if key:
        data = json.loads(_get("api.ipapi.is", "/?q=" + ip, headers={"Authorization": "Bearer " + key}))
        if any(data.get(k) is not False for k in ("is_datacenter", "is_mobile", "is_vpn", "is_tor")):
            return None
    else:
        # Anonymous ipapi.is lacks the nested ASN and hosting fields.
        data = json.loads(_get("www.iplocate.io", "/api/lookup/" + ip))
        if any(data["privacy"].get(k) is not False for k in ("is_hosting", "is_vpn", "is_tor")):
            return None
    if (ipaddress.ip_address(data["ip"]) != ipaddress.ip_address(ip)
            or data.get("is_satellite") or data.get("is_anycast")):
        return None
    asn, company = data["asn"], data["company"]
    if CLOUD.search(asn["org"] if key else asn["name"]) or CLOUD.search(company["name"]):
        return None
    if asn["type"] not in ("isp", "business") or company["type"] != "isp":
        return None
    return asn["type"]


def residential_tier(ip, asn_type):
    data = json.loads(_get("proxycheck.io", "/v3/" + ip))
    if data["status"] not in ("ok", "warning"):
        return None
    record = data[ip]
    if any(record["detections"].get(k) is not False for k in ("hosting", "vpn", "tor", "compromised")):
        return None
    category = record["network"]["type"]
    if category == "Residential":
        return "家宽" if asn_type == "isp" else "疑似家宽"
    # Only include enterprise lines when both the ASN and the operator are ISPs.
    if category == "Business" and asn_type == "isp":
        return "企业"
    # An explicitly unknown allocation is distinct from a missing field or failed lookup.
    if category is None and asn_type == "isp":
        return "疑似家宽"
    return None


def select_links(exits, target=FILL_TARGET):
    tiers = {"家宽": [], "疑似家宽": [], "企业": []}
    checked = errors = isp_count = 0
    items = list(exits.items())
    # Only submit one small window at a time. Consume results in input order
    # so concurrent responses cannot change tier priority or the quota cutoff.
    with concurrent.futures.ThreadPoolExecutor(max_workers=LOOKUP_WORKERS) as pool:
        start = 0
        while start < len(items):
            # Check for an exhausted quota before opening the parallel window.
            width = 1 if start == 0 else LOOKUP_WORKERS
            window = items[start:start + width]
            start += len(window)
            evidence = [(ip, link, pool.submit(isp_evidence, ip)) for ip, link in window]
            lookups = []
            limited = False
            for ip, link, future in evidence:
                try:
                    kind = future.result()
                except RateLimited:
                    limited = True
                    break
                except (OSError, http.client.HTTPException, ValueError, KeyError, AttributeError, TypeError):
                    errors += 1
                    continue
                if kind:
                    isp_count += kind == "isp"
                    lookups.append((link, pool.submit(residential_tier, ip, kind)))
                    checked += 1
                    if checked == LOOKUP_BUDGET:
                        break
            for link, future in lookups:
                try:
                    tier = future.result()
                    if tier:
                        tiers[tier].append(rename(link, suffix=f" [{tier}]-ISP"))
                except RateLimited:
                    limited = True
                    break
                except (OSError, http.client.HTTPException, ValueError, KeyError, AttributeError, TypeError):
                    errors += 1
            if limited:
                run.log("Classification rate limit reached. Stopping lookups for this run.")
                break
            if checked == LOOKUP_BUDGET:
                run.log("Residential lookup budget reached.")
                break
    confirmed = tiers["家宽"]
    suspected = tiers["疑似家宽"][:max(0, target - len(confirmed))]
    enterprise = tiers["企业"][:max(0, target - len(confirmed) - len(suspected))]
    run.log(f"ISP candidates: {isp_count}. Included: {len(confirmed)} residential, "
            f"{len(suspected)} suspected, {len(enterprise)} enterprise, {errors} lookup errors.")
    return confirmed + suspected + enterprise


def main():
    links = Path("subscribe.txt").read_text(encoding="utf-8").splitlines()
    binary = run.find_mihomo_executable()
    if not binary:
        raise run.HealthCheckError("Mihomo unavailable")
    start = time.monotonic()
    exits = unique_exits(binary, links)
    inspected = time.monotonic()
    run.log(f"ISP: {len(links)} input nodes, {len(exits)} distinct exits after initial checks "
            f"in {inspected - start:.2f}s.")
    selected = select_links(exits)
    run.log(f"ISP classification completed in {time.monotonic() - inspected:.2f}s.")
    if not selected:
        run.log("No eligible ISP nodes. Keeping previous subscription if available.")
        return
    output = Path("isp.txt")
    with tempfile.TemporaryDirectory(dir=".") as directory:
        temp = Path(directory, output.name)
        temp.write_text("\n".join(selected) + "\n", encoding="utf-8")
        os.replace(temp, output)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as env:
            env.write("asset=isp.txt\n")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        run.log(f"ISP check failed ({type(error).__name__}). Skipping ISP upload.")
        raise SystemExit(1) from None
