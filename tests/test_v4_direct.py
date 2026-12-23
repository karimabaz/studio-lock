"""The owner's switch (Dec 21, 2026): "Connect directly over the internet". Off by default; only the person's own Yes in a
Studio Lock box turns it on, and no agent route does. While it is on, Studio Lock asks this computer's own router (here
always a stand-in on 127.0.0.1: no test reaches a real router) for one public port, by PCP, NAT-PMP or UPnP, renews it, and
takes it back. Every answer of the router's is hostile until checked, and a stranger from the internet learns nothing and
can't use up the room. Run: python -m unittest discover tests."""
import http.client
import http.server
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m5_dashboard import TOKEN, free_port  # noqa: E402
from test_v4_phone_link import NEEDS_PSK, Conn, PhoneBase, sl  # noqa: E402
from test_v4_reorder_click import Box  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"
REAL_FIREWALL, REAL_SERVER = sl.direct_firewall, sl.dashboard_server

PUBLIC = "9.9.9.9"          # only ever written down here, never connected to
WAN1, WAN2, PPP = sl.IGD_WAN[1], sl.IGD_WAN[0], sl.IGD_WAN[2]
NET = {"gw": "127.0.0.1", "me": "127.0.0.1", "gw6": None, "me6": None}
FAKE = "gw=127.0.0.1,me=127.0.0.1"


class Router:
    """A stand-in home router: PCP, NAT-PMP and UPnP IGD on 127.0.0.1, each switched on by `speaks`."""

    def __init__(self, speaks=(), address=PUBLIC, **kw):
        self.speaks, self.address, self.kw = set(speaks), address, kw
        self.maps, self.asked, self.pins, self.lock = {}, [], {}, threading.Lock()   # {public port: {...}}
        self.udp = [self.bind(self.pcp), self.bind(self.ssdp)]
        router = self

        class Web(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                router.asked.append("GET " + self.path)
                self.out(200, router.kw.get("describe") or router.description())

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
                action = (self.headers.get("soapaction") or "").strip('"').split("#")[-1]
                args = dict(re.findall(r"<(\w+)>([^<]*)</\1>", body))
                router.asked.append(action)
                code, got = router.soap(action, args)
                if code == 200:
                    self.out(200, router.kw.get("soap_raw") or "<?xml version=\"1.0\"?><s:Envelope xmlns:s=\"x\"><s:Body>"
                             "<u:%sResponse xmlns:u=\"y\">%s</u:%sResponse></s:Body></s:Envelope>" % (action, "".join(
                                 "<%s>%s</%s>" % (k, v, k) for k, v in got.items()), action))
                else:
                    self.out(500, "<s:Envelope xmlns:s=\"x\"><s:Body><s:Fault><detail><UPnPError><errorCode>%d</errorCode>"
                                  "</UPnPError></detail></s:Fault></s:Body></s:Envelope>" % code)

            def out(self, code, text):
                data = text if isinstance(text, bytes) else text.encode()
                self.send_response(code)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                try:
                    if router.kw.get("drip"):           # one byte at a time, for ever
                        for i in range(len(data)):
                            self.wfile.write(data[i:i + 1])
                            time.sleep(0.2)
                    self.wfile.write(data)
                except OSError:
                    pass
        self.web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
        self.web.daemon_threads = True
        self.port = self.web.server_address[1]
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.ports = {"pcp": self.udp[0].getsockname()[1], "ssdp": self.udp[1].getsockname()[1]}

    def bind(self, answer):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))

        def run():
            while True:
                try:
                    data, peer = s.recvfrom(4096)
                except ConnectionError:                 # Windows: the last answer's receiver was gone
                    continue
                except OSError:
                    return
                for out in answer(data) or ():
                    try:
                        s.sendto(out, peer)
                    except OSError:
                        pass
        threading.Thread(target=run, daemon=True).start()
        return s

    def close(self):
        for s in self.udp:
            s.close()
        self.web.shutdown()
        self.web.server_close()

    def lease(self, seconds):
        return self.kw.get("lease", seconds) if seconds else 0

    def pcp(self, d):
        with self.lock:
            if d[0] == 2:
                self.asked.append("pcp %d" % struct.unpack_from(">I", d, 4)[0])
                if "pcp" not in self.speaks:
                    return () if self.kw.get("silent") else [struct.pack(">BBHI", 0, 0x81, 1, 5)]
                if self.kw.get("raw"):
                    return self.kw["raw"](d)
                seconds, (port, ext) = struct.unpack_from(">I", d, 4)[0], struct.unpack_from(">HH", d, 40)
                ext = self.kw.get("other_port") or ext or port
                code = self.kw.get("code", 0)
                if not code and seconds:
                    self.maps[ext] = {"port": port, "seconds": seconds}
                elif not code:
                    self.maps = {k: v for k, v in self.maps.items() if v["port"] != port}
                a = ipaddress.ip_address(self.address)
                a = a.packed if a.version == 6 else b"\0" * 10 + b"\xff\xff" + a.packed
                return [struct.pack(">BBBBII12x", 2, 0x81, 0, code, self.lease(seconds), 7) + d[24:40] +
                        struct.pack(">HH", port, ext) + a]
            if "pmp" not in self.speaks:                 # "no" at once, unless it is one that says nothing
                return () if self.kw.get("silent") else [struct.pack(">BBHII", 0, 128 + d[1], 5, 7, 0)]
            if d[1] == 0:
                self.asked.append("pmp address")
                return [struct.pack(">BBHI", 0, 128, self.kw.get("code", 0), 7) + socket.inet_aton(self.address)]
            port, ext, seconds = struct.unpack_from(">HHI", d, 4)
            self.asked.append("pmp %d" % seconds)
            if seconds:
                self.maps[ext] = {"port": port, "seconds": seconds}
            else:
                self.maps = {k: v for k, v in self.maps.items() if v["port"] != port}
            return [struct.pack(">BBHIHHI", 0, 130, self.kw.get("code", 0), 7, port, ext, self.lease(seconds))]

    def ssdp(self, d):
        self.asked.append("ssdp")
        if "igd" not in self.speaks:
            return ()
        at = self.kw.get("location") or "http://127.0.0.1:%d/root.xml" % self.port
        return [("HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=120\r\nLOCATION: %s\r\nST: x\r\n\r\n" % at).encode()]

    def description(self):
        def service(kind):
            return "<service><serviceType>%s</serviceType><controlURL>%s</controlURL></service>" % (
                kind, self.kw.get("control") or "/ctl")
        return ("<?xml version=\"1.0\"?><root xmlns=\"urn:schemas-upnp-org:device-1-0\"><device><deviceList><device>"
                "<serviceList>%s</serviceList></device></deviceList></device></root>" % "".join(map(service, self.kw.get(
                    "services", [WAN1]))))

    def soap(self, action, a):
        if self.kw.get("soap_error"):
            return self.kw["soap_error"], None
        if action == "GetExternalIPAddress":
            return 200, {"NewExternalIPAddress": self.address}
        if action == "GetSpecificPortMappingEntry":
            m = self.maps.get(int(a["NewExternalPort"]))
            return (200, {"NewInternalPort": m["port"], "NewInternalClient": m["client"], "NewEnabled": 1,
                          "NewPortMappingDescription": m["name"], "NewLeaseDuration": m["seconds"]}) if m else (714, None)
        if action == "AddPortMapping":
            x, seconds = int(a["NewExternalPort"]), int(a["NewLeaseDuration"])
            if self.kw.get("only_for_good") and seconds:
                return 725, None
            if x in self.maps and self.maps[x]["client"] != a["NewInternalClient"]:
                return 718, None
            self.maps[x] = {"port": int(a["NewInternalPort"]), "client": a["NewInternalClient"],
                            "name": a["NewPortMappingDescription"], "seconds": self.kw.get("lease", seconds)}
            return 200, {}
        if action == "DeletePortMapping":
            return (200, {}) if self.maps.pop(int(a["NewExternalPort"]), None) else (714, None)
        if action == "GetFirewallStatus":
            return 200, {"FirewallEnabled": 1, "InboundPinholeAllowed": self.kw.get("pinholes", 1)}
        if action == "AddPinhole":
            self.pins["41"] = a
            return 200, {"UniqueID": "41"}
        if action == "UpdatePinhole":
            return (200, {}) if a["UniqueID"] in self.pins else (704, None)
        if action == "DeletePinhole":
            return (200, {}) if self.pins.pop(a["UniqueID"], None) else (704, None)
        return 401, None


class DirectBase(PhoneBase):
    def setUp(self):
        super().setUp()
        self.web_port = free_port()
        self.access = sl.DirectAccess()
        for name, value in (("PHONE_WEB_PORT", self.web_port), ("DIRECT", self.access), ("DIRECT_RETRY", 1.0), ("DIRECT_PACE", 0.2)):
            self.patch(name, value)
        # Never this computer's own firewall rules (they differ, and Windows adds one when a test listens), and never a
        # listener beyond 127.0.0.1: on a person's Windows it would open Windows' own question.
        self.patch("direct_firewall", lambda: None)
        self.patch("dashboard_server", self.server)
        self.addCleanup(self.stop_all)
        self.webs = []
        os.environ["STUDIO_LOCK_FAKE_GATEWAY"] = FAKE
        self.addCleanup(os.environ.pop, "STUDIO_LOCK_FAKE_GATEWAY", None)
        self.patch("DIRECT_PORTS", {"pcp": free_port(), "ssdp": free_port()})   # nobody answers there
        sl.Strangers.KNOWN.clear()
        sl._OUTSIDE_TRIED.clear()

    @staticmethod
    def server(*a, **kw):
        if kw.get("remote") and "_loopback_for_tests" not in kw:
            kw["_loopback_for_tests"] = True
        return REAL_SERVER(*a, **kw)

    def stop_all(self):
        for w in self.webs:
            w.stop()
        self.access.users.clear()
        self.access.wake.set()
        t = self.access.thread
        if t:
            t.join(10)

    def patch(self, name, value):
        p = mock.patch.object(sl, name, value)
        p.start()
        self.addCleanup(p.stop)

    def router(self, *speaks, **kw):
        r = Router(speaks, **kw)
        self.addCleanup(r.close)
        self.patch("DIRECT_PORTS", r.ports)
        return r

    def on(self):
        sl.phone_outside_set(True, by="the test")

    def audit_rows(self):
        p = sl.person_path("audit.jsonl")
        with open(p, encoding="utf-8") as f:
            return [json.loads(x) for x in f if "direct connection" in x]


