import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"SOURCES_SECRET": "", "SUBSCRIBE_SOURCES": ""}):
    import isp
    import run


IP = "1.1.1.1"
LINK = "vless://test@example.invalid:443?type=ws#sample"


def ipapi(**changes):
    return json.dumps({
        "ip": IP, "is_datacenter": False, "is_mobile": False, "is_vpn": False, "is_tor": False,
        "is_proxy": True, "asn": {"org": "Example Network", "type": "isp"},
        "company": {"name": "Example", "type": "isp"}, **changes,
    })


def allocation(category, ip=IP, **changes):
    return json.dumps({"status": "ok", ip: {
        "network": {"type": category},
        "detections": {"hosting": False, "compromised": False, "vpn": False, "tor": False,
                       "proxy": True, **changes},
    }})


class ExitTests(unittest.TestCase):
    def test_exit_requires_agreement_and_complete_negative_signals(self):
        risk = dict(is_datacenter=False, is_mobile=False, is_proxy=True, is_vpn=False, is_tor=False)
        for address, signals, expected in (
            (IP, risk, IP), ("8.8.8.8", risk, None), (IP, {}, None),
            (IP, dict(risk, is_mobile=True), None), (IP, dict(risk, is_datacenter=True), None),
        ):
            response = json.dumps(dict(ip=address, risk=signals))
            with patch.object(isp, "_get", side_effect=[IP, response]) as request:
                self.assertEqual(isp.check_exit(8090), expected)
                self.assertTrue(all(c.kwargs["port"] == 8090 for c in request.call_args_list))
        for value in ("127.0.0.1", "192.168.1.1", "not an IP", TimeoutError("sensitive")):
            with patch.object(isp, "_get", side_effect=[value]) as request:
                self.assertIsNone(isp.check_exit(8090))
                request.assert_called_once()

    def test_missing_provider_never_falls_back_to_direct(self):
        with patch.object(run, "mihomo_controller", return_value=contextlib.nullcontext("localhost")) as core, \
                patch.object(run, "_controller_json", return_value={"proxies": {"group0": {"now": "DIRECT"}}}), \
                patch.object(isp, "check_exit") as probe:
            self.assertEqual(isp.probe_batch("core", [LINK]), [])
            probe.assert_not_called()
            cfg = core.call_args.args[-1]
            self.assertEqual(cfg["rules"], ["MATCH,REJECT"])
            self.assertEqual(cfg["listeners"][0]["listen"], "127.0.0.1")
            self.assertFalse(Path(core.call_args.args[1]).exists())

    def test_many_routes_share_one_core_and_keep_input_order(self):
        links = [f"{LINK}{i}" for i in range(100)]
        ports = list(range(9000, 9101))
        groups = {f"group{i}": {"now": f"uri{i}"} for i in range(len(links))}
        with patch.object(isp, "_ports", return_value=ports), \
                patch.object(run, "mihomo_controller", return_value=contextlib.nullcontext("localhost")) as core, \
                patch.object(run, "_controller_json", return_value={"proxies": groups}), \
                patch.object(isp, "check_exit", side_effect=lambda port: str(port)):
            exits = isp.unique_exits("core", links)
        core.assert_called_once()
        self.assertEqual(list(exits.items()), [(str(port), link) for port, link in zip(ports[1:], links)])

    def test_fastest_uri_survives_duplicates_across_batches(self):
        with patch.object(isp, "BATCH_SIZE", 1), patch.object(isp, "probe_batch", side_effect=[
            [(IP, LINK)], [(IP, "slower")], [("8.8.8.8", "next")],
        ]):
            self.assertEqual(isp.unique_exits("core", [1, 2, 3]), {IP: LINK, "8.8.8.8": "next"})


