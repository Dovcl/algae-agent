"""Exercise CA validation and real HTTPS verification without changing OS trust."""
import contextlib
import hashlib
import http.server
import importlib.util
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("deployment_install_ca", ROOT / "runtime/install_ca.py")
install_ca = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(install_ca)


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required for CA integration tests")
class InstallCATests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_dir = tempfile.TemporaryDirectory()
        cls.fixture = Path(cls.fixture_dir.name).resolve()  # macOS: /var -> /private/var
        cls.run_openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                        "-subj", "/CN=Algae Deployment Test CA", "-keyout", "root.key", "-out", "root.crt",
                        "-addext", "basicConstraints=critical,CA:TRUE",
                        "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        cls.run_openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
                        "-keyout", "server.key", "-out", "server.csr")
        (cls.fixture / "server.ext").write_text(
            "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost\n", encoding="ascii")
        cls.run_openssl("x509", "-req", "-in", "server.csr", "-CA", "root.crt", "-CAkey", "root.key",
                        "-CAcreateserial", "-days", "2", "-extfile", "server.ext", "-out", "server.crt")
        cls.ca = (cls.fixture / "root.crt").read_bytes()
        cls.leaf = (cls.fixture / "server.crt").read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.fixture_dir.cleanup()

    @classmethod
    def run_openssl(cls, *arguments):
        subprocess.run(["openssl", *arguments], cwd=cls.fixture, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()  # the installer rejects symlinked paths
        self.source = self.base / "source"
        (self.source / "generated").mkdir(parents=True)
        (self.source / "custom").mkdir()
        self.destination = self.base / "installed"

    def put(self, content, name="generated/root.crt"):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def install(self):
        return install_ca.install_certificates(self.source, self.destination)

    def test_empty_placeholder_tree_is_valid(self):
        self.put(b"", "generated/.gitkeep")
        self.put(b"placeholder", "custom/README.md")
        self.assertEqual(self.install(), [])
        self.assertEqual(list(self.destination.glob("*.crt")), [])

    def test_bundle_and_metadata_are_ignored(self):
        self.put(b"not an installable certificate", "generated/host-ca-bundle.pem")
        self.put(b"{}", "generated/manifest.json")
        self.assertEqual(self.install(), [])

    def test_normalizes_and_deduplicates_by_der_hash(self):
        self.put(self.ca)
        self.put(b"\n" + self.ca.replace(b"\n", b"\r\n") + b"\n", "custom/duplicate.crt")
        fingerprints = self.install()
        der = subprocess.run(["openssl", "x509", "-inform", "PEM", "-outform", "DER"],
                             input=self.ca, capture_output=True, check=True).stdout
        expected = hashlib.sha256(der).hexdigest()
        self.assertEqual(fingerprints, [expected])
        self.assertEqual([p.name for p in self.destination.glob("*.crt")], [expected + ".crt"])
        self.assertEqual((self.destination / (expected + ".crt")).read_bytes(), self.ca)

    def test_rejects_nested_and_root_level_certificates(self):
        for name in ("custom/nested/root.crt", "generated/nested/root.crt", "root.crt"):
            with self.subTest(path=name):
                path = self.put(self.ca, name)
                with self.assertRaisesRegex(ValueError, "directly inside generated/ or custom/"):
                    self.install()
                self.assertFalse(self.destination.exists())
                path.unlink()

    def test_rejects_private_key(self):
        self.put((self.fixture / "root.key").read_bytes())
        with self.assertRaisesRegex(ValueError, "Private keys"):
            self.install()
        self.assertFalse(self.destination.exists())

    def test_rejects_key_appended_to_certificate(self):
        self.put(self.ca + (self.fixture / "root.key").read_bytes())
        with self.assertRaisesRegex(ValueError, "Private keys"):
            self.install()

    def test_rejects_non_ca_certificate(self):
        self.put(self.leaf)
        with self.assertRaisesRegex(ValueError, "CA:TRUE"):
            self.install()

    def test_rejects_malformed_or_multiple_certificates(self):
        for content in (b"not a certificate", self.ca + self.ca,
                        b"-----BEGIN CERTIFICATE-----\nZmFrZQ==\n-----END CERTIFICATE-----\n"):
            with self.subTest(content=content[:40]):
                self.put(content)
                with self.assertRaises(ValueError):
                    self.install()

    def test_rejects_source_file_and_directory_symlinks(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "root.crt").write_bytes(self.ca)
        for directory in (False, True):
            link = self.source / ("linked" if directory else "linked.crt")
            try:
                link.symlink_to(outside if directory else outside / "root.crt", target_is_directory=directory)
            except OSError as exc:
                self.skipTest(f"Symlinks unavailable: {exc}")
            with self.subTest(directory=directory), self.assertRaisesRegex(ValueError, "Symlink"):
                self.install()
            link.unlink()

    def test_validation_failure_preserves_previous_installed_set(self):
        self.put(self.ca)
        self.install()
        before = {p.name: p.read_bytes() for p in self.destination.iterdir()}
        self.put(self.leaf, "custom/invalid.crt")
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.destination.iterdir()})

    def test_refresh_removes_stale_owned_certificates(self):
        path = self.put(self.ca)
        self.install()
        path.unlink()
        self.assertEqual(self.install(), [])
        self.assertEqual(list(self.destination.glob("*.crt")), [])

    def test_refuses_to_replace_unmanaged_destination(self):
        self.put(self.ca)
        self.destination.mkdir()
        sentinel = self.destination / "unrelated.txt"
        sentinel.write_text("preserve", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "installer-owned"):
            self.install()
        self.assertEqual(sentinel.read_text(), "preserve")

    def test_refuses_destination_symlink(self):
        self.put(self.ca)
        outside = self.base / "outside"
        outside.mkdir()
        try:
            self.destination.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        with self.assertRaisesRegex(ValueError, "Symlink"):
            self.install()
        self.assertEqual(list(outside.iterdir()), [])

    @contextlib.contextmanager
    def https_server(self, simple_index=False):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = (b'<html><a href="/packages/algae_ca_probe-1.0.0-py3-none-any.whl">'
                        b'algae_ca_probe-1.0.0-py3-none-any.whl</a></html>'
                        if simple_index else b"verified HTTPS\n")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Type", "text/html" if simple_index else "text/plain")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.fixture / "server.crt", self.fixture / "server.key")
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def request(self, url, context):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                             urllib.request.HTTPSHandler(context=context))
        with opener.open(url, timeout=5) as response:
            return response.read()

    def combined_bundle(self):
        self.put(self.ca)
        fingerprints = self.install()
        default = ssl.create_default_context()
        roots = default.get_ca_certs(binary_form=True)
        bundle = self.base / "combined-ca.pem"
        bundle.write_text("".join(ssl.DER_cert_to_PEM_cert(cert) for cert in roots)
                          + (self.destination / (fingerprints[0] + ".crt")).read_text(encoding="ascii"),
                          encoding="ascii")
        return bundle

    def test_real_https_requires_ca_and_still_checks_hostname(self):
        bundle = self.combined_bundle()
        default = ssl.create_default_context()
        combined = ssl.create_default_context(cafile=str(bundle))
        self.assertTrue(combined.check_hostname)
        self.assertEqual(combined.verify_mode, ssl.CERT_REQUIRED)
        with self.https_server() as port:
            with self.assertRaises(urllib.error.URLError) as missing:
                self.request(f"https://localhost:{port}/", default)
            self.assertIsInstance(missing.exception.reason, ssl.SSLCertVerificationError)
            self.assertEqual(self.request(f"https://localhost:{port}/", combined), b"verified HTTPS\n")
            # The certificate permits DNS localhost, deliberately not IP 127.0.0.1.
            with self.assertRaises(urllib.error.URLError) as wrong_hostname:
                self.request(f"https://127.0.0.1:{port}/", combined)
            self.assertIsInstance(wrong_hostname.exception.reason, ssl.SSLCertVerificationError)
            self.assertRegex(str(wrong_hostname.exception.reason), "mismatch|not valid")

    @unittest.skipUnless(importlib.util.find_spec("pip"), "This Python environment has no pip")
    def test_real_pip_https_index_requires_explicit_combined_ca_bundle(self):
        bundle = self.combined_bundle()
        removed = {"REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR",
                   "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith("PIP_") and key.upper() not in removed}
        environment.update(PIP_CONFIG_FILE=os.devnull, NO_PROXY="localhost,127.0.0.1")
        with self.https_server(simple_index=True) as port:
            arguments = [sys.executable, "-m", "pip", "index", "versions", "algae-ca-probe",
                         "--index-url", f"https://localhost:{port}/simple", "--retries", "0",
                         "--timeout", "5", "--disable-pip-version-check", "--no-cache-dir"]
            untrusted = subprocess.run(arguments, capture_output=True, text=True,
                                       env=environment, timeout=30)
            self.assertNotEqual(untrusted.returncode, 0)
            # OpenSSL reports CERTIFICATE_VERIFY_FAILED; pip on macOS uses the system trust store.
            self.assertRegex(untrusted.stdout + untrusted.stderr, "CERTIFICATE_VERIFY_FAILED|certificate is not trusted")
            environment["PIP_CERT"] = str(bundle)
            trusted = subprocess.run(arguments, capture_output=True, text=True,
                                     env=environment, timeout=30)
            self.assertEqual(trusted.returncode, 0, trusted.stdout + trusted.stderr)
            self.assertIn("1.0.0", trusted.stdout)


if __name__ == "__main__":
    unittest.main()