class Ways(DirectBase):
    """Each way to ask the router: what it grants, and everything that isn't a real way in."""

    def open(self, ext=40123, fixed=False, **kw):
        return sl.direct_open(dict(NET, **kw.pop("net", {})), 47824, ext, fixed=fixed, **kw)

    def test_each_way_gives_a_public_port_and_takes_it_back(self):
        for speaks, how in ((("pcp",), "pcp"), (("pmp",), "pmp"), (("igd",), "igd")):
            r = self.router(*speaks)
            got = self.open()
            self.assertEqual((got["how"], got["addr"], got["port"], got["inner"]), (how, PUBLIC, 40123, 47824))
            self.assertAlmostEqual(got["until"], time.time() + sl.DIRECT_LEASE, delta=5)
            self.assertEqual({k: v["port"] for k, v in r.maps.items()}, {40123: 47824})
            again = self.open(known=got)                                # renewed: the same way, the same port
            self.assertEqual((again["how"], again["port"], len(r.maps)), (how, 40123, 1))
            sl.direct_close(again)
            self.assertEqual(r.maps, {}, how)

    def test_ppp_and_the_newer_service_work_too(self):
        for kind in (WAN2, PPP):
            self.router("igd", services=["urn:x:service:Other:1", kind])
            self.assertEqual(self.open()["service"], kind)

    def test_a_port_it_didnt_ask_for_is_used_only_where_any_will_do(self):
        r = self.router("pcp", other_port=51000)
        self.assertEqual(self.open()["port"], 51000)
        self.assertFalse(self.open(fixed=True))
        self.assertEqual(r.maps, {})                                    # taken back, never left open

    def test_carrier_nat_two_routers_and_odd_addresses_are_no_way_in_and_leave_nothing(self):
        for bad in ("100.70.1.2", "192.168.0.7", "10.1.2.3", "172.16.0.9", "0.0.0.0", "127.0.0.1", "169.254.3.4",
                    "203.0.113.5", "224.0.0.5", "255.255.255.255", "198.18.0.4", "192.88.99.1", "9.9.9", "", None, "x" * 99):
            self.assertIsNone(sl.direct_public(bad, 4), bad)
        self.assertEqual(sl.direct_public(PUBLIC, 4), PUBLIC)
        for how in ("pcp", "pmp", "igd"):
            for bad in ("100.70.1.2", "192.168.0.7"):
                r = self.router(how, address=bad)
                self.assertFalse(self.open(), (how, bad))
                self.assertEqual(r.maps, {}, (how, bad))

    def test_a_refusal_or_silence_is_no_way_in(self):
        for how, kw in (("pcp", {"code": 2}), ("pmp", {"code": 2}), ("igd", {"soap_error": 606}), ("none", {}), ("none", {"silent": True})):
            r = self.router(how, **kw)
            t = time.monotonic()
            self.assertFalse(self.open(), how)
            self.assertLess(time.monotonic() - t, 15)
            self.assertEqual(r.maps, {})
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GATEWAY": ""}):
            self.assertIsNone(self.open(net=sl.direct_net()))            # no router at all

    def test_a_mapping_for_good_or_for_too_long_is_not_kept(self):
        for kw in ({"only_for_good": True}, {"lease": 0}, {"lease": 604800}):
            r = self.router("igd", **kw)
            self.assertFalse(self.open(), kw)
            self.assertEqual(r.maps, {}, kw)
        for how in ("pcp", "pmp"):
            r = self.router(how, lease=10 ** 6)
            self.assertFalse(self.open(), how)
            self.assertEqual(r.maps, {})

    def test_someone_elses_mapping_is_never_touched(self):
        other = {"port": 80, "client": "192.168.1.9", "name": "game", "seconds": 0}
        mine_by_hand = {"port": 47824, "client": "127.0.0.1", "name": "my own rule", "seconds": 0}
        for there in (other, mine_by_hand):
            r = self.router("igd")
            r.maps[40123] = dict(there)
            got = self.open()
            self.assertNotEqual(got["port"], 40123)
            self.assertEqual(r.maps[40123], there)
            sl.direct_close(got)
            self.assertEqual(r.maps, {40123: there})
            self.assertFalse(self.open(fixed=True))
            self.assertEqual(r.maps, {40123: there})
            r.maps[40123] = dict(other)                                  # it changed hands since: not removed
            sl.direct_close(dict(got, port=40123))
            self.assertEqual(r.maps, {40123: other})

    def test_a_router_that_points_somewhere_else_is_not_followed(self):
        trap = Router(("igd",))                                          # another machine's web server
        self.addCleanup(trap.close)
        for at in ("http://127.0.0.2:%d/root.xml", "http://localhost:%d/root.xml", "https://127.0.0.1:%d/root.xml",
                   "http://127.0.0.1@127.0.0.2:%d/x", "http://127.0.0.1:%d/a b", "http://127.0.0.1:%d0000/x"):
            self.router("igd", location=at % trap.port)
            self.assertFalse(self.open(), at)
        self.assertEqual(trap.asked, [])
        r = self.router("igd", control="http://127.0.0.2:%d/ctl" % trap.port)
        self.assertFalse(self.open())
        self.assertEqual((trap.asked, r.maps), ([], {}))
        self.assertEqual(sl.igd_place("//127.0.0.2/x", "127.0.0.1"), (80, "//127.0.0.2/x"))   # a path, on the router

    def test_garbage_and_oversized_answers_are_refused(self):
        def bad(change):
            def go(d):
                ok = bytearray(struct.pack(">BBBBII12x", 2, 0x81, 0, 0, 600, 7) + d[24:44] + b"\0" * 10 + b"\xff\xff" +
                               socket.inet_aton(PUBLIC))
                return [bytes(change(ok))]
            return go
        self.router("pcp", raw=bad(lambda b: b))
        self.assertEqual(self.open()["addr"], PUBLIC)                    # (the untouched one is fine)

        def flip(i):
            def go(b):
                b[i] ^= 0xff
                return b
            return go
        for name, change in (("nonce", flip(25)), ("not an answer", flip(1)), ("udp", flip(36)),
                             ("other port", flip(41)), ("short", lambda b: b[:40]), ("long", lambda b: b + b"x" * 1200),
                             ("odd length", lambda b: b + b"x"), ("noise", lambda b: os.urandom(60)),
                             ("no port", lambda b: b[:42] + b"\0\0" + b[44:]), ("no time", lambda b: b[:4] + b"\0" * 4 + b[8:])):
            self.router("pcp", raw=bad(change))
            with mock.patch.object(sl, "igd_find", lambda *a: []), mock.patch.object(sl, "pmp_map", lambda *a: None):
                self.assertFalse(self.open(), "\n" + name)

    def test_hostile_xml_is_refused_before_it_is_parsed(self):
        bomb = ('<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;">]>'
                '<root><service><serviceType>&b;</serviceType></service></root>')
        good = Router().description()
        for text in (bomb.encode(), bomb.encode("utf-16"), good.encode("utf-16"), b"<root>", b"", b"\0" + good.encode(),
                     b"\xff\xfe<", b"<a>" * 20000, good.encode() + b" " * sl.DIRECT_XML_MAX):
            self.assertIsNone(sl.igd_xml(text), text[:30])
        self.assertIsNotNone(sl.igd_xml(good.encode()))
        deep = b"<a>" * 9000 + b"</a>" * 9000
        self.assertIsNotNone(sl.igd_xml(deep))                           # deep, but it can't crash anything
        for kw in ({"describe": bomb}, {"describe": good + "<!--" + "x" * 80000 + "-->"}, {"soap_raw": bomb}):
            r = self.router("igd", **kw)
            self.assertFalse(self.open(), str(kw)[:40])
            self.assertNotIn("AddPortMapping", r.asked)

    def test_an_endless_slow_answer_ends_in_time(self):
        self.router("igd", drip=True)
        t = time.monotonic()
        self.assertIsNone(sl.igd_http("127.0.0.1", sl_port(self), "GET", "/root.xml", seconds=1.0))
        self.assertLess(time.monotonic() - t, 3)

    def test_an_ipv6_pinhole(self):
        me6 = "2606:4700::1234"
        r = self.router("igd", services=[sl.IGD_WALL])
        got = self.open(net={"me6": me6})
        self.assertEqual((got["how"], got["addr"], got["port"]), ("igd6", me6, 47824))
        self.assertEqual({k: r.pins["41"][k] for k in ("InternalClient", "InternalPort", "Protocol", "LeaseTime")},
                         {"InternalClient": me6, "InternalPort": "47824", "Protocol": "6", "LeaseTime": "600"})
        self.assertTrue(self.open(net={"me6": me6}, known=got))
        sl.direct_close(got)
        self.assertEqual(r.pins, {})
        self.router("igd", services=[sl.IGD_WALL], pinholes=0)
        self.assertFalse(self.open(net={"me6": me6}))
        for bad in ("fd7a:115c:a1e0::5", "fe80::1", "2001:db8::1", "2002:909:909::1", "::ffff:9.9.9.9", "2606:4700::1%eth0"):
            self.assertIsNone(sl.direct_public(bad, 6), bad)

    @unittest.skipUnless(socket.has_ipv6, "no IPv6 here")
    def test_a_pcp_pinhole_must_be_this_computers_own_address(self):
        seen = []

        def asks(gw, me, port, ext, nonce, seconds, addr=None):
            seen.append((gw, me, seconds))
            return {"addr": "2606:4700::9", "port": port, "seconds": 600}
        with mock.patch.object(sl, "pcp_map", asks):
            net = {"gw": None, "me": None, "gw6": "fe80::1%2", "me6": "2606:4700::1234"}
            self.assertFalse(sl.direct_open(net, 47824, 40123))
            self.assertEqual(seen, [("fe80::1%2", "2606:4700::1234", 600), ("fe80::1%2", "2606:4700::1234", 0)])
            self.assertTrue(sl.direct_open(dict(net, me6="2606:4700::9"), 47824, 40123))

    def test_the_real_route_table_is_read_without_sending_anything(self):
        find = sl._gateway_windows if sl.IS_WIN else sl._gateway_mac if sys.platform == "darwin" else sl._gateway_linux
        for v6 in (False, True):
            got = find(v6)
            if got is not None:
                self.assertEqual(ipaddress.ip_address(got.split("%")[0]).version, 6 if v6 else 4)
        os.environ.pop("STUDIO_LOCK_FAKE_GATEWAY")
        self.assertEqual(sl.direct_net(), {"gw": None, "me": None, "gw6": None, "me6": None})   # never in a test

    def test_linux_route_tables(self):
        four = ("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
                "wlan0\t00000000\t%s\t0003\t0\t0\t600\t00000000\t0\t0\t0\n"
                "eth0\t00000000\t%s\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"
                "eth0\t0001A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n") % tuple(
            "%08X" % struct.unpack("=I", socket.inet_aton(x))[0] for x in ("10.0.0.1", "192.168.1.1"))
        six = ("0" * 32 + " 00 " + "0" * 32 + " 00 fe800000000000000000000000000001 00000400 00000001 00000000 00000003 eth0\n")
        for v6, text, want in ((False, four, "192.168.1.1"), (True, six, "fe80:0000:0000:0000:0000:0000:0000:0001%eth0"),
                               (False, "junk\n", None), (True, "", None)):
            with mock.patch.object(sl, "open", mock.mock_open(read_data=text), create=True):
                self.assertEqual(sl._gateway_linux(v6), want)

    def test_windows_firewall_rules_are_read_right(self):
        exe = os.path.join("C:\\Py", "pythonw.exe")
        rule = "v2.31|Action=%s|Active=%s|Dir=In|Protocol=%s|Profile=Private|App=" + exe + "|Name=Python|"
        block, allow = rule % ("Block", "TRUE", 6), rule % ("Allow", "TRUE", 6)
        both = block.replace("Private", "Public")                        # what Windows keeps when only private ones are ticked
        for rules, on, want in (([both, allow], ("Private",), None), ([both, allow], ("Public",), "block"),
                                ([both, allow], (), None), ([both, allow], ("Private", "Public"), "block"),
                                ([block.replace("Profile=Private|", "")], ("Domain",), "block")):
            self.assertEqual(sl.firewall_says(rules, exe, on), want, (rules, on))
        for rules, want in (([], None), ([block], "block"), ([block, allow], "block"), ([allow], None),
                            ([rule % ("Block", "FALSE", 6)], None), ([rule % ("Block", "TRUE", 17)], None),
                            ([block.replace("Dir=In", "Dir=Out")], None), ([block.replace("Py", "Other")], None)):
            self.assertEqual(sl.firewall_says(rules, exe), want, rules)


class WindowsFirewall(unittest.TestCase):
    @unittest.skipUnless(sl.IS_WIN, "Windows' own rules")
    def test_the_real_rules_can_be_read(self):
        rules = sl._firewall_rules()
        self.assertTrue(rules)
        self.assertIn(REAL_FIREWALL(), (None, "block"))
        if os.environ.get("GITHUB_ACTIONS") != "true":
            return
        with socket.socket() as s:                       # a throwaway machine only: what Windows does the first time
            s.bind(("0.0.0.0", 0))                       # this Python listens for others
            s.listen(1)
            end = time.monotonic() + 10
            while REAL_FIREWALL() is None and time.monotonic() < end:
                time.sleep(0.5)
        exe = os.path.basename(sys.executable).lower()
        sys.stderr.write("\nWindows Firewall, after this Python listened: %s; rules naming it: %s\n" % (
            REAL_FIREWALL(), sorted(re.sub(r"\|App=.*", "", r) for r in sl._firewall_rules() if exe in r.lower())))
        self.assertIn(REAL_FIREWALL(), (None, "block"))


def sl_port(case):
    """The stand-in router's web port, as its own answer gives it."""
    return sl.igd_find("127.0.0.1", "127.0.0.1")[0][0]


class Switch(DirectBase):
    """The switch itself: whose it is, and what it changes."""

    def test_off_by_default_and_nothing_is_asked_or_written(self):
        r = self.router("pcp", "pmp", "igd")
        self.assertFalse(sl.phone_outside())
        w = self.web()
        h = self.host()
        self.open_pairing()
        sl.phone_web_open_pairing()
        if sl.phone_support() is None:
            self.assertTrue(self.until(lambda: h.listening))
        time.sleep(1.2)
        w.refresh()
        self.assertEqual((r.asked, self.access.thread), ([], None))
        self.assertFalse(os.path.exists(sl.person_path(sl.DIRECT_FILE)))
        with open(sl.person_path("phones.json"), encoding="utf-8") as f:
            self.assertNotIn("outside", f.read())                        # the file is what it always was
        self.assertEqual(sl.phone_web_view()["direct"]["word"], "Off")

    def web(self, **kw):
        w = sl.PhoneWeb(None, "test")
        self.webs.append(w)
        return w

    def test_a_changed_file_reads_as_off(self):
        self.on()
        self.assertTrue(sl.phone_outside())
        p = sl.person_path("phones.json")
        with open(p, encoding="utf-8") as f:
            good = json.load(f)
        sl.phone_outside_set(False, by="x")
        with open(p, encoding="utf-8") as f:
            off = json.load(f)
        for bad in ({"data": dict(off["data"], outside=True), "sig": off["sig"]}, {"data": good["data"], "sig": "0" * 64},
                    {"data": dict(good["data"], port=5000), "sig": good["sig"]}, {"data": good["data"]}, [], "x"):
            with open(p, "w", encoding="utf-8") as f:
                json.dump(bad, f)
            self.assertFalse(sl.phone_outside(), str(bad)[:60])
        with open(p, "w", encoding="utf-8") as f:
            json.dump(good, f)
        self.assertFalse(sl.phone_outside())                             # its own old, rightly signed copy: off is off
        self.on()
        self.assertTrue(sl.phone_outside())
        os.remove(sl.person_path("person.key"))
        self.assertFalse(sl.phone_outside())

    def test_only_true_counts(self):
        for v in (1, True, "true", "on", [1], None, False, {"id": "x"}, {"id": "0" * 32}, {"id": "0" * 32, "mark": [1]},
                  {"id": "0" * 32, "mark": [True, 1]}):
            self.assertNotIn("outside", sl._phone_clean({"outside": v}))

    def test_no_agent_route_turns_it_on(self):
        code, said = self.cli("phone", "direct", "on")[:2]
        self.assertNotEqual(code, 0)
        self.assertIn("Only you turn it on", said)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"phone": {"outside": True, "networks": ["0.0.0.0/0", "8.0.0.0/8"]}, "outside": True}, f)
        self.assertFalse(sl.phone_outside())
        self.assertFalse(sl.phone_peer_ok("8.8.8.8", sl.phone_networks(sl.load_config(sl.config_path()))))
        self.assertNotIn("outside", json.dumps(sl.MCP_TOOLS) if hasattr(sl, "MCP_TOOLS") else "")
        self.assertFalse({"/api/act", "/api/phone/outside/off"} & set(sl.DASH_REMOTE_POST))   # nor a paired phone
        self.on()
        self.assertEqual(self.cli("phone", "direct", "off")[0], 0)                    # off: anyone
        self.assertFalse(sl.phone_outside())

    def test_the_glass_turns_it_off_and_restore_leaves_it_off(self):
        self.on()
        with mock.patch.object(sl, "proc_table", lambda *a, **k: {os.getpid(): (1, 0, 0, "python")}):
            code, said = sl._run_quiet(sl.break_glass, confirmed="the person")
        self.assertEqual(code, 0, said)
        self.assertFalse(sl.phone_outside())
        self.assertEqual(sl._run_quiet(sl.restore, confirmed="the person")[0], 0)
        self.assertFalse(sl.phone_outside())
        self.assertEqual(len(self.audit_rows()), 2)

    def test_a_broken_glass_counts_as_off_even_if_the_file_couldnt_be_written(self):
        self.on()
        sl.write_json(sl.person_path("lockdown.json"), {"since": "2026-12-21T00:00:00", "by": "the person"})
        self.assertFalse(sl.phone_outside())

    def test_one_audit_row_for_on_off_and_a_new_address_and_never_the_address(self):
        r = self.router("pcp")
        self.on()
        self.on()                                                        # already on: nothing new to write
        sl.phone_web_open_pairing()
        w = self.web()
        self.access.look(w)
        self.assertEqual(sl.direct_wait("web", 15)[0], PUBLIC)
        r.address = "8.8.4.4"
        self.access.at["web"]["next"] = 0.0
        self.assertTrue(self.until(lambda: (sl.direct_now("web") or ("",))[0] == "8.8.4.4", 15))
        sl.phone_outside_set(False, by="the test")
        sl.phone_outside_set(False, by="the test")
        rows = self.audit_rows()
        self.assertEqual(len(rows), 3, rows)
        self.assertNotRegex(json.dumps(rows), r"9\.9\.9\.9|8\.8\.4\.4")
        self.assertTrue(self.until(lambda: not r.maps, 10))              # and the way in is closed


