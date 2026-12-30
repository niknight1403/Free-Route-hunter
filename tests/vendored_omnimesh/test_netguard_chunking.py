"""Tests fuer SSRF-Schutz und Chunking."""

from __future__ import annotations

import unittest

from omnimesh.chunking import chunk_text, merge_partials
from omnimesh.config import MeshConfig
from omnimesh.errors import PolicyError
from omnimesh.netguard import assert_safe_url, is_public_ip

PUBLIC = "93.184.216.34"


class TestNetGuard(unittest.TestCase):
    def test_public_https_is_allowed(self) -> None:
        target = assert_safe_url(
            "https://api.example.com/v1/chat?x=1",
            allowed_hosts=("api.example.com",),
            resolver=lambda host, port: [PUBLIC],
        )
        self.assertEqual(target.host, "api.example.com")
        self.assertEqual(target.port, 443)
        self.assertEqual(target.path, "/v1/chat?x=1")
        self.assertEqual(target.ip, PUBLIC)

    def test_plain_http_is_rejected_by_default(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url("http://api.example.com/x", resolver=lambda host, port: [PUBLIC])

    def test_plain_http_allowed_when_tls_not_required(self) -> None:
        target = assert_safe_url(
            "http://api.example.com/x",
            allowed_hosts=("api.example.com",),
            require_tls=False,
            resolver=lambda host, port: [PUBLIC],
        )
        self.assertEqual(target.port, 80)

    def test_empty_allowlist_denies_public_host(self) -> None:
        with self.assertRaisesRegex(PolicyError, "not in allowlist"):
            assert_safe_url("https://api.example.com/x", resolver=lambda host, port: [PUBLIC])

    def test_localhost_is_blocked(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url("https://localhost/x", resolver=lambda host, port: ["127.0.0.1"])

    def test_private_ip_literal_is_blocked(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url("https://10.1.2.3/x", allowed_hosts=("10.1.2.3",))
        with self.assertRaises(PolicyError):
            assert_safe_url("https://192.168.0.10/x", allowed_hosts=("192.168.0.10",))
        with self.assertRaises(PolicyError):
            assert_safe_url(
                "https://169.254.169.254/latest/meta-data",
                allowed_hosts=("169.254.169.254",),
            )

    def test_ipv6_loopback_is_blocked(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url("https://[::1]/x", allowed_hosts=("::1",))

    def test_dns_resolving_to_private_is_blocked(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url(
                "https://evil.example.com/x",
                allowed_hosts=("evil.example.com",),
                resolver=lambda host, port: ["127.0.0.1"],
            )

    def test_mixed_resolution_is_blocked(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url(
                "https://rebind.example.com/x",
                allowed_hosts=("rebind.example.com",),
                resolver=lambda host, port: [PUBLIC, "10.0.0.5"],
            )

    def test_allowlist_exact_and_wildcard(self) -> None:
        assert_safe_url(
            "https://api.example.com/x",
            allowed_hosts=("api.example.com",),
            resolver=lambda host, port: [PUBLIC],
        )
        assert_safe_url(
            "https://sub.example.com/x",
            allowed_hosts=("*.example.com",),
            resolver=lambda host, port: [PUBLIC],
        )
        with self.assertRaises(PolicyError):
            assert_safe_url(
                "https://other.example.org/x",
                allowed_hosts=("*.example.com",),
                resolver=lambda host, port: [PUBLIC],
            )

    def test_credentials_in_url_are_rejected(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url(
                "https://user:pass@api.example.com/x",
                allowed_hosts=("api.example.com",),
                resolver=lambda host, port: [PUBLIC],
            )

    def test_unsupported_scheme(self) -> None:
        with self.assertRaises(PolicyError):
            assert_safe_url("file:///etc/passwd")

    def test_dns_failure_is_policy_error(self) -> None:
        def broken(host: str, port: int) -> list[str]:
            raise OSError("nxdomain")

        with self.assertRaises(PolicyError):
            assert_safe_url(
                "https://nx.example.com/x", allowed_hosts=("nx.example.com",), resolver=broken
            )

    def test_is_public_ip(self) -> None:
        self.assertTrue(is_public_ip(PUBLIC))
        self.assertFalse(is_public_ip("127.0.0.1"))
        self.assertFalse(is_public_ip("::1"))
        self.assertFalse(is_public_ip("100.64.0.1"))
        self.assertFalse(is_public_ip("198.18.0.1"))
        self.assertFalse(is_public_ip("not-an-ip"))


class TestLocalNetworkDefaults(unittest.TestCase):
    def test_local_endpoints_are_disabled_by_default(self) -> None:
        self.assertFalse(MeshConfig().allow_local_endpoints)
        self.assertFalse(MeshConfig.from_env({}).allow_local_endpoints)


class TestChunking(unittest.TestCase):
    def test_short_text_single_chunk(self) -> None:
        chunks = chunk_text("hello", 100, 10)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, "hello")

    def test_empty_text(self) -> None:
        self.assertEqual(chunk_text("", 100, 10), [])

    def test_split_covers_text_without_infinite_loop(self) -> None:
        text = "x" * 5_000
        chunks = chunk_text(text, 1_000, 900)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[-1].end, len(text))
        self.assertTrue(all(len(chunk.text) <= 1_000 for chunk in chunks))

    def test_sentence_boundary_preferred(self) -> None:
        text = ("Satz eins. " * 100).strip()
        chunks = chunk_text(text, 120, 10)
        self.assertTrue(chunks[0].text.endswith(". "))

    def test_invalid_parameters(self) -> None:
        with self.assertRaises(PolicyError):
            chunk_text("abc", 0, 0)
        with self.assertRaises(PolicyError):
            chunk_text("abc", 10, 10)

    def test_merge_partials_is_deterministic(self) -> None:
        merged = merge_partials(["a", "b"])
        self.assertIn("1/2", merged)
        self.assertIn("2/2", merged)
        self.assertEqual(merge_partials(["only"]), "only")


if __name__ == "__main__":
    unittest.main()