class ClassificationTests(unittest.TestCase):
    @patch.dict(os.environ, {"IPAPI_IS_KEY": "private-value"})
    def test_key_in_header_only_and_proxy_flag_alone_is_allowed(self):
        with patch.object(isp, "_get", return_value=ipapi()) as get:
            self.assertEqual(isp.isp_evidence(IP), "isp")
            self.assertNotIn("private-value", get.call_args.args[1])
            self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer private-value")
        for response in [ipapi(ip="8.8.8.8"), ipapi(is_datacenter=True), ipapi(is_mobile=True),
                         ipapi(is_datacenter=None), ipapi(is_vpn=True),
                         ipapi(asn={"org": "Example", "type": "hosting"}),
                         ipapi(company={"type": "isp", "name": "OVH Cloud"})]:
            with patch.object(isp, "_get", return_value=response):
                self.assertIsNone(isp.isp_evidence(IP))

    @patch.dict(os.environ, {"IPAPI_IS_KEY": ""})
    def test_no_key_uses_https_lookup_and_rejects_hosting(self):
        record = {"ip": IP, "asn": {"type": "isp", "name": "Example Network"},
                  "company": {"type": "isp", "name": "Example"},
                  "privacy": {"is_hosting": False, "is_vpn": False, "is_tor": False, "is_proxy": True}}
        for hosting in (True, False):
            record["privacy"]["is_hosting"] = hosting
            with patch.object(isp, "_get", return_value=json.dumps(record)) as get:
                self.assertEqual(isp.isp_evidence(IP), None if hosting else "isp")
                get.assert_called_once_with("www.iplocate.io", "/api/lookup/" + IP)

    def test_residential_evidence_and_conflicts(self):
        for response, kind, expected in (
            (allocation("Residential"), "isp", "家宽"),
            (allocation("Residential"), "business", "疑似家宽"),
            (allocation("Residential", hosting=True), "isp", None),
            (allocation(None), "isp", "疑似家宽"),
            (allocation(None), "business", None),
            (allocation("Business"), "isp", "企业"),
            (allocation("Business"), "business", None),
            (allocation("Wireless"), "isp", None),
            (allocation("Hosting"), "isp", None),
        ):
            with patch.object(isp, "_get", return_value=response):
                self.assertEqual(isp.residential_tier(IP, kind), expected)

    def test_quota_exhaustion_stops_requests_without_marking_unknowns_as_residential(self):
        with patch.object(isp, "isp_evidence", side_effect=isp.RateLimited) as lookup:
            self.assertEqual(isp.select_links({IP: LINK, "8.8.8.8": LINK}), [])
            lookup.assert_called_once_with(IP)

    def test_concurrent_lookups_keep_input_order_and_stop_at_rate_limit(self):
        entries = {f"192.0.2.{i}": LINK + str(i) for i in range(8)}
        barrier = threading.Barrier(3, timeout=3)
        def evidence(ip):
            if ip.endswith(".0"):
                return "isp"
            barrier.wait()
            return "isp"
        def classify(ip, kind):
            if ip.endswith(".3"):
                raise isp.RateLimited
            return "家宽"
        with patch.object(isp, "isp_evidence", side_effect=evidence) as lookup, \
                patch.object(isp, "residential_tier", side_effect=classify):
            output = isp.select_links(entries)
        self.assertEqual(lookup.call_count, 4)
        self.assertEqual([run.parse_link(uri)["name"] for uri in output],
                         [f"sample{i} [家宽]-ISP" for i in range(3)])

    def test_enterprise_isp_fills_only_after_residential_and_suspected(self):
        candidates = {f"192.0.2.{i}": LINK + str(i) for i in range(4)}
        categories = ["Business", None, "Business", "Residential"]
        records = {ip: allocation(category, ip) for ip, category in zip(candidates, categories)}
        with patch.object(isp, "isp_evidence", return_value="isp"), \
                patch.object(isp, "_get", side_effect=lambda host, path: records[path.split("/")[-1]]):
            output = isp.select_links(candidates, target=3)
        self.assertEqual([run.parse_link(uri)["name"] for uri in output],
                         ["sample3 [家宽]-ISP", "sample1 [疑似家宽]-ISP", "sample0 [企业]-ISP"])

    def test_anonymous_lookup_budget(self):
        candidates = {str(i): LINK for i in range(30)}
        with patch.object(isp, "isp_evidence", return_value="isp"), \
                patch.object(isp, "residential_tier", return_value="家宽") as lookup:
            self.assertEqual(len(isp.select_links(candidates)), 25)
            self.assertEqual(lookup.call_count, 25)

    def test_confirmed_first_fill_only_shortfall_and_preserve_vmess(self):
        vmess = run.to_link(dict(name="vm", type="vmess", uuid="example", server="example.invalid", port=443))
        links = {IP: LINK, "8.8.8.8": vmess, "9.9.9.9": LINK + "2"}
        for target, count in ((0, 1), (1, 1), (2, 2), (10, 3)):
            with patch.object(isp, "isp_evidence", return_value="isp"), \
                    patch.object(isp, "residential_tier", side_effect=lambda ip, _: "家宽" if ip == "8.8.8.8" else "疑似家宽"):
                output = isp.select_links(links, target)
                self.assertEqual(len(output), count)
                decoded = run.parse_link(output[0])
                self.assertEqual(decoded["name"], "vm [家宽]-ISP")
                self.assertEqual(decoded["uuid"], "example")
                if count > 1:
                    self.assertEqual(run.parse_link(output[1])["name"], "sample [疑似家宽]-ISP")
                    self.assertEqual(output[1].split("#")[0], LINK.split("#")[0])

    def test_zero_and_lookup_errors_preserve_asset_and_do_not_publish_stale_files(self):
        with tempfile.TemporaryDirectory() as directory:
            cwd = Path.cwd()
            os.chdir(directory)
            try:
                Path("subscribe.txt").write_text(LINK)
                output = Path("isp.txt")
                output.write_text("previous")
                logs = io.StringIO()
                with patch.dict(os.environ, {"GITHUB_OUTPUT": "outputs"}), \
                        patch.object(run, "find_mihomo_executable", return_value="core"), \
                        patch.object(isp, "unique_exits", return_value={IP: LINK}), \
                        patch.object(isp, "isp_evidence", side_effect=[None, TimeoutError(LINK), "isp"]), \
                        patch.object(isp, "residential_tier", return_value="家宽"), \
                        contextlib.redirect_stdout(logs):
                    for _ in range(2):
                        isp.main()
                        self.assertEqual(output.read_text(), "previous")
                        self.assertFalse(Path("outputs").exists())
                    isp.main()
                    self.assertEqual(Path("outputs").read_text(), "asset=isp.txt\n")
                    self.assertIn("-ISP", output.read_text())
                self.assertNotIn(IP, logs.getvalue())
                self.assertNotIn("example.invalid", logs.getvalue())
            finally:
                os.chdir(cwd)