class Kept(DirectBase):
    """The way in is there only while it is needed, is kept, comes back by itself, and is taken back."""

    def go(self):
        self.on()
        sl.phone_web_open_pairing()
        self.access.look(self)
        return sl.direct_wait("web", 20)

    def test_nothing_is_asked_until_a_phone_needs_it(self):
        r = self.router("pcp")
        self.on()
        self.access.look(self)
        time.sleep(1.5)
        self.assertEqual(r.asked, [])
        sl.phone_web_open_pairing()
        self.assertEqual(sl.direct_wait("web", 15)[0], PUBLIC)

    def test_the_file_must_be_signed_and_the_lease_not_over(self):
        self.router("pcp")
        self.assertTrue(self.go())
        p = sl.person_path(sl.DIRECT_FILE)
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        self.access.leave(self)
        d["data"]["web"]["route"] = dict(addr="8.8.8.8", port=80, until=time.time() + 500)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f)
        self.assertIsNone(sl.direct_now("web"))                          # another program's address: never in a QR code
        d = {"web": {"state": "ready", "route": {"addr": PUBLIC, "port": 80, "until": time.time() - 1}}}
        sl.write_json(p, {"data": d, "sig": sl._direct_sig(sl.person_key(), d)})
        self.assertIsNone(sl.direct_now("web"))

    def test_it_is_renewed_and_a_router_that_restarted_gets_it_again(self):
        r = self.router("igd")
        addr, port = self.go()
        n = r.asked.count("AddPortMapping")
        nxt = self.access.at["web"]["next"] - time.time()
        self.assertTrue(sl.DIRECT_LEASE * 0.45 < nxt < sl.DIRECT_LEASE * 0.65, nxt)
        r.maps.clear()                                                   # it forgot everything
        self.access.at["web"]["next"] = 0.0
        self.assertTrue(self.until(lambda: r.asked.count("AddPortMapping") > n and port in r.maps, 15))
        self.assertTrue(self.until(lambda: sl.direct_now("web") == (addr, port), 15),       # the same port: a paired
                        sl.direct_now("web"))                            # phone still finds it (once it is written down)

    def test_another_network_is_noticed(self):
        r = self.router("pcp")
        self.go()
        self.assertTrue(r.maps)
        self.access.routes["web"]["net"] = dict(NET, gw="127.0.0.9")     # what it had belongs to another network
        n = len(r.asked)
        self.assertTrue(self.until(lambda: len(r.asked) > n, 15))
        self.assertTrue(self.until(lambda: sl.direct_now("web"), 15))
        n = len(r.asked)
        self.access.routes["web"]["net"]["me6"] = "2606:4700::7"         # only its IPv6 address changed (they often do)
        time.sleep(1.5)
        self.assertEqual(len(r.asked), n)                                # what works over IPv4 stays as it is

    def test_off_and_stopping_take_it_back(self):
        r = self.router("pcp")
        self.go()
        self.assertTrue(r.maps)
        sl.phone_outside_set(False, by="the test")
        self.assertIsNone(sl.direct_now("web"))                          # at once
        self.assertTrue(self.until(lambda: not r.maps, 10))
        self.assertTrue(self.until(lambda: not (self.access.thread and self.access.thread.is_alive()), 5))
        self.assertTrue(self.go())
        self.assertTrue(r.maps)
        self.access.leave(self)                                          # the last listener stops
        self.assertEqual(r.maps, {})

    def test_what_a_crash_left_is_taken_over(self):
        r = self.router("pcp")
        addr, port = self.go()
        nonce = self.access.routes["web"]["nonce"]
        self.access.users.clear()
        with mock.patch.object(self.access, "end", self.access.let_go):   # (the system frees the lock)
            self.access.wake.set()
            self.access.thread.join(10)                                  # it ended without a word
        self.assertTrue(r.maps)
        two = sl.DirectAccess()
        self.assertTrue(two.hold())
        self.assertEqual(two.routes["web"]["nonce"], nonce)
        two.end()
        self.assertEqual(r.maps, {})

    def test_one_process_asks_the_router(self):
        one, two = sl.DirectAccess(), sl.DirectAccess()
        self.assertTrue(one.hold())
        self.assertFalse(two.hold())
        one.let_go()
        self.assertTrue(two.hold())
        two.let_go()

    def test_no_way_in_says_so_and_looks_again_by_itself(self):
        r = self.router(address="100.70.0.1")
        self.assertIsNone(self.go())
        self.assertEqual(sl.direct_state(), "none")
        got = sl.phone_web_view()["direct"]
        self.assertEqual((got["on"], got["word"], got["line"]), (True, "Not connected", sl.OUTSIDE_NONE))
        r.speaks, r.address = {"pcp"}, PUBLIC                            # the provider or the router changed
        self.assertTrue(self.until(lambda: sl.direct_state() == "ready", 25))

    def test_a_windows_firewall_block_is_said_plainly(self):
        r = self.router("pcp")
        with mock.patch.object(sl, "direct_firewall", lambda: "block"):
            self.assertIsNone(self.go())
            self.assertEqual(sl.phone_web_view()["direct"]["line"], sl.OUTSIDE_BLOCKED)
        self.assertEqual(r.maps, {})


class Off(DirectBase):
    """Off always wins (review of Dec 22, 2026)."""

    def hold_the_lock(self):
        """Another live process holds phones.json's lock for as long as this test runs."""
        p = sl.person_path("phones.json") + ".lock"
        with open(p, "w") as f:
            f.write("%d deadbeef" % os.getppid())
        self.addCleanup(lambda: os.path.exists(p) and os.remove(p))

    def test_off_is_at_once_even_while_the_file_is_locked(self):
        self.on()
        self.hold_the_lock()
        t = time.monotonic()
        self.assertTrue(sl.phone_outside_set(False, by="an agent"))
        self.assertLess(time.monotonic() - t, 3)
        self.assertFalse(sl.phone_outside())
        self.assertEqual([x["what"].split(": ")[1] for x in self.audit_rows()], ["on", "off"])

    def test_restore_never_brings_it_back(self):
        self.on()
        self.hold_the_lock()
        with mock.patch.object(sl, "proc_table", lambda *a, **k: {os.getpid(): (1, 0, 0, "python")}):
            code, said = sl._run_quiet(sl.break_glass, confirmed="the person")
        self.assertEqual(code, 0, said)
        self.assertEqual(sl._run_quiet(sl.restore, confirmed="the person")[0], 0)
        self.assertFalse(sl.phone_outside())
        self.assertEqual([x["state"] for x in self.audit_rows()], ["on", "off"])

    def test_restore_itself_turns_it_off_whatever_happened_meanwhile(self):
        sl.write_json(sl.person_path("lockdown.json"), {"since": "2026-12-22T00:00:00", "by": "the person"})
        with mock.patch.object(sl, "lockdown", lambda: None):
            self.on()
            self.assertTrue(sl.phone_outside())
        self.assertEqual(sl._run_quiet(sl.restore, confirmed="the person")[0], 0)
        self.assertFalse(sl.phone_outside())

    def test_old_copies_put_back_stay_off(self):
        import shutil
        files = [sl.person_path(n) for n in ("phones.json", sl.OUTSIDE_MARK)]
        self.on()
        for p in files:
            shutil.copy2(p, p + ".old")
        sl.phone_outside_set(False, by="the test")
        shutil.copy2(files[0] + ".old", files[0])                        # the signed "on" alone
        self.assertFalse(sl.phone_outside())
        shutil.copy2(files[1] + ".old", files[1])                        # both, written into the files that are there
        self.assertEqual(sl._outside_mark()[0], sl.load_phones()["data"]["outside"]["id"])
        self.assertFalse(sl.phone_outside())
        for p in files:                                                  # both, moved over them
            shutil.copy2(p, p + ".new")
            os.replace(p + ".new", p)
        self.assertFalse(sl.phone_outside())

    def test_the_marker_kept_under_another_name_doesnt_count_either(self):
        import shutil
        phones, mark = (sl.person_path(n) for n in ("phones.json", sl.OUTSIDE_MARK))
        self.on()
        shutil.copy2(phones, phones + ".old")
        os.link(mark, mark + ".kept")
        sl.phone_outside_set(False, by="the test")
        os.replace(mark + ".kept", mark)
        shutil.copy2(phones + ".old", phones)
        self.assertFalse(sl.phone_outside())

    def test_on_without_a_yes_in_the_log_is_written_down_once(self):
        self.on()
        self.access.look(self)
        self.assertTrue(self.until(lambda: self.access.vouched, 5))
        self.assertEqual(len(self.audit_rows()), 1)                      # its Yes is there: nothing to add
        self.access.leave(self)
        os.remove(sl.person_path("audit.jsonl"))                         # a program that signs for itself leaves no Yes
        for _ in range(2):
            self.access.vouched = None
            self.access.look(self)
            self.assertTrue(self.until(lambda: self.access.vouched, 5))
            self.access.leave(self)
        self.assertEqual([("no Yes" in x["what"], x["by"]) for x in self.audit_rows()], [(True, "unknown")])

    def test_turned_off_while_the_box_asked_stays_off(self):
        seen = sl._outside_mark()
        sl.phone_outside_set(False, by="an agent")
        with open(sl.person_path("phones.json"), "a"):
            pass
        sl.outside_set_mark("off x")
        with self.assertRaises(sl.BoardError):
            sl.phone_outside_set(True, by="the person", seen=seen)
        self.assertFalse(sl.phone_outside())

    def test_undo_setup_closes_everything_and_its_box_says_so(self):
        self.on()
        sl.phone_web_pair(sl.phone_web_open_pairing()["code"], "Pixel")
        self.open_pairing()
        with mock.patch.object(sl, "setup_undo", lambda *a, **k: 0), \
                mock.patch.object(sl, "setup_manifest", lambda: {"files": {}}):
            ok, said = sl.undo_setup()
        self.assertIn("Closed to phones", said)
        d = sl.load_phones()["data"]
        self.assertEqual((sl.phone_outside(), d["on"], d["pairing"], sl.PhoneWeb.wanted(d), len(d["browsers"])),
                         (False, False, None, False, 1))
        self.assertIn("closes this computer to phones", sl.UNDO_QUESTION)
        os.environ["STUDIO_LOCK_FAKE_PHONE_ADDRS"] = "192.168.1.20,100.101.102.103,fd7a:115c:a1e0::5"
        v = sl.phone_web_view()                                          # and the page says nothing opens over Tailscale
        self.assertNotIn("Your paired phones open", v["line"])
        self.assertIn("only after you click", v["line"])
        self.assertEqual(v["foot"], "Only this computer can open this page.")
        sl.phone_web_open_pairing()
        self.assertTrue(sl.PhoneWeb.wanted())                            # a new code opens it again

    def test_a_search_under_way_ends_at_once(self):
        self.router(silent=True)
        self.patch("DIRECT_PACE", 2.0)                                   # a router that never answers: about 15 s
        self.on()
        sl.phone_web_open_pairing()
        self.access.look(self)
        self.assertTrue(self.until(lambda: sl.direct_state() == "looking", 5))
        t = time.monotonic()
        sl.phone_outside_set(False, by="the test")
        self.assertTrue(self.until(lambda: not (self.access.thread and self.access.thread.is_alive()), 8))
        self.assertLess(time.monotonic() - t, 5)


HOLD = """import ctypes, sys
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.restype = ctypes.c_void_p
k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                          ctypes.c_uint32, ctypes.c_void_p]
for p in sys.argv[2:]:
    h = k.CreateFileW(p, 0x80000000, int(sys.argv[1]), None, 3, 0, None)
    assert h not in (None, ctypes.c_void_p(-1).value), (p, ctypes.get_last_error())
print("held", flush=True)
sys.stdin.read()
"""


