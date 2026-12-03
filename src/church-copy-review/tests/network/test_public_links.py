"""Public link/QR behavior. All external DNS and sockets are simulated."""
import socket
import time
import unittest
from unittest.mock import MagicMock, patch

from copyreview import checks, public_links as p

PUBLIC = "8.8.8.8"


def answer(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 443))


def deadline():
    return time.monotonic() + 2


def segment(text, page=1):
    return {"id": f"p{page}", "text": text, "page": page}


class LinkPolicy(unittest.TestCase):
    def test_publication_urls_preserve_semantics(self):
        d = p.target("https://PUBLIC.Example.:443/MixedCase/A%2FB#page")
        self.assertEqual((d.hostname, d.path_query, d.url), (
            "public.example", "/MixedCase/A%2FB", "https://public.example/MixedCase/A%2FB"))
        self.assertEqual(p.target("https://bücher.example/").hostname, "xn--bcher-kva.example")

    def test_nonweb_private_and_nonstandard_targets_never_resolve(self):
        with patch.object(p, "_addresses") as lookup:
            for url in ("file:///document", "https://localhost/", "https://service.local/",
                        "https://public.example:8443/", "https://user:password@public.example/",
                        "https://[::1]/url", "http://127.0.0.1/", "https://10.0.0.1/"):
                with self.subTest(url=url):
                    self.assertEqual(p.probe(url, deadline())["status"], "blocked")
            lookup.assert_not_called()

    def test_sensitive_queries_and_paths_never_transmitted(self):
        with patch.object(p, "_addresses") as lookup:
            for url in ("https://public.example/event?key=value", "https://public.example/account/reset",
                        "https://public.example/action/unsubscribe", "https://public.example/%76erify/start",
                        "https://public.example/r/Ab123456789012345678901234"):
                with self.subTest(url=url):
                    self.assertEqual(p.probe(url, deadline())["status"], "blocked")
            lookup.assert_not_called()
        self.assertEqual(p.target("https://www.youtube.com/watch?v=00000000000").path_query,
                         "/watch?v=00000000000")

    def test_query_in_redirect_does_not_generate_second_request(self):
        with patch.object(p, "_addresses", return_value=()) as lookup, \
                patch.object(p, "_head", return_value=(302, "/details?key=value")) as head:
            self.assertEqual(p.probe("https://public.example/start", deadline()),
                             {"status": "blocked", "reason": "query_requires_manual_review"})
            lookup.assert_called_once()
            head.assert_called_once()

    def test_all_dns_results_must_be_public(self):
        with patch.object(socket, "getaddrinfo", return_value=[answer(PUBLIC), answer("10.0.0.2")]) as resolver,                 patch.object(p, "_head") as head:
            result = p.probe("https://public.example/publishing", deadline())
            self.assertEqual(result, {"status": "blocked", "reason": "address_not_public"})
            self.assertEqual(resolver.call_args.args[0], "public.example.")
            head.assert_not_called()

    def test_redirect_checks_each_target_and_stops_before_new_connection(self):
        with patch.object(socket, "getaddrinfo", side_effect=[[answer(PUBLIC)], [answer("10.0.0.2")]]) as resolver,                 patch.object(p, "_head", return_value=(302, "https://not-public.example/")) as head:
            self.assertEqual(p.probe("https://public.example/", deadline())["status"], "blocked")
            self.assertEqual(resolver.call_count, 2)
            head.assert_called_once()

    def test_public_redirects_retain_success_and_final_url(self):
        with patch.object(p, "_addresses", return_value=((socket.AF_INET, (PUBLIC, 443)),)),                 patch.object(p, "_head", side_effect=[(302, "/Final/A"), (204, None)]):
            self.assertEqual(p.probe("https://public.example/short", deadline()), {
                "status": "reachable", "http_status": 204, "final_url": "https://public.example/Final/A"})

    def test_timeout_and_head_not_allowed_are_not_broken(self):
        with patch.object(p, "_addresses", return_value=()), patch.object(p, "_head", return_value=(405, None)) as head:
            self.assertEqual(p.probe("https://public.example/", deadline())["status"], "inconclusive")
            head.assert_called_once()  # no GET fallback
            self.assertEqual(p.probe("https://public.example/", time.monotonic() - 1)["reason"], "deadline")

    def test_head_uses_numeric_peer_and_tls_hostname_no_lookup(self):
        raw, tls = MagicMock(), MagicMock()
        raw.getpeername.return_value = (PUBLIC, 443)
        tls.recv.return_value = b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\n"
        with patch.object(socket, "socket", return_value=raw), patch.object(socket, "getaddrinfo") as lookup,                 patch.object(p.ssl, "create_default_context") as tls_ctx:
            tls_ctx.return_value.wrap_socket.return_value = tls
            d = p.target("https://public.example/Exact/Case")
            self.assertEqual(p._head(d, ((socket.AF_INET, (PUBLIC, 443)),), deadline()), (200, None))
            raw.connect.assert_called_once_with((PUBLIC, 443))
            tls_ctx.return_value.wrap_socket.assert_called_once_with(raw, server_hostname="public.example")
            lookup.assert_not_called()
            self.assertEqual(tls.sendall.call_args.args[0],
                             b"HEAD /Exact/Case HTTP/1.1\r\nHost: public.example\r\n"
                             b"User-Agent: Church-Copy-Review/1\r\nConnection: close\r\n\r\n")

    def test_unexpected_peer_never_receives_http(self):
        conn = MagicMock()
        conn.getpeername.return_value = ("10.0.0.2", 80)
        with patch.object(socket, "socket", return_value=conn):
            with self.assertRaises(p.PolicyBlocked):
                p._head(p.target("http://public.example"), ((socket.AF_INET, (PUBLIC, 80)),), deadline())
        conn.sendall.assert_not_called()
        conn.close.assert_called_once()

    def test_header_cap_and_redirect_loop(self):
        conn = MagicMock()
        conn.recv.return_value = b"x" * 2048
        with self.assertRaises(ValueError):
            p._read_status(conn, deadline())
        with patch.object(p, "_addresses", return_value=()),                 patch.object(p, "_head", return_value=(302, "/same")) as head:
            self.assertEqual(p.probe("https://public.example/same", deadline())["reason"], "redirect_loop")
            head.assert_called_once()