class OneWayIsEnough(DirectBase):
    """On needs every proof to be good; off needs one way to work, tries them all and says what is true (second review of
    Dec 22, 2026)."""
    WAYS = ("_outside_write_over", "_outside_spoil", "outside_set_mark", "change_phones")

    def forget(self):
        """What another process would see: nothing this one remembers."""
        sl._OUTSIDE_GONE.clear()
        sl._OUTSIDE_READ.clear()
        sl._PHONES_READ.clear()

    def seen_off(self):
        self.forget()
        self.assertFalse(sl.phone_outside())
        code, said = self.cli("phone", "list")[:2]                       # and really another process
        self.assertEqual(code, 0, said)
        self.assertIn("(the owner's switch) is off", said)

    def mark(self):
        return sl.person_path(sl.OUTSIDE_MARK)

    def glass(self):
        with mock.patch.object(sl, "proc_table", lambda *a, **k: {os.getpid(): (1, 0, 0, "python")}):
            return sl._run_quiet(sl.break_glass, confirmed="the person")

    def test_the_marker_stays_the_same_while_nobody_touches_it(self):
        self.on()
        was = sl._outside_file()
        end = time.monotonic() + 3
        while time.monotonic() < end:                                    # read, listed and looked at by others all along
            with open(self.mark(), encoding="utf-8") as f:
                f.read()
            os.stat(self.mark())
            time.sleep(0.2)
        self.assertEqual(sl._outside_file(), was)
        self.forget()
        self.assertTrue(sl.phone_outside())
        self.assertIn("(the owner's switch) is on", self.cli("phone", "list")[1])

    def test_moved_linked_or_touched_it_is_another_marker(self):
        """The system's own change time, on Windows too, with no off and no list of ended turn-ons to help."""
        p = self.mark()
        for what in (lambda: (os.rename(p, p + ".aside"), os.rename(p + ".aside", p)),
                     lambda: (os.link(p, p + ".kept"), os.remove(p), os.rename(p + ".kept", p)),
                     lambda: os.utime(p)):
            self.on()
            self.assertTrue(sl.phone_outside())
            time.sleep(0.05)                                             # (a clock that ticks every 16 ms)
            what()
            self.seen_off()

    def test_moved_aside_off_and_moved_back_stays_off(self):
        self.on()
        p = self.mark()
        os.rename(p, p + ".aside")
        self.assertFalse(sl.phone_outside())
        self.assertTrue(sl.phone_outside_set(False, by="the test"))      # it already looked off: ended all the same
        self.assertEqual([x["state"] for x in self.audit_rows()], ["on", "off"])
        self.assertNotIn("outside", sl.load_phones()["data"])
        os.replace(p + ".aside", p)
        self.seen_off()

    def test_each_way_alone_is_enough(self):
        def no(*a, **kw):
            raise PermissionError(13, "Permission denied")
        for alone in self.WAYS + ("times", "empty"):
            self.forget()
            self.on()
            spoil = sl._outside_spoil
            with mock.patch.multiple(sl, **{n: no for n in self.WAYS if n != alone}):
                if alone in ("times", "empty"):
                    sl._outside_spoil = lambda how, a=alone: spoil(how) if how == a else no()
                self.assertEqual(sl.outside_turn_off("the test"), (True, ""), alone)
                self.forget()
                self.assertFalse(sl.phone_outside(), alone)
            sl._outside_spoil = spoil

    def test_when_no_way_works_it_says_so_everywhere_and_keeps_trying(self):
        def no(*a, **kw):
            raise PermissionError(13, "Permission denied")
        self.on()
        key = sl.phone_web_pair(sl.phone_web_open_pairing()["code"], "Pixel")[1]["key"]
        self.assertTrue(key)
        srv = REAL_SERVER(None, self.web_port, TOKEN, {"on": False})
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with mock.patch.multiple(sl, **{n: no for n in self.WAYS}):
            with self.assertRaises(sl.StillOn) as e:
                sl.phone_outside_set(False, by="the test")
            self.assertRegex(str(e.exception), "^It is still on: .*Permission denied")
            self.assertFalse(sl.phone_outside())                         # what this process answers has ended
            c = http.client.HTTPConnection("127.0.0.1", self.web_port, timeout=20)
            c.request("POST", "/api/phone/outside/off", "{}", {"x-studio-token": TOKEN, "content-type": "application/json",
                                                               "origin": "http://127.0.0.1:%d" % self.web_port})
            r = c.getresponse()
            self.assertEqual((r.status, json.loads(r.read())["error"]), (409, "still_on"))
            c.close()
            v = sl.phone_web_view()
            self.assertEqual((v["direct"]["on"], v["direct"]["word"]), (True, "On"))
            self.assertIn("It is still on", v["direct"]["line"])
            self.assertNotIn("Only this computer", v["foot"])
            run = sl._run_quiet(sl.phone_command, mock.Mock(action="direct", target="off"), None)
            self.assertEqual(run[0], 1)
            self.assertIn("It is still on", run[1])
            code, said = self.glass()
            self.assertEqual(code, 1)
            self.assertIn("It is still on", said)
            self.assertTrue(sl.lockdown())                               # the glass is broken all the same
            code, said = sl._run_quiet(sl.restore, confirmed="the person")
            self.assertEqual(code, 1)
            self.assertRegex(said, "Agents may book jobs again.*It is still on")
            self.assertFalse(sl.lockdown())                              # and never stays broken because of this
            with self.assertRaises(sl.StillOn):
                sl.phones_closed("the test", "undo setup")
        self.assertIn("still_on", self.source("do_POST"))
        sl._OUTSIDE_TRIED.clear()
        sl.outside_noticed()                                             # as soon as a way works again
        self.assertEqual(sl.outside_still_on(), "")
        self.seen_off()
        self.assertEqual([x["state"] for x in self.audit_rows()], ["on", "off"])

    @staticmethod
    def source(name):
        with open(sl.__file__, encoding="utf-8") as f:
            text = f.read()
        return text[text.index("def %s(" % name):][:9000]

    def test_why_it_is_still_on_is_said_in_the_systems_few_words_everywhere(self):
        def no(*a, **kw):
            raise PermissionError(13, "Permission denied")

        def long(*a, **kw):
            raise sl.BoardError("NO ACCESS: a paragraph for AI agents. Don't retry. Tell the person.")
        self.on()
        with mock.patch.multiple(sl, change_phones=long, _outside_write_over=long, _outside_spoil=no, outside_set_mark=no):
            said = sl.outside_turn_off("the test")[1]
            self.assertIn(" (Permission denied). Close", said)
            self.assertNotRegex(said, "AI agents|something undid")
            self.assertEqual(sl.phone_web_view()["direct"]["line"], said)    # the page, later, the same
            self.assertIn(said, sl._run_quiet(sl.phone_command, mock.Mock(action="direct", target="off"), None)[1])
        with mock.patch.multiple(sl, **{n: long for n in self.WAYS}):    # no reason of the system's: none is said
            said = sl.outside_turn_off("the test")[1]
            self.assertIn(". Close whatever", said)
            self.assertNotIn("(", said)

    def test_a_folder_in_the_markers_place(self):
        self.on()
        os.remove(self.mark())
        os.makedirs(os.path.join(self.mark(), "x"))
        self.assertFalse(sl.phone_outside())
        code, said = self.glass()
        self.assertEqual(code, 0, said)
        code, said = sl._run_quiet(sl.restore, confirmed="the person")
        self.assertEqual((code, bool(sl.lockdown())), (0, False), said)
        self.seen_off()
        with self.assertRaises((OSError, sl.BoardError)):                # and it can't be turned on over it
            sl.phone_outside_set(True, by="the test")
        self.seen_off()

    def test_a_glass_that_cant_lock_down_still_stops_the_jobs_and_says_so(self):
        self.on()
        real = sl.write_json

        def no(p, *a, **kw):
            if os.path.basename(p) == "lockdown.json":
                raise PermissionError(13, "Permission denied")
            return real(p, *a, **kw)
        with mock.patch.object(sl, "write_json", no):
            code, said = self.glass()
        self.assertEqual(code, 1)
        self.assertRegex(said, "Glass broken. Stopped 0 jobs.*new jobs can still start")
        self.assertNotIn("nothing new starts", said)
        self.seen_off()

    def test_a_full_disk(self):
        self.on()
        def full(*a, **kw):
            raise OSError(28, "No space left on device")
        with mock.patch.object(sl, "write_json", full):
            self.assertEqual(sl.outside_turn_off("the test"), (True, ""))
        self.seen_off()

    @unittest.skipIf(sl.IS_WIN or hasattr(os, "getuid") and os.getuid() == 0, "root may write anywhere")
    def test_a_folder_nothing_can_be_written_in(self):
        self.on()
        d = os.path.dirname(self.mark())
        os.chmod(d, 0o500)
        self.addCleanup(os.chmod, d, 0o700)
        self.assertEqual(sl.outside_turn_off("the test"), (True, ""))
        self.forget()
        self.assertFalse(sl.phone_outside())
        os.chmod(d, 0o700)
        self.seen_off()
        self.on()
        os.chmod(d, 0o500)
        code, said = self.glass()                                        # it stops what runs, and says what it couldn't do
        self.assertEqual(code, 1)
        self.assertIn("new jobs can still start", said)
        self.assertNotIn("nothing new starts", said)
        os.chmod(d, 0o700)
        self.seen_off()

    @unittest.skipUnless(sl.IS_WIN, "how Windows shares files")
    def test_another_program_really_holds_the_files_open(self):
        """A second process has the marker open without delete sharing (as most programs' open does), and without any
        sharing; then the same for phones.json too. Off, Break the glass and Restore all end off, for good."""
        for share in (1, 0):
            for names in ((sl.OUTSIDE_MARK,), (sl.OUTSIDE_MARK, "phones.json")):
                for do in ("off", "glass"):
                    with self.subTest(share=share, names=names, do=do):
                        self.forget()
                        self.on()
                        self.assertTrue(sl.phone_outside())
                        time.sleep(0.05)
                        p = subprocess.Popen([sys.executable, "-c", HOLD, str(share)] + [sl.person_path(n) for n in names],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                        self.addCleanup(p.stdout.close)
                        try:
                            self.assertEqual(p.stdout.readline().strip(), "held")
                            with self.assertRaises(OSError):             # it is really held
                                os.replace(self.spare(), self.mark())
                            if do == "off":
                                self.assertEqual(sl.outside_turn_off("the test")[1], "")
                            else:
                                self.assertEqual(self.glass()[0], 0)
                                self.assertEqual(sl._run_quiet(sl.restore, confirmed="the person")[0], 0)
                                self.assertFalse(sl.lockdown())
                            self.forget()
                            self.assertFalse(sl.phone_outside())
                        finally:
                            p.stdin.close()
                            p.wait(20)
                        self.seen_off()                                  # and once it lets go

    def spare(self):
        p = os.path.join(os.path.dirname(self.mark()), "spare")
        with open(p, "w") as f:
            f.write("x")
        return p

    def damaged(self):
        return (b"[" * 100000, b"[" * 16000, b'{"id":' * 20000, b"\xff\xfe\x00", b"", b"null", b'{"id": 5}', b'{"id": ["a"]}', b"x" * 300000)

    def test_a_damaged_file_is_off_everywhere_and_nothing_falls_over(self):
        for name in (sl.OUTSIDE_MARK, "phones.json", sl.OUTSIDE_OVER):
            for bad in self.damaged():
                self.forget()
                p = sl.person_path(sl.OUTSIDE_OVER)
                if os.path.exists(p):
                    os.remove(p)
                self.on()
                self.open_pairing()
                h = sl.PhoneHost(None, "test")
                self.access.here = True
                h.load_state()
                self.assertTrue(h.outside)
                a, b = socket.socketpair()
                h.conns[a] = {"ip": "8.8.8.8", "t": time.time(), "est": True, "dev": None, "revoke": None, "ctl": None,
                              "tried": False, "known": False, "out": True, "turn": 1}
                with open(sl.person_path(name), "wb") as f:
                    f.write(bad)
                h.listen = lambda port: None
                h.refresh()                                              # Phone link
                self.assertFalse(h.outside, (name, bad[:9]))
                self.assertNotIn(a, h.conns)                             # who is connected is let go
                b.close()
                self.assertIsNone(sl.outside_id())
                self.assertEqual(sl.phone_web_view()["direct"]["word"], "Off")   # the page
                w = sl.PhoneWeb(None, "test")                            # the phone page's server
                self.assertNotIn("0.0.0.0", w.refresh())
                w.stop()
                self.assertEqual(sl.outside_turn_off("the test")[1], "")
                self.forget()
                self.assertFalse(sl.phone_outside())
                with open(sl.person_path(sl.OUTSIDE_OVER), "wb") as f:   # a damaged list of ended ones: off, and a new
                    f.write(bad)                                         # Yes still turns it on
                self.on()
                self.assertTrue(sl.phone_outside())
                sl.phone_outside_set(False, by="the test")
        p = os.path.join(self.home, "deep.json")
        for bad in self.damaged():
            with open(p, "wb") as f:
                f.write(bad)
            self.assertFalse(sl._read_json(p) and sl._read_json(p).get("on"))
            sl._OUTSIDE_READ.clear()
            try:
                got = sl._small_json(p, 1)
            except OSError:                                              # too big to be read at all
                got = None
            self.assertNotIsInstance((got or {}).get("id"), str)
        self.assertEqual(self.cli("phone", "list")[0], 0)                # the command
        self.assertEqual(self.cli("phone", "direct", "off")[0], 0)

    def test_damage_in_the_same_tick_of_the_clock_as_the_turn_on_is_seen_too(self):
        """Windows' file times tick about every 16 ms: a marker written over at once looks like the same file (seen on
        Windows Server 2022, Dec 22, 2026)."""
        self.patch("_change_time", lambda p, st: 5)
        for bad in (b"x" * 300000, b"[" * 60):
            self.on()
            self.assertTrue(sl.phone_outside())                          # read, and it could be remembered
            with open(self.mark(), "wb") as f:
                f.write(bad)
            self.assertFalse(sl.phone_outside(), bad[:9])
            sl.outside_turn_off("the test")

    def test_when_the_state_cant_be_read_at_all_nobody_outside_is_answered(self):
        h = sl.PhoneHost(None, "test")
        h.outside = True
        a, b = socket.socketpair()
        h.conns[a] = {"out": True, "ctl": None}
        with mock.patch.object(sl, "load_phones", side_effect=RuntimeError("x")), self.assertRaises(RuntimeError):
            h.load_state(force=True)
        self.assertEqual((h.outside, h.conns), (False, {}))
        b.close()

    def test_off_by_itself_is_written_down_once_and_the_page_says_so(self):
        self.on()
        self.assertEqual(sl.phone_web_view()["direct"]["line"], "")
        time.sleep(0.05)
        os.utime(self.mark())                                            # nobody turned it off
        codes = [subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import studio_lock as s; "
                                   "s.outside_noticed()" % os.path.dirname(os.path.abspath(sl.__file__))], env=dict(os.environ))
                 for _ in range(3)]
        for _ in range(3):
            v = sl.phone_web_view()["direct"]
        self.assertEqual([p.wait(60) for p in codes], [0, 0, 0])
        v = sl.phone_web_view()["direct"]
        self.assertEqual((v["on"], v["word"], v["line"]), (False, "Off", sl.OUTSIDE_LOST))
        rows = self.audit_rows()
        self.assertEqual(len(rows), 2, rows)
        self.assertIn("by itself", rows[1]["what"])
        self.on()
        self.assertEqual(sl.phone_web_view()["direct"]["line"], "")      # turned on again: said no more
        sl.phone_outside_set(False, by="the test")
        self.assertEqual(sl.phone_web_view()["direct"]["line"], "")      # turned off by someone: nothing to say
        self.forget()
        self.on()
        with open(sl.person_path("phones.json"), "w") as f:              # an older phones.json put back over it
            json.dump({"data": {"v": 1}, "sig": "0" * 64}, f)
        with mock.patch.object(sl.time, "time", lambda t=time.time: t() + 60):
            sl.outside_noticed()
        self.assertEqual(sl.outside_line(), sl.OUTSIDE_LOST)

    def test_an_off_that_could_read_nothing_still_leaves_its_line(self):
        self.on()
        for n in (sl.OUTSIDE_MARK, "phones.json"):
            with open(sl.person_path(n), "wb") as f:
                f.write(b"[" * 100000)
        self.forget()
        self.assertEqual(sl.outside_turn_off("the test"), (True, ""))
        self.assertEqual(sl.outside_turn_off("the test"), (False, ""))
        rows = self.audit_rows()
        self.assertEqual([(x["state"], x["turn"]) for x in rows], [("on", rows[0]["turn"]), ("off", rows[0]["turn"])])
        self.assertEqual(sl.outside_line(), "")                          # someone turned it off: not "by itself"

    def test_a_sandboxed_off_beside_the_board_counts_and_is_finished_by_the_others(self):
        self.on()
        own, shared = sl._outside_over_paths()
        turn = sl.outside_id()
        sl.write_json(shared, {"over": [turn]})
        self.assertFalse(sl.phone_outside())
        sl.outside_noticed()
        self.assertNotIn("outside", sl.load_phones()["data"])
        self.assertIn(turn, sl._outside_over(own))
        os.remove(shared)
        self.seen_off()

    def test_a_link_in_the_markers_place_is_never_written_through(self):
        self.on()
        other = os.path.join(self.home, "someone-elses.txt")
        with open(other, "w") as f:
            f.write("keep me")
        for link in (os.link, os.symlink):
            os.remove(self.mark())
            try:
                link(other, self.mark())
            except OSError:                                              # Windows without the right to make links
                with open(self.mark(), "w"):
                    pass
                continue
            self.assertIsNone(sl._outside_file())
            self.assertFalse(sl.phone_outside())
            self.assertEqual(sl.outside_turn_off("the test")[1], "")
            with open(other) as f:
                self.assertEqual(f.read(), "keep me")


class LeftOpen(DirectBase):
    """An ordinary stop gives the port back; what a crash left is taken back later, and nothing says closed before."""

    def service(self, r):
        """The real background service, in a process of its own, with this test's router."""
        import subprocess
        code = ("import sys, os; sys.path[:0] = [%r]\nimport studio_lock as sl\nsl.DIRECT_PORTS = %r\n"
                "sl.PHONE_WEB_PORT = %d\nreal = sl.dashboard_server\n"
                "def server(*a, **k):\n    if k.get('remote'): k['_loopback_for_tests'] = True\n    return real(*a, **k)\n"
                "sl.dashboard_server = server\nsl.direct_firewall = lambda: None\n"
                "sys.exit(sl.service_run(seconds=90))" % (os.path.dirname(os.path.abspath(sl.__file__)), r.ports,
                                                         self.web_port))
        p = subprocess.Popen([sys.executable, "-W", "ignore", "-c", code], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.addCleanup(p.wait)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def started(self):
        r = self.router("pcp")
        self.on()
        sl.phone_web_open_pairing()
        p = self.service(r)
        self.assertTrue(self.until(lambda: r.maps, 40))
        self.assertTrue(self.until(lambda: sl.direct_left_open(), 10))
        return r, p

    def test_an_ordinary_stop_of_the_service_gives_the_port_back(self):
        r, p = self.started()
        if sl.IS_WIN:
            sl.ask_to_stop(p.pid)                                        # what Studio Lock does before Windows ends it
        else:
            p.terminate()                                                # what systemd and launchd send
        p.wait(20)
        self.assertEqual(r.maps, {})
        self.assertIsNone(sl.direct_left_open())

    def test_what_a_crash_left_goes_with_phone_direct_off_or_at_the_next_start(self):
        for off in (True, False):
            r, p = self.started()
            p.kill()
            p.wait(20)
            self.assertTrue(r.maps)
            if off:
                sl.phone_outside_set(False, by="an agent")
                self.assertIn("hasn't closed the port yet", sl.direct_left_text())   # never "closed" before it is
                self.assertIn("hasn't closed the port yet", sl.phone_web_view()["direct"]["line"])
                sl.direct_sweep()
            else:
                sl.change_phones(lambda d: d.update(web_pairing=None))
                sl.outside_set_mark("off")                               # turned off by something that ran nothing else
                self.access.look(self)                                   # the next start
                self.assertTrue(self.until(lambda: not r.maps, 10))
            self.assertEqual(r.maps, {})
            self.assertTrue(self.until(lambda: not sl.direct_left_text(), 5))

    def test_a_router_that_doesnt_answer_the_goodbye_is_said_so(self):
        r = self.router("pcp")
        self.on()
        sl.phone_web_open_pairing()
        self.access.look(self)
        self.assertTrue(sl.direct_wait("web", 15))
        r.speaks, r.kw["silent"] = set(), True
        sl.phone_outside_set(False, by="the test")
        self.assertTrue(self.until(lambda: not (self.access.thread and self.access.thread.is_alive()), 15))
        self.assertIn("by itself by", sl.direct_left_text())
        code, said = sl._run_quiet(sl.phone_command, mock.Mock(action="direct", target="off"), None)
        self.assertEqual(code, 0)
        self.assertIn("hasn't closed the port yet", said)


class Network(DirectBase):
    """The switch belongs to the network it was turned on in."""

    def test_on_another_network_it_asks_nothing_and_says_so_in_one_line(self):
        r = self.router("pcp")
        self.on()
        sl.phone_web_open_pairing()
        self.access.look(self)
        self.assertTrue(sl.direct_wait("web", 15))
        n = len(r.asked)
        os.environ["STUDIO_LOCK_FAKE_GATEWAY"] = FAKE + ",mac=02:00:00:00:00:99"   # a cafe with the same addresses
        self.assertTrue(self.until(lambda: self.access.here is False, 12))
        got = sl.phone_web_view()["direct"]
        self.assertEqual((got["on"], got["word"], got["line"]), (True, "Not connected",
                         "This isn't the network you turned this on in. To use it here, turn it off and on."))
        self.assertIsNone(sl.direct_now("web"))
        time.sleep(1.5)
        self.assertEqual(len(r.asked), n)                                # that network's router is never asked anything
        os.environ["STUDIO_LOCK_FAKE_GATEWAY"] = FAKE                    # home again
        self.assertTrue(self.until(lambda: sl.direct_now("web"), 20))
        self.assertEqual(sl.phone_web_view()["direct"]["line"], "")      # only in that state

    def test_no_router_when_it_was_turned_on_says_not_connected(self):
        os.environ["STUDIO_LOCK_FAKE_GATEWAY"] = ""
        self.on()
        sl.phone_web_open_pairing()
        self.access.look(self)
        self.assertIsNone(sl.direct_wait("web", 10))
        self.assertEqual(sl.phone_web_view()["direct"]["line"], sl.OUTSIDE_NONE)

    def test_the_real_routers_hardware_address_is_read(self):
        os.environ.pop("STUDIO_LOCK_FAKE_GATEWAY")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "0"}):
            gw = sl.direct_net()["gw"]
            mac = sl.gateway_mac(gw) if gw else None
        self.assertTrue(mac is None or re.match(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$", mac), mac)


class Told(DirectBase):
    """No sentence says closed, private or "your own network" while more is open."""

    def test_what_is_said_follows_what_is_true(self):
        self.on()
        self.open_pairing()
        key = sl.phone_web_pair(sl.phone_web_open_pairing()["code"], "Pixel")[1]
        self.assertTrue(key["key"])
        self.assertIn("the internet", sl.phone_line(True, 1))
        self.assertIn("the internet", sl.PHONE_ON_QUESTION % ("red fox", sl.phone_reach()))
        self.assertIn("the internet", sl.PHONE_LINK_QUESTION % ("red fox", sl.phone_reach()))
        self.assertNotIn("your own network, encrypted", sl.PHONE_LINK_QUESTION)
        run = lambda *a: sl._run_quiet(sl.phone_command, mock.Mock(action=a[0], target=a[1] if a[1:] else None), None)[1]
        self.assertIn("direct connection over the internet (the owner's switch) is on", run("list"))
        self.assertNotIn("private Tailscale network", run("list"))       # there is none here
        self.assertIn("can still open it", run("off"))
        self.on()
        sl.change_phones(lambda d: d.update(on=True))
        said = run("direct", "off")
        self.assertIn("Phone link is still on", said)
        self.assertNotIn("the internet (you", said)
        sl.phones_closed("the test", "x")
        self.assertIn("Nothing else here answers phones", run("off"))

    def test_the_page_makes_no_claim_of_its_own(self):
        page = sl.DASHBOARD_HTML
        for x in ("opens no port", "sends nothing", "Only this computer can", "your own network", "listens there only",
                  "nothing sent"):
            self.assertNotIn(x, page)
        os.environ["STUDIO_LOCK_FAKE_PHONE_ADDRS"] = "192.168.1.20,100.101.102.103,fd7a:115c:a1e0::5"
        self.assertEqual(sl.phone_web_view()["foot"], "Only this computer can open this page.")
        sl.phone_web_pair(sl.phone_web_open_pairing()["code"], "Pixel")
        self.assertIn("over Tailscale", sl.phone_web_view()["foot"])


class Search(DirectBase):
    """The UPnP search: asked of the gateway and of the group, answered by the gateway alone."""

    class Wire:
        def __init__(self, answers):
            self.answers, self.sent, self.opts = list(answers), [], []

        def __call__(self, *a):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        bind = settimeout = lambda self, *a: None

        def setsockopt(self, *a):
            self.opts.append(a)

        def sendto(self, data, to):
            self.sent.append((to, data))

        def recvfrom(self, n):
            if not self.answers:
                raise socket.timeout()
            x = self.answers.pop(0)
            if isinstance(x, Exception):
                raise x
            return x

    @staticmethod
    def says(at):
        return ("HTTP/1.1 200 OK\r\nLOCATION: %s\r\n\r\n" % at).encode()

    def find(self, *answers):
        w = self.Wire(answers)
        with mock.patch.object(sl.socket, "socket", w):
            return sl.igd_find("192.168.1.1", "192.168.1.20"), w

    def test_who_is_asked_and_whose_answer_counts(self):
        good = "http://192.168.1.1:5000/root.xml"
        got, w = self.find((self.says(good), ("192.168.1.1", 40321)))    # from any port of the gateway's
        self.assertEqual(got, [(5000, "/root.xml")])
        self.assertEqual({to for to, _ in w.sent}, {("192.168.1.1", sl.DIRECT_PORTS["ssdp"]),
                                                    ("239.255.255.250", sl.DIRECT_PORTS["ssdp"])})
        for to, data in w.sent:
            self.assertIn(("HOST: %s:%d" % to).encode(), data)
        self.assertEqual(self.find((self.says(good), ("192.168.1.66", 1900)))[0], [])         # another device
        self.assertEqual(self.find((self.says("http://192.168.1.66/x"), ("192.168.1.1", 1900)))[0], [])
        got, _ = self.find(*[(self.says("http://192.168.1.66/x"), ("192.168.1.66", 1900))] * 50 + [
            OSError(10040, "too long"), (self.says(good) + b"x" * 3000, ("192.168.1.1", 1900)),
            (self.says(good), ("192.168.1.1", 1900))])
        self.assertEqual(got, [(5000, "/root.xml")])                     # found among a crowd of other devices

    def test_addresses_relative_to_the_description(self):
        def services(base, control):
            text = ("<root><device><serviceList><service><serviceType>%s</serviceType><controlURL>%s</controlURL></service>"
                    "</serviceList></device>%s</root>" % (WAN1, control, "<URLBase>%s</URLBase>" % base if base else ""))
            with mock.patch.object(sl, "igd_http", lambda *a, **k: (200, text.encode())):
                return sl.igd_services("192.168.1.1", (5000, "/desc/root.xml")).get(WAN1)
        for base, control, want in (
                (None, "/ctl", (5000, "/ctl")), (None, "ctl/IPConn", (5000, "/desc/ctl/IPConn")), (None, "../c", (5000, "/c")),
                ("http://192.168.1.1:49152/", "ctl", (49152, "/ctl")), ("http://192.168.1.1:49152", "/ctl", (49152, "/ctl")),
                ("http://192.168.1.1:49152/a/b.xml", "ctl", (49152, "/a/ctl")),
                ("http://192.168.1.66:80/", "/ctl", (5000, "/ctl")),     # a base elsewhere is ignored
                (None, "http://192.168.1.66/ctl", None), (None, "//192.168.1.66/ctl", None), (None, "", None),
                (None, "http://192.168.1.1:7/c", (7, "/c"))):
            self.assertEqual(services(base, control), want, (base, control))


class CannotSay(DirectBase):
    """A router that can't say whose a port is (review S1)."""

    class Dumb(Router):
        def soap(self, action, a):
            if action == "GetSpecificPortMappingEntry" and (self.kw.get("after") is None or self.maps):
                return self.kw["dumb"], None
            return super().soap(action, a)

    def dumb(self, **kw):
        r = self.Dumb(("igd",), **kw)
        self.addCleanup(r.close)
        self.patch("DIRECT_PORTS", r.ports)
        return r

    def test_nothing_is_added_and_nobodys_rule_is_replaced(self):
        for code in (401, 501, 606, 402, 713):
            r = self.dumb(dumb=code)
            for _ in range(3):
                self.assertFalse(sl.direct_open(dict(NET), 47824, 40123))
            self.assertEqual(r.maps, {}, code)
            self.assertNotIn("AddPortMapping", r.asked)
            mine = {"port": 8000, "client": "127.0.0.1", "name": "my game", "seconds": 0}
            r.maps[47823] = dict(mine)
            self.assertFalse(sl.direct_open(dict(NET), 47823, 47823, fixed=True))
            self.assertEqual(r.maps, {47823: mine})

    def test_one_that_stops_saying_after_the_add_gets_it_taken_back(self):
        for lease in (None, 0):
            r = self.dumb(dumb=501, after=True, **({} if lease is None else {"lease": lease}))
            self.assertFalse(sl.direct_open(dict(NET), 47824, 40123))
            self.assertIn("AddPortMapping", r.asked)
            self.assertEqual(r.maps, {})


class Page(DirectBase):
    """The switch on this computer's own page: one Yes, then the QR code."""

    def setUp(self):
        super().setUp()
        self.dash = sl.DashPhone(None)
        self.dash.web.start()
        self.webs.append(self.dash.web)
        self.addCleanup(self.dash.host.stop)
        self.dport = free_port()
        s = sl.dashboard_server(sl.config_path(), self.dport, TOKEN, {"on": False}, phone=self.dash, sessions=sl.DashSessions())
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        os.environ["STUDIO_LOCK_FAKE_PHONE_ADDRS"] = "192.168.1.20"      # no Tailscale
        self.box(say=True)

    def box(self, **kw):
        self.asked = Box(**kw)
        self.patch("ask_on_screen", lambda *a, **k: self.asked(*a, **k))

    def call(self, route, body=None, session=None, token=TOKEN):
        c = http.client.HTTPConnection("127.0.0.1", self.dport, timeout=60)
        h = {"x-studio-token": token, "origin": "http://127.0.0.1:%d" % self.dport}
        h.update({"x-studio-session": session} if session else {})
        c.request("POST" if body is not None else "GET", route, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        got = r.status, json.loads(r.read() or b"{}")
        c.close()
        return got

    def flip(self):
        return self.call("/api/act", {"do": "outside_on", "words": "red fox"}, self.call("/api/session")[1]["session"])

    def test_one_yes_then_the_code_with_the_public_address(self):
        r = self.router("pcp")
        code, got = self.flip()
        self.assertEqual(code, 200, got)
        self.assertEqual(len(self.asked.asked), 1)
        text = self.asked.asked[0][0]
        self.assertIn('"red fox"', text)
        self.assertIn(sl.OUTSIDE_SAYS, text)                             # the same one sentence as on the page
        self.assertEqual(sl.phone_web_view()["direct"]["says"], sl.OUTSIDE_SAYS)
        ext = next(iter(r.maps))
        self.assertTrue(got["link"].startswith("http://%s:%d/#p=" % (PUBLIC, ext)), got["link"])
        self.assertNotIn("Tailscale", got["step"])
        self.assertTrue(self.until(lambda: self.dash.web.listening == ["0.0.0.0", "::"] or
                                   self.dash.web.listening == ["0.0.0.0"], 5))
        self.assertEqual(self.call("/api/phone")[1]["web"]["direct"]["word"], "On")
        code, got = self.call("/api/phone/web", {"words": "red fox"}, self.call("/api/session")[1]["session"])
        self.assertEqual(code, 200)                                      # the same button as always, the same kind of code
        self.assertIn(PUBLIC, got["link"])
        self.assertIn("a direct internet connection", self.asked.asked[1][0])
        self.assertEqual(self.call("/api/phone/outside/off", {})[0], 200)   # off: no box, no granted page
        self.assertEqual(len(self.asked.asked), 2)
        self.assertTrue(self.until(lambda: not self.dash.web.listening and not r.maps, 10))

    def test_a_no_or_no_screen_or_the_pages_key_alone_leaves_it_off(self):
        r = self.router("pcp")
        self.box(say=False)
        self.assertEqual(self.flip()[1]["error"], "no")
        os.remove(sl.path(sl.ScreenAsk.COOL))
        with mock.patch.object(sl, "ask_on_screen", lambda *a, **k: None):
            code, got = self.flip()
        self.assertEqual((code, got["error"], got.get("how")), (403, "no_screen", None))   # and no command to run
        for body in ({"do": "outside_on"}, {"do": "outside_on", "words": "red"}, {"do": "outside_on", "words": "red fox",
                                                                                "address": "x"}):
            self.assertEqual(self.call("/api/act", body)[0], 400, body)
        for route, body in (("/api/person", {"do": "phone", "op": "outside"}), ("/api/phone/outside/on", {}),
                            ("/api/person", {"do": "setting", "name": "outside", "value": "on"})):
            self.assertIn(self.call(route, body)[0], (400, 403, 404), route)
        self.assertEqual(self.call("/api/act", {"do": "outside_on", "words": "red fox"}, token="x")[0], 403)
        self.assertFalse(sl.phone_outside())
        self.assertEqual(r.asked, [])

    def test_a_page_that_may_make_changes_is_still_asked(self):
        """Its own Yes, never another grant's."""
        self.router("pcp")
        mine = self.call("/api/session")[1]["session"]
        self.assertEqual(self.call("/api/reorder/ask", {"words": "red fox"}, mine)[0], 200)
        self.box(say=False)
        self.assertEqual(self.call("/api/act", {"do": "outside_on", "words": "red fox"}, mine)[1]["error"], "no")
        self.assertEqual(len(self.asked.asked), 1)
        self.assertFalse(sl.phone_outside())

    def test_not_while_the_glass_is_broken(self):
        sl.write_json(sl.person_path("lockdown.json"), {"since": "2026-12-21T00:00:00", "by": "the person"})
        self.assertEqual(self.flip()[1]["error"], "lockdown")
        self.assertEqual(self.asked.asked, [])

    def test_no_way_in_shows_no_code_and_one_plain_line(self):
        self.router(address="100.70.0.1")
        self.patch("DIRECT_WAIT", 20.0)
        code, got = self.flip()
        self.assertEqual((code, got["error"], got["text"]), (409, "no_way", sl.OUTSIDE_NONE))
        self.assertNotIn("qr", got)
        self.assertIsNone(sl.load_phones()["data"]["web_pairing"])       # no code stays open for nothing
        got = self.call("/api/phone")[1]["web"]["direct"]
        self.assertEqual((got["word"], got["line"]), ("Not connected", sl.OUTSIDE_NONE))
        self.assertEqual(self.dash.web.listening, [])

    def test_no_field_to_fill_in_anywhere(self):
        page = sl.DASHBOARD_HTML
        box = page[page.index('id="out-box"'):page.index('id="web-qr-box"')]
        self.assertNotIn("<input", box)
        self.assertIn('aria-labelledby="out-l out-w out-d"', box)        # a screen reader reads the advice with the switch
        self.assertIn('x.id !== "out" &&', page)                         # its tip opens above, never over the advice
        self.assertNotIn("isn't encrypted", page)                        # the sentence comes from one place
        self.assertEqual(sl.OUTSIDE_LABEL, "Connect directly over the internet (owner's switch)")


class Strangers(DirectBase):
    """What someone on the internet gets from the browser's listener without a paired phone's key: nothing."""

    def setUp(self):
        super().setUp()
        os.environ["STUDIO_LOCK_FAKE_PHONE_ADDRS"] = "127.0.0.1,192.168.1.20"
        self.on()
        self.wp = sl.phone_web_open_pairing()
        now = time.time()
        d = {"web": {"state": "ready", "time": now, "route": {"addr": PUBLIC, "port": 40123, "until": now + 600}}}
        sl.write_json(sl.person_path(sl.DIRECT_FILE), {"data": d, "sig": sl._direct_sig(sl.person_key(), d)})
        self.host_ = "%s:40123" % PUBLIC
        self.srv = self.serve(outside=True)
        self.srv.asks = sl.Strangers((1000.0, 1000), (1000.0, 1000))     # (this computer asks far more than a stranger may)

    def serve(self, **kw):
        s = sl.dashboard_server(sl.config_path(), self.web_port, "", {"on": False}, remote=dict({"addr": "0.0.0.0"}, **kw),
                                _loopback_for_tests=True)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return s

    def ask(self, method="GET", route="/", body=None, host=None, raw=False, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.web_port, timeout=10)
        h = {"Host": host or self.host_}
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        if body is not None:
            h.setdefault("origin", "http://" + self.host_)
        c.request(method, route, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data.decode("utf-8", "replace"), "\n".join("%s: %s" % x for x in r.getheaders())

    def pair(self, **kw):
        code, got, _ = self.ask("POST", "/api/web/pair", {"code": self.wp["code"], "name": "Pixel"}, **kw)
        self.assertEqual(code, 200, got)
        return json.loads(got)

    def test_nothing_says_what_this_is_before_the_key(self):
        tell = re.compile(r"studio|lock|b7|python|basehttp|%s" % re.escape(sl.__version__), re.I)
        tries = [self.ask(), self.ask(route="/index.html"), self.ask(route="/api/status"), self.ask(route="/api/history"),
                 self.ask(route="/api/export"), self.ask(route="/metrics"), self.ask(route="/nothing"), self.ask(host="x"),
                 self.ask(authorization="Bearer x"), self.ask(route="/api/web/me", x_studio_device="0" * 32 + "." + "A" * 43),
                 self.ask("POST", "/api/web/pair", {"code": "0" * 16 + "." + "A" * 43}),
                 self.ask("POST", "/api/web/pair", {"code": 7, "x": 1}), self.ask("POST", "/api/mode", {"mode": "paused"}),
                 self.ask("POST", "/api/act", {}), self.ask("PUT", "/", {}), self.ask("HEAD"), self.ask("OPTIONS"),
                 self.ask("POST", "/api/web/pair", {"code": "x"}, origin="http://evil.example"),
                 self.ask(route="/" + "a" * 70000), self.ask("BAD")]
        for i, (code, body, headers) in enumerate(tries):
            self.assertNotRegex(body.replace("camera", ""), tell, i)
            self.assertNotRegex(headers, tell, i)
        self.assertEqual([(i, x[0]) for i, x in enumerate(tries[2:], 2) if x[0] not in (403, 404, 400, 414, 501)], [])
        s = socket.create_connection(("127.0.0.1", self.web_port), timeout=10)   # not HTTP at all
        s.sendall(b"\x16\x03\x01 hello\r\n\r\n")
        self.assertNotRegex(s.recv(4096).decode("latin-1"), tell)
        s.close()

    def test_the_code_then_the_key_then_the_page(self):
        got = self.pair()
        self.assertEqual(got["keep"], "studio-lock-device")
        key = got["key"]
        code, page, _ = self.ask(authorization="Bearer " + key)
        self.assertEqual(code, 200)
        self.assertIn("const REMOTE = true", page)
        self.assertNotIn(key, page)
        self.assertEqual(self.ask(route="/api/status", x_studio_device=key)[0], 200)
        code, again, _ = self.ask("POST", "/api/web/pair", {"code": self.wp["code"]})
        self.assertEqual((code, json.loads(again)["error"]), (409, "code_used"))   # once only
        self.assertEqual(self.ask("POST", "/api/mode", {"mode": "normal", "undo": "x"}, x_studio_device=key)[0], 403)
        sl.phone_web_forget(got["device"]["id"])
        self.assertEqual(self.ask(authorization="Bearer " + key)[0], 403)          # removed: at once

    def test_only_the_exact_address_is_answered(self):
        for host in ("evil.example", PUBLIC, PUBLIC + ":80", "localhost:%d" % self.web_port, "9.9.9.90:40123",
                     self.host_ + ".evil.example", "[%s]:40123" % PUBLIC, ""):
            self.assertEqual(self.ask(host=host or " ")[0], 403, host)
        self.assertEqual(self.ask(host="192.168.1.20:%d" % self.web_port)[0], 200)   # at home, by its own address
        code = {"code": self.wp["code"], "name": "x"}
        for origin in ("http://evil.example", "https://" + self.host_, "null", ""):
            self.assertEqual(self.ask("POST", "/api/web/pair", code, origin=origin)[0], 403, origin)

    def test_a_program_on_this_computer_is_no_phone(self):
        self.assertFalse(sl.phone_outside_peer_ok("192.168.1.20"))
        for ip in ("127.0.0.1", "::1", "0.0.0.0", "224.0.0.1", "x"):
            self.assertFalse(sl.phone_outside_peer_ok(ip), ip)
        for ip in ("8.8.8.8", "192.168.1.77", "2606:4700::5"):
            self.assertTrue(sl.phone_outside_peer_ok(ip), ip)

    def test_wrong_codes_write_nothing_and_never_use_up_the_real_phones_tries(self):
        with mock.patch.object(sl, "change_phones", side_effect=AssertionError("a stranger made it write")):
            for i in range(sl.PHONE_WEB_PAIRS_PER_MINUTE + 15):
                code, got, _ = self.ask("POST", "/api/web/pair", {"code": "%016x.%s" % (i, "A" * 43)})
                self.assertEqual((code, json.loads(got)["error"]), (403, "no"))
        self.pair()

    def test_slow_strangers_never_keep_a_phone_out(self):
        self.patch("DASH_REMOTE_SECONDS", 1.5)
        self.patch("DASH_REMOTE_STRANGERS", 24)
        n = [0]

        def many(ip):                                    # every connection from another internet address
            n[0] += 1
            return [("2606:%x::/64" % n[0], 1)]
        p = mock.patch.object(sl.Strangers, "blocks", staticmethod(many))
        p.start()
        self.addCleanup(p.stop)
        held = []
        for _ in range(3 * sl.DASH_REMOTE_STRANGERS):
            s = socket.create_connection(("127.0.0.1", self.web_port), timeout=10)
            s.sendall(b"GET / HTTP/1.1\r\nHost: ")
            held.append(s)
        self.assertTrue(self.until(lambda: n[0] >= len(held), 10))
        self.assertLessEqual(len(self.srv.open_), sl.DASH_REMOTE_STRANGERS)
        key = self.pair()["key"]                         # the person's phone gets through all the same
        self.assertEqual(self.ask(route="/api/status", x_studio_device=key)[0], 200)
        end = time.monotonic() + 8
        while self.srv.open_ and time.monotonic() < end:
            for s in held:                               # a byte now and then doesn't keep a connection
                try:
                    s.sendall(b"x")
                except OSError:
                    pass
            time.sleep(0.2)
        self.assertEqual(self.srv.open_, {})
        for s in held:
            s.close()

    def test_one_address_gets_a_few_and_keys_have_their_own_room(self):
        held = [socket.create_connection(("127.0.0.1", self.web_port), timeout=10) for _ in range(
            sl.DASH_REMOTE_PER_ADDRESS + 5)]
        self.assertTrue(self.until(lambda: len(self.srv.open_) == sl.DASH_REMOTE_PER_ADDRESS, 5))
        with self.srv.open_lock:
            for c in self.srv.open_.values():
                c["key"] = True
        more = [socket.create_connection(("127.0.0.1", self.web_port), timeout=10) for _ in range(
            sl.DASH_REMOTE_PER_ADDRESS + 5)]
        self.assertTrue(self.until(lambda: len(self.srv.open_) == 2 * sl.DASH_REMOTE_PER_ADDRESS, 5))
        self.assertEqual(sum(1 for c in self.srv.open_.values() if c["key"]), sl.DASH_REMOTE_PER_ADDRESS)
        for s in held + more:
            s.close()

    def test_from_outside_a_guessed_home_address_is_answered_like_any_wrong_one(self):
        self.patch("phone_peer_ok", lambda ip, nets: False)              # 127.0.0.1 stands for an internet address
        time.sleep(1.1)
        right, wrong = ("192.168.1.20:%d" % self.web_port), ("192.168.1.21:%d" % self.web_port)
        self.assertEqual(self.ask(host=right), self.ask(host=wrong))
        self.assertEqual(self.ask(host=right)[0], 403)
        self.assertEqual(self.ask()[0], 200)                             # the public address still is

    def test_one_address_and_its_block_ask_only_so_much_and_a_known_one_keeps_its_share(self):
        S, now = sl.Strangers, [100.0]
        self.patch("time", mock.Mock(monotonic=lambda: now[0], time=time.time))
        a = S((2.0, 10), (100.0, 1000))
        self.assertEqual(sum(a.ok("8.8.8.8") for _ in range(50)), 10)
        self.assertEqual(sum(a.ok("8.8.8.%d" % i) for i in range(9, 250)), 30)   # one owner's /24: four addresses' share
        self.assertTrue(a.ok("8.8.9.1"))
        a = S((2.0, 10), (100.0, 1000))
        self.assertEqual(sum(a.ok("2606:4700:1:%x::1" % i) for i in range(500)), 40)    # one home's /48
        self.assertEqual(sum(a.ok("2606:4700:2:1::%x" % i) for i in range(500)), 10)    # one /64
        now[0] += 5
        self.assertEqual(sum(a.ok("2606:4700:2:1::%x" % i) for i in range(500)), 10)
        b = S((2.0, 10), (1.0, 20))
        S.showed_key("9.9.9.1")
        self.assertEqual(sum(b.ok("7.%d.1.1" % i) for i in range(250)), 20)             # all strangers together
        self.assertEqual(sum(b.ok("9.9.9.1") for _ in range(60)), 60)                   # the paired phone's own share

    def test_a_phone_on_a_direct_connection_gets_no_folders_and_starts_no_disk_look(self):
        got = self.pair()
        key = got["key"]
        self.assertEqual(sl.load_phones()["data"]["browsers"][0]["direct"], sl.outside_id())
        home = "/home/some person/work/shop"
        with mock.patch.object(sl, "disk_items", side_effect=AssertionError("a stranger's copy of the key started a scan")), \
                mock.patch.object(sl, "leaks", lambda *a: [{"pid": 7, "what": "node %s/a.js" % home, "memory_gb": 1}]):
            code, body, _ = self.ask(route="/api/cleanup?disk=1", x_studio_device=key)
        self.assertEqual(code, 200)
        self.assertNotIn("some person", body)
        self.assertIsNone(json.loads(body)["disk"])
        sl.log_event("busy", owner="a@shop", job="build", why="C:\\Users\\some person\\x is busy")
        for route in sl.DASH_REMOTE_GET:
            code, body, _ = self.ask(route=route, x_studio_device=key, **({"authorization": "Bearer " + key} if route in (
                "/", "/index.html") else {}))
            self.assertEqual(code, 200, route)
            self.assertNotIn("some person", body, route)
        self.assertIn("#disk-card{display:none}", self.ask(authorization="Bearer " + key)[1])
        for text, want in (("run /home/a b/c.py", "run (a folder)"), ("D:\\x\\y", "(a folder)"), ("and/or", "and/or"),
                           ("https://x.example/a/b", "https://x.example/a/b"), ("~/x", "(a folder)")):
            self.assertEqual(sl.FOLDER_IN_TEXT.sub("(a folder)", text), want)

    def test_a_folder_is_taken_out_however_it_is_written(self):
        for text in (r"cl -IC:\Users\jane\inc x.c", "gcc -I/home/jane/include a.c", "tar -C/home/jane/app", "-L/home/jane/lib",
                     "docker run -v data:/home/jane/x img", "PYTHONPATH=src:/home/jane/lib pytest", "--out=/home/jane/x",
                     r"C:\Users\Doe, Jane\proj", r"C:\Users\O'Jane\proj", "C:/Users/jane (work)/proj", r"C:\Users\Doe, Jane",
                     "/Users/Mary O'Jane", "/Users/Mary Jane Doe", r'"C:\Users\Mary Jane\my app\x.py" --fast', "file:///home/jane/x",
                     "file:///C:/Users/jane/x", "C:/Users/jane/x", r"\\server\jane\x", r"\\?\C:\Users\jane\x", "//nas/jane/share",
                     "~jane/app", "~/jane/app", r"%USERPROFILE%\jane", "$HOME/jane/x", r"..\jane\app", "a/../../jane/x",
                     r"C:Users\jane", "C:\\\\Users\\\\jane\\\\app", "[/home/jane/x]", "claude@/home/jane/app", "a,/home/jane/x",
                     "open?path=%2Fhome%2Fjane", "C%3A%5CUsers%5Cjane%5Cx", "git clone ssh://nas/clients/jane", "smb://nas/jane/x",
                     "/janesfolder", "cd /janesfolder", "GET /home/jane/x"):
            got = sl.no_folders(text, (None, None))
            self.assertNotRegex(got.lower(), "jane|doe", text)
            self.assertIn("(a folder)", got)
        self.assertEqual(sl.no_folders("cd /home/jane/app && make", (None, None)), "cd (a folder) && make")
        for text in ("and/or 3/4", "build 12/22/2026", "https://example.com/a/b", "./gradlew test", "src/home/index.ts",
                     "@types/node", "ratio 3:4 at 10:30", "~3/4 done", "TCP/IP", "http://localhost:3000/a/b", "owner/repo#12",
                     "anthropic/claude-opus-5-6", "50%/hour", "$5/month", "1.5 GB/s", "it's done, ok; yes", r"regex \d+",
                     "GET /api/v1/users returned 500", "GET /v1/users returned 500", "POST /login failed", "calls /api/v1/users", "https%3A%2F%2Fexample.com",
                     "group%2Fproject", "100% of 3/4", "5 GB /day", "yes /or no"):
            self.assertEqual(sl.no_folders(text, (None, None)), text)
        t = time.monotonic()                                             # nothing an agent writes makes it slow
        for unit in ("/a/", "/a b", "a -I", "C:x", "\\", "$a", "~a", "//a", "..", "file:", "%2F", "%2Fa", " /abc", "ssh:/"):
            sl.no_folders(unit * 5000 + "/", (None, None))
        self.assertLess(time.monotonic() - t, 5)

    def test_folders_in_field_names_and_this_computers_user(self):
        with mock.patch.dict(os.environ, {"HOME": "/srv/people/janedoe", "USERPROFILE": "/srv/people/janedoe"}), \
                mock.patch("getpass.getuser", lambda: "jdoe"):
            who = sl._who_here()
            got = sl.no_folders({"owners": {"a@/home/x/one": {"cwd": "work"}, "a@/home/x/two": 1, "jdoe": 2},
                                 "path": "shop", "t": ["x/srv/people/janedoe/a b", "by JaneDoe, jdoe", "janedoes jdoe1"]}, who)
        self.assertEqual(got, {"owners": {"a@(a folder)": {"cwd": "(a folder)"}, "a@(a folder) 2": 1, "you": 2},
                               "path": "(a folder)", "t": ["x(a folder) b", "by you, you", "janedoes jdoe1"]})
        with mock.patch.dict(os.environ, {"HOME": "/home/dev", "USERPROFILE": "/home/dev"}), \
                mock.patch("getpass.getuser", lambda: "dev"):            # a name that is an ordinary word stays one
            self.assertEqual(sl.no_folders("npm run dev", sl._who_here()), "npm run dev")

    def test_a_user_named_like_one_of_the_programs_own_words(self):
        key = self.pair()["key"]
        sl.log_event("claimed", owner="Mode", job="Mode's build", project="Max")
        plain = {}
        for name in ("nobody-at-all", "Mode", "Max", "Normal", "Owners"):
            with mock.patch.dict(os.environ, {"HOME": "/home/" + name, "USERPROFILE": "/home/" + name}), \
                    mock.patch("getpass.getuser", lambda n=name: n):
                for route in ("/api/status", "/api/history", "/api/log", "/api/settings", "/api/insights", "/api/cleanup"):
                    code, body, _ = self.ask(route=route, x_studio_device=key)
                    self.assertEqual(code, 200, (name, route))
                    d = json.loads(body)
                    if route == "/api/status":
                        self.assertIn(d["mode"]["mode"], ("normal", "using", "paused"), name)
                    names = lambda x: {k: names(v) for k, v in x.items()} if isinstance(x, dict) else None   # noqa: E731
                    d = {k: names(v) for k, v in d.items() if k != "week" and k != "owners"}
                    self.assertEqual(d, plain.setdefault(route, d), (name, route))
        who = (None, re.compile(sl.re.escape("mode"), re.I))
        self.assertEqual(sl.no_folders({"mode": "mode", "owners": {"mode": {"mode": 1}}, "owner": "Mode"}, who),
                         {"mode": "mode", "owners": {"you": {"mode": 1}}, "owner": "you"})
        with mock.patch("getpass.getuser", lambda: "jane"):
            self.assertEqual(sl.no_folders("Jane's build by jane"), "Jane's build by you")

    def test_field_names_and_errors_on_the_wire(self):
        key = self.pair()["key"]
        folder = "/home/some person/shop"
        with mock.patch.object(sl, "week", lambda n: {"owners": {"a@" + folder: {"jobs": 1}}}):
            code, body, _ = self.ask(route="/api/history", x_studio_device=key)
        self.assertEqual((code, list(json.loads(body)["owners"])), (200, ["a@(a folder)"]))
        with mock.patch.object(sl, "snapshot", side_effect=sl.BoardError("can't read %s/board.json" % folder)):
            code, body, _ = self.ask(route="/api/status", x_studio_device=key)
        self.assertEqual((code, json.loads(body)["error"]), (503, "can't read (a folder)"))

    def test_sixty_strangers_dont_keep_out_a_phone_on_a_new_address(self):
        """What the second review measured, with a clock of its own: 60 strangers, 250 connections a second in all."""
        now = [1000.0]
        self.patch("time", mock.Mock(monotonic=lambda: now[0], time=time.time, sleep=lambda s: None))
        import random
        rnd = random.Random(1)                                           # nobody asks in step with anybody
        for limits in (sl.DASH_REMOTE_ASKS, sl.PHONE_STRANGERS):
            for many, rate in ((60, 250), (240, 1000)):
                s, ok, n, served = sl.Strangers(*limits), 0, 0, 0
                for i in range(rate * 60):
                    now[0] += rnd.random() * 2 / rate
                    got = s.ok("8.8.%d.7" % rnd.randrange(many))
                    served += bool(got and i > rate * 30)
                    if rnd.random() < (3.0 if i < rate * 15 else 1.0) / rate:   # from the start, others nobody saw yet
                        n += 1
                        ok += bool(s.ok("9.%d.1.1" % n))
                self.assertGreater(n, 60)
                self.assertGreaterEqual(ok, n * 24 / 25, (limits, many, ok, n))
                self.assertLess(served / 30.0, limits[1][0] * 1.2)       # and strangers get only so much in all

    def test_addresses_that_showed_a_key_are_kept_across_a_restart_as_hashes(self):
        S = sl.Strangers
        S.showed_key("9.9.9.1")
        p = sl.person_path(S.KNOWN_FILE)
        with open(p, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn("9.9.9.1", text)
        S.FROM = None                                                    # a new process
        self.assertTrue(S.known("9.9.9.1"))
        self.assertFalse(S.known("9.9.9.2"))
        self.assertEqual(S((0.001, 1), (0.001, 1)).turn("9.9.9.1"), 0)
        a = S((99, 99), (99, 99), (99, 99))
        self.assertEqual([a.turn("8.8.8.8") for _ in range(3) if a.ok("8.8.8.8")], [1, 2, 3])   # who came often goes first
        d = json.loads(text)
        d["known"] = {k: v - 8 * 86400 for k, v in d["known"].items()}   # a week later
        sl.write_json(p, d)
        S.FROM = None
        self.assertFalse(S.known("9.9.9.1"))
        for bad in (b"[" * 100000, b'{"known": 5}', b'{"known": {"x": "y"}}', b"\xff"):
            with open(p, "wb") as f:
                f.write(bad)
            S.FROM = None
            self.assertFalse(S.known("9.9.9.1"))

    def test_off_forgets_the_addresses_and_a_week_does_too(self):
        S = sl.Strangers
        p = sl.person_path(S.KNOWN_FILE)
        S.showed_key("9.9.9.1")
        sl.write_json(p, {"known": dict(S.kept(p), **{"a" * 32: time.time() - 8 * 86400})})
        self.access.look(self)                                           # the switch is on: only the old one goes
        self.assertEqual(list(S.kept(p)), [S.tag("9.9.9.1")])
        self.assertTrue(S.known("9.9.9.1"))
        sl.phone_outside_set(False, by="the test")
        self.assertEqual((S.kept(p), S.KNOWN), ({}, {}))
        S.KNOWN[S.tag("9.9.9.1")] = time.time()                          # what another process still remembers
        self.access.look(self)
        self.assertFalse(S.known("9.9.9.1"))

    def test_a_key_paired_over_it_ends_with_the_switch_and_tailscales_doesnt(self):
        direct = self.pair()["key"]
        wp = sl.phone_web_open_pairing()
        kept = sl.phone_web_pair(wp["code"], "Tailscale phone")[1]["key"]
        self.assertTrue(sl.phone_web_device(direct) and sl.phone_web_device(kept))
        sl.phone_outside_set(False, by="the test")
        self.assertIsNone(sl.phone_web_device(direct))
        self.assertTrue(sl.phone_web_device(kept))
        self.on()                                                        # a new turn-on doesn't bring it back
        self.assertIsNone(sl.phone_web_device(direct))
        self.assertEqual([x["name"] for x in sl.phone_web_view()["phones"]], ["Tailscale phone"])

    def test_switching_off_ends_a_live_connection_and_refuses_the_next(self):
        key = self.pair()["key"]
        s = socket.create_connection(("127.0.0.1", self.web_port), timeout=10)
        s.sendall(b"GET /")
        self.assertTrue(self.until(lambda: self.srv.open_, 5))
        sl.phone_outside_set(False, by="the test")
        try:
            self.assertEqual(self.ask(route="/api/status", x_studio_device=key)[0], 403)
        except (http.client.HTTPException, ConnectionError):
            pass                                         # or closed without a word
        s.settimeout(5)
        t = time.monotonic()
        try:
            while s.recv(4096):
                pass
        except ConnectionError:
            pass
        self.assertLess(time.monotonic() - t, 3)
        s.close()

    def test_with_the_switch_off_it_never_listens_beyond_the_private_network(self):
        sl.phone_outside_set(False, by="the test")
        for addr in ("0.0.0.0", "::", "192.168.1.20", PUBLIC):
            with self.assertRaises(ValueError):
                REAL_SERVER(None, free_port(), "", {"on": False}, remote={"addr": addr, "outside": True})
        w = sl.PhoneWeb(None, "test")
        with self.assertRaises(ValueError):
            w._open("0.0.0.0")


class LowPriority(unittest.TestCase):
    def test_it_is_true_on_every_system(self):
        got = []

        def run():
            sl.low_priority_thread()
            if sl.IS_WIN:
                import ctypes
                k = ctypes.WinDLL("kernel32")
                k.GetCurrentThread.restype = ctypes.c_void_p
                got.append(k.GetThreadPriority(ctypes.c_void_p(k.GetCurrentThread())))
            elif sys.platform == "darwin":
                import ctypes
                got.append(ctypes.CDLL(None).qos_class_self())
            else:
                got.append(os.getpriority(os.PRIO_PROCESS, threading.get_native_id()))
        t = threading.Thread(target=run)
        t.start()
        t.join(10)
        self.assertTrue(got)
        if sl.IS_WIN:
            self.assertEqual(got, [-2])
        elif sys.platform == "darwin":
            self.assertEqual(got, [0x11])
        else:
            self.assertGreaterEqual(got[0], 10)


class PrivateOnly(DirectBase):
    def test_the_service_answers_a_phone_with_the_status_too(self):
        """The background service opens the phone page without naming a config file; every status request then failed."""
        os.environ["STUDIO_LOCK_FAKE_PHONE_ADDRS"] = "192.168.1.20,100.101.102.103,fd7a:115c:a1e0::5"
        key = sl.phone_web_pair(sl.phone_web_open_pairing()["code"], "Pixel")[1]["key"]
        s = sl.dashboard_server(None, self.web_port, "", {"on": False}, remote={"addr": "100.101.102.103"},
                                _loopback_for_tests=True)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        c = http.client.HTTPConnection("127.0.0.1", self.web_port, timeout=20)
        c.request("GET", "/api/status", None, {"Host": "100.101.102.103:%d" % self.web_port, "x-studio-device": key})
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertIn("dashboard", json.loads(r.read()))
        c.close()

    def test_without_the_switch_every_answer_is_what_it_was(self):
        """The private network's page, byte for byte: its headers, its errors, the page itself."""
        os.environ["STUDIO_LOCK_FAKE_PHONE_ADDRS"] = "192.168.1.20,100.101.102.103,fd7a:115c:a1e0::5"
        s = sl.dashboard_server(sl.config_path(), self.web_port, "", {"on": False}, remote={"addr": "100.101.102.103"},
                                _loopback_for_tests=True)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

        def ask(method, route):
            c = http.client.HTTPConnection("127.0.0.1", self.web_port, timeout=10)
            c.request(method, route, None, {"Host": "100.101.102.103:%d" % self.web_port})
            r = c.getresponse()
            return r.status, r.read(), r.getheader("server")
        code, body, server = ask("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"const REMOTE = true", body)
        self.assertTrue(server.startswith("BaseHTTP"))
        self.assertEqual(ask("GET", "/api/status")[:2], (403, b'{"error":"not_paired"}'))
        code, body, _ = ask("PUT", "/")
        self.assertEqual(code, 501)
        self.assertIn(b"Unsupported method", body)
        self.assertEqual(s.open_, {})
        self.assertFalse(sl.phone_web_peer_ok("8.8.8.8"))


@NEEDS_PSK
class Link(DirectBase):
    """Phone link with the switch: strangers' addresses are let as far as the encrypted handshake, and no further."""

    def from_outside(self):
        self.patch("phone_peer_ok", lambda ip, nets: False)              # 127.0.0.1 stands for an internet address
        self.patch("phone_outside_peer_ok", lambda ip: True)

    def test_an_outside_phone_connects_only_with_the_switch_and_is_dropped_when_it_goes_off(self):
        h, ident, key = self.paired()
        self.from_outside()
        self.assertTrue(self.refused(self.port, ident, key))
        self.on()
        self.assertTrue(self.until(lambda: h.outside, 5))
        c = Conn(self.port, ident, key)
        self.assertTrue(c.ask("ping")["ok"])
        self.assertTrue(self.refused(self.port, "slp1:d:" + "0" * 32, key))       # a key is still needed
        sl.phone_outside_set(False, by="the test")
        t = time.monotonic()
        self.assertTrue(self.until(lambda: not any(x["est"] for x in list(h.conns.values())), 5))
        self.assertLess(time.monotonic() - t, 3)
        c.close()
        self.assertTrue(self.refused(self.port, ident, key))

    def test_a_flood_from_one_address_never_uses_up_what_others_may_ask(self):
        h, ident, key = self.paired()
        self.from_outside()
        self.on()
        self.assertTrue(self.until(lambda: h.outside, 5))
        h.strangers = sl.Strangers((0.001, 5), (0.001, 10))
        sl.Strangers.KNOWN.clear()
        for _ in range(40):                                              # one address, far over its own share
            self.assertIn(h.strangers.ok("8.8.8.8"), (True, False))
        self.assertGreaterEqual(h.strangers.used["all"][0], 5)           # what all share was charged only for that share
        c = Conn(self.port, ident, key)                                  # another address
        self.assertTrue(c.ask("ping")["ok"])
        c.close()
        while h.strangers.ok("9.%d.1.1" % len(h.strangers.used)):        # and now a flood from very many networks
            pass
        self.assertEqual(self.refused(self.port, "slp1:d:" + "0" * 32, key), True)
        c = Conn(self.port, ident, key)                                  # an address that showed a key keeps its own share
        self.assertTrue(c.ask("ping")["ok"])
        c.close()

    def test_who_makes_room_an_address_that_keeps_coming_before_a_new_one(self):
        h, ident, key = self.paired()
        self.from_outside()
        self.on()
        self.assertTrue(self.until(lambda: h.outside, 5))
        fakes = [socket.socket() for _ in range(sl.PHONE_MAX_HALF_OPEN)]
        with h.lock:
            for i, x in enumerate(fakes):                                # the oldest one is a new phone's
                h.conns[x] = {"ip": "8.8.%d.8" % i, "t": time.time() - 2 + i / 100.0, "est": False, "dev": None,
                              "revoke": None, "ctl": None, "tried": False, "known": False, "out": True, "turn": 1 if i == 0 else 9}
        c = Conn(self.port, ident, key)
        self.assertIn(fakes[0], h.conns)
        self.assertNotIn(fakes[1], h.conns)
        self.assertTrue(c.ask("ping")["ok"])
        c.close()
        with h.lock:
            for x in fakes:
                h.conns.pop(x, None)
                x.close()

    def test_a_banned_address_costs_nobody_anything(self):
        h, ident, key = self.paired()
        self.from_outside()
        self.on()
        self.assertTrue(self.until(lambda: h.outside, 5))
        h.banned["127.0.0.1"] = time.time() + 60
        with mock.patch.object(h.strangers, "ok", side_effect=AssertionError("charged for a banned address")):
            self.assertTrue(self.refused(self.port, ident, key))
        self.assertEqual(h.logged, set())

    def test_the_code_carries_the_public_address_after_the_home_ones(self):
        r = self.router("pcp")
        self.on()
        pa, h = self.on_and_listening()
        self.assertEqual(sl.direct_wait("link", 15), (PUBLIC, self.port))
        self.assertEqual([v["port"] for v in r.maps.values()], [self.port])
        view = sl.phone_pairing_view(sl.load_config(sl.config_path()), pa)
        self.assertEqual(view["hosts"], ["192.168.1.20", "100.101.102.103", "fd7a:115c:a1e0::5", PUBLIC][:2] +
                         ["fd7a:115c:a1e0::5", PUBLIC])
        self.assertIn("&h=192.168.1.20,", view["uri"])

    def test_the_search_answer_stays_on_private_networks(self):
        h, ident, key = self.paired()
        self.on()
        self.assertTrue(self.until(lambda: h.outside, 5))
        us = mock.Mock()
        us.recvfrom.return_value = (b"SLD1" + b"\0" * 48, ("8.8.8.8", 5000))
        with mock.patch.object(sl, "phone_discovery_key", side_effect=AssertionError("looked at a stranger's probe")):
            h.probe(us)
        us.sendto.assert_not_called()


if __name__ == "__main__":
    unittest.main()