class EngineWiring(unittest.TestCase):
    def test_printed_and_qr_share_request_and_emit_broken_findings(self):
        url = "https://public.example/Exact/Key"
        d = {"segments": [segment(f"Open {url}.")], "qr_codes": [{"text": url, "page": 1}]}
        with patch.object(p, "probe", return_value={"status": "broken", "http_status": 404}) as probe:
            out, findings = checks.verify_publication_links(d)
        probe.assert_called_once()
        self.assertEqual(probe.call_args.args[0], url)
        self.assertEqual(out["status"], "checked")
        self.assertEqual([f["rule_id"] for f in findings], ["LNK-2", "QR-1"])

    def test_qr_compares_verified_final_destinations_only(self):
        shown = "https://public.example/UPPER"
        qr = "https://public.example/lower"
        d = {"segments": [segment(shown)], "qr_codes": [{"text": qr, "page": 1}]}
        with patch.object(p, "probe", side_effect=lambda url, _: {"status": "reachable", "final_url": url}):
            self.assertEqual([f["rule_id"] for f in checks.verify_publication_links(d)[1]], ["QR-2"])
        with patch.object(p, "probe", side_effect=lambda url, _: {"status": "reachable", "final_url": shown}):
            self.assertEqual(checks.verify_publication_links(d)[1], [])
        with patch.object(p, "probe", return_value={"status": "inconclusive"}):
            self.assertEqual(checks.verify_publication_links(d)[1], [])

    def test_target_limit_reports_unchecked_links_not_success(self):
        links = [{"url": f"https://public.example/{i}", "page": 1} for i in range(26)]
        with patch.object(p, "probe", return_value={"status": "reachable"}) as probe:
            out, _ = checks.verify_publication_links({"segments": [], "links": links})
        self.assertEqual(probe.call_count, 20)
        self.assertEqual(out["status"], "manual_review_required")
        self.assertEqual(sum(x["status"] == "not_checked" for x in out["links"]), 6)

    def test_invalid_or_overlength_targets_reported_without_network(self):
        with patch.object(p, "probe") as probe:
            out, _ = checks.verify_publication_links({
                "segments": [],
                "links": [{"url": "https://public.example/" + "a" * 2100, "page": 2}],
                "qr_codes": [{"text": "https://public.example/%%", "page": 3}],
            })
        self.assertEqual(out["status"], "manual_review_required")
        self.assertEqual((out["links"][0]["status"], out["qr_codes"][0]["status"]), ("blocked", "blocked"))
        self.assertEqual((out["links"][0]["page"], out["qr_codes"][0]["page"]), (2, 3))
        probe.assert_not_called()

    def test_pdf_qr_scan_coverage_limit_is_visible(self):
        out, _ = checks.verify_publication_links({"format": "pdf", "page_count": 14})
        self.assertEqual(out["status"], "manual_review_required")
        self.assertEqual(out["pdf_pages_not_qr_scanned"], 2)

    def test_word_qr_finding_uses_image_paragraph_not_first_paragraph(self):
        d = {"segments": [segment("intro", None) | {"id": "first", "locator": {"p_index": 1}},
                          segment("scan to learn more", None) | {"id": "anchor", "locator": {"p_index": 3}}],
             "qr_codes": [{"text": "https://public.example/learn", "p_index": 3}]}
        with patch.object(p, "probe", return_value={"status": "broken", "http_status": 404}):
            _, findings = checks.verify_publication_links(d)
        self.assertEqual(findings[0]["segment_id"], "anchor")

    def test_no_mail_or_nonweb_qr_requests(self):
        with patch.object(p, "probe") as probe:
            out, _ = checks.verify_publication_links({
                "segments": [segment("Email name@example.com.")],
                "qr_codes": [{"text": "a non-web QR payload", "page": 1}],
            })
        self.assertEqual(out["qr_codes"][0]["status"], "not_a_web_url")
        self.assertEqual(out["links"], [])
        probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
