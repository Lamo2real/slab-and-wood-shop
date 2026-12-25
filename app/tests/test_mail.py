"""Secrets and mail: vault.py, dev/vault.py and mail.py. The mail server is a small one on this computer."""
import base64
import contextlib
import os
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from dev.vault import LocalVault
from slab import mail, vault

KEY = "07" * 32
# Made by the Node version (db.js) from the password below.
OLD_HASH = ("00112233445566778899aabbccddeeff:26304cb68afdadde0ca691af866105f9c823f8f34b89328a2a5c006773e25281"
            "15ca30034c53cb9c5b6029849731290247f8300a046bda20edc8b89ffd52f149")


def ctx(smtp=None, left=60, now=1735689600000):
    x = types.SimpleNamespace(clock=now, sent=[])
    x.now = lambda: x.clock
    x.left = lambda: left
    x.smtp = lambda: smtp
    x.cfg = types.SimpleNamespace(local=True)
    x.vault = LocalVault("unused.key", {"SECRET_KEY": KEY})
    x.files = types.SimpleNamespace(outbox=lambda *a: x.sent.append(a))
    return x


class Hashes(unittest.TestCase):
    def test_passwords(self):
        self.assertTrue(vault.verify_pw("prov-lösen-åäö", OLD_HASH))
        self.assertFalse(vault.verify_pw("prov-losen-aao", OLD_HASH))
        h = vault.hash_pw("ett-langt-losen")
        self.assertTrue(vault.verify_pw("ett-langt-losen", h))
        self.assertNotEqual(h, vault.hash_pw("ett-langt-losen"))
        for bad in ("", ":", "x", OLD_HASH[:-1], None):
            self.assertFalse(vault.verify_pw("", bad))

    def test_dummy_runs_scrypt(self):
        with mock.patch.object(vault.hashlib, "scrypt", wraps=vault.hashlib.scrypt) as s:
            self.assertFalse(vault.verify_pw("", vault.DUMMY))
        s.assert_called_once()

    def test_same_as_node(self):
        x = ctx(now=1000000000)
        self.assertEqual(vault.sign(x, "sluta", 12), "12.QgwOeXHDXsZUrV-T9Bx0bbJ33OD7tKt7JHdi1kDyQ9U")
        self.assertEqual(vault.mac(x, "link1000300000"), "l-vedWJZHj7W3rk3TxqsEpViGlP7NXw_nyWQqoV6mqs")
        self.assertEqual(vault.ticket(x, "link", 300000), "1000300000.l-vedWJZHj7W3rk3TxqsEpViGlP7NXw_nyWQqoV6mqs")
        self.assertEqual(vault.sha(""), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")

    def test_tickets_and_signs(self):
        x = ctx()
        t, s = vault.ticket(x, "link", 1000), vault.sign(x, "ja", 7)
        self.assertTrue(vault.good_ticket(x, "link", t))
        self.assertFalse(vault.good_ticket(x, "preview", t))
        self.assertFalse(vault.good_ticket(x, "link", "9" + t))
        self.assertEqual(vault.check_sign(x, "ja", s), 7)
        self.assertEqual(vault.check_sign(x, "sluta", s), 0)
        self.assertEqual(vault.check_sign(x, "ja", "8" + s[1:]), 0)
        for bad in (None, "", ".", "7", "7.", "٧" + s[1:], "9" * 5000 + ".x", "7.\ud800", "7.å"):
            self.assertEqual(vault.check_sign(x, "ja", bad), 0)
            self.assertFalse(vault.good_ticket(x, "link", bad))
        x.clock += 1000
        self.assertFalse(vault.good_ticket(x, "link", t))


class Local(unittest.TestCase):
    def test_key_file(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        v = LocalVault(d + "/ny/secret.key", {})
        self.assertEqual(stat.S_IMODE(os.stat(d + "/ny/secret.key").st_mode), 0o600)
        self.assertEqual(LocalVault(d + "/ny", {}).master(), v.master())      # the folder works too
        self.assertEqual(LocalVault(d, {"SECRET_KEY": KEY}).master(), bytes.fromhex(KEY))
        with self.assertRaises(ValueError):
            LocalVault(d, {"SECRET_KEY": "abc"})

    def test_seal(self):
        v = LocalVault("x.key", {"SECRET_KEY": KEY})
        for s in ("", "å", "x" * 32, "nyckel" * 50):
            a = v.seal(s)
            self.assertEqual(v.open(a), s)
            self.assertNotEqual(a, v.seal(s))
            raw = bytearray(base64.b64decode(a))
            raw[-1] ^= 1
            with self.assertRaises(ValueError):
                v.open(base64.b64encode(raw).decode())
        v.drop(a), v.create_master()
        self.assertEqual(v.open(a), s)


@mock_aws
class Ssm(unittest.TestCase):
    def setUp(self):
        fake = dict.fromkeys(("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"), "testing")
        p = mock.patch.dict(os.environ, fake)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("AWS_PROFILE", None)
        self.ssm = boto3.client("ssm", region_name="eu-north-1")
        self.v = vault.SsmVault(self.ssm, "/slabwood/prod")

    def test_seal_open_drop(self):
        a = self.v.seal("hemligt å")
        self.assertRegex(a, r"\Assm:[0-9a-f]{32}\Z")
        name = "/slabwood/prod/sealed/" + a[4:]
        self.assertEqual(self.ssm.get_parameter(Name=name)["Parameter"]["Type"], "SecureString")
        self.assertEqual(self.ssm.list_tags_for_resource(ResourceType="Parameter", ResourceId=name)["TagList"],
                         [{"Key": "app", "Value": "slabwood"}])
        other = vault.SsmVault(self.ssm, "/slabwood/prod/")
        self.assertEqual(other.open(a), "hemligt å")
        with mock.patch.object(other, "ssm", None):       # from memory now
            self.assertEqual(other.open(a), "hemligt å")
        self.v.drop(a)
        self.v.drop(a)
        self.v.drop("")
        with mock.patch.object(vault.time, "sleep"), self.assertRaises(ClientError):
            self.v.open(a)

    def test_only_own_references(self):
        for bad in ("", None, "ssm:", "ssm:../smtp", "ssm:" + "a" * 32 + "\n", "a" * 32):
            with self.assertRaises(ValueError):
                self.v.open(bad)

    def test_drop_never_raises(self):
        self.v.ssm = mock.Mock(delete_parameter=mock.Mock(side_effect=OSError("x")))
        with mock.patch.object(vault, "log") as log:
            self.v.drop("ssm:" + "a" * 32)
            self.v.drop("skräp")
        self.assertEqual(log.call_count, 2)
        self.assertNotIn("a" * 32, str(log.call_args_list))

    def test_open_waits_for_a_new_value(self):
        a, real = self.v.seal("x"), self.ssm.get_parameter
        missing = ClientError({"Error": {"Code": "ParameterNotFound"}}, "GetParameter")
        get = mock.Mock(side_effect=[missing, real(Name="/slabwood/prod/sealed/" + a[4:], WithDecryption=True)])
        with mock.patch.object(vault.time, "sleep"):
            self.assertEqual(vault.SsmVault(mock.Mock(get_parameter=get), "/slabwood/prod").open(a), "x")

    def test_master(self):
        with self.assertRaises(ClientError):
            self.v.master()
        self.v.create_master()
        m = self.v.master()
        self.assertEqual(len(m), 32)
        self.v.create_master()
        self.assertEqual(vault.SsmVault(self.ssm, "/slabwood/prod").master(), m)
        self.ssm.put_parameter(Name="/slabwood/prod/master", Value="kort", Type="SecureString", Overwrite=True)
        with self.assertRaises(ValueError) as e:
            vault.SsmVault(self.ssm, "/slabwood/prod").master()
        self.assertNotIn("kort", str(e.exception))


class Server:
    """A mail server for one conversation. answers changes a reply; None hangs up; "wait" says nothing."""

    def __init__(self, tls, **answers):
        self.log, self.answers = b"", answers
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.done = threading.Event()
        self.tls = tls
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        with contextlib.suppress(OSError):
            raw, _ = self.sock.accept()
            with raw, self.tls.wrap_socket(raw, server_side=True) as s:
                s.settimeout(10)
                self.talk(s)

    def talk(self, s):
        usual = {"HELLO": "220 hej", "EHLO": "250-localhost\r\n250 AUTH PLAIN", "AUTH": "235 ok", "MAIL": "250 ok",
                 "RCPT": "250 ok", "DATA": "354 go", "TEXT": "250 ok", "QUIT": "221 bye"}
        step = "HELLO"
        while True:
            a = self.answers.get(step, usual[step])
            if a is None:
                return
            if a == "wait":
                self.done.wait(10)
                return
            for part in a if isinstance(a, list) else [a + "\r\n"]:    # a list: sent in pieces
                s.sendall(part.encode())
                time.sleep(.01)
            if step == "QUIT":
                return
            end, got = b"\r\n.\r\n" if step == "DATA" else b"\r\n", b""
            if step == "DATA" and self.answers.get("CUT"):             # hang up in the middle of the text
                self.log += s.recv(20)
                return
            while not got.endswith(end):
                d = s.recv(65536)
                if not d:
                    return
                got += d
            self.log += got
            step = "TEXT" if step == "DATA" else got[:4].decode()

    def close(self):
        self.done.set()
        self.sock.close()
        self.thread.join(5)


class Mail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir)
        k, cls.cert = cls.dir + "/k.pem", cls.dir + "/c.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", k, "-out", cls.cert,
                        "-days", "2", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"],
                       check=True, capture_output=True)
        cls.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.tls.load_cert_chain(cls.cert, k)

    def go(self, *, trust=True, host="localhost", left=60, to="till@example.test", html=None, headers=None, **answers):
        srv = Server(self.tls, **answers)
        self.addCleanup(srv.close)
        box = types.SimpleNamespace(host=host, port=srv.port, user="fran@example.test", password="prov", sender="")
        with mock.patch.dict(os.environ, {"SSL_CERT_FILE": self.cert} if trust else {}):
            if not trust:
                os.environ.pop("SSL_CERT_FILE", None)
            try:
                mail.send(ctx(box, left), to, "Lösenord", "Välj här åäö " * 20, html, headers)
                return srv, None
            except mail.MailError as e:
                return srv, e
            finally:
                srv.done.set()

    def test_sent(self):
        srv, e = self.go(headers={"List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})
        self.assertIsNone(e)
        srv.thread.join(5)
        log = srv.log.decode()
        for line in ("EHLO localhost", "AUTH PLAIN " + base64.b64encode(b"\0fran@example.test\0prov").decode(),
                     "MAIL FROM:<fran@example.test>", "RCPT TO:<till@example.test>", "DATA", "To: <till@example.test>",
                     "Date: Wed, 01 Jan 2025 00:00:00 +0000", "List-Unsubscribe-Post: List-Unsubscribe=One-Click", "QUIT"):
            self.assertIn(line + "\r\n", log)
        self.assertRegex(log, r"Message-ID: <[0-9a-f]{32}@example\.test>\r\n")
        body = log.split("base64\r\n\r\n")[1].split("\r\n.")[0]
        self.assertEqual(base64.b64decode(body).decode(), "Välj här åäö " * 20)
        self.assertLessEqual(max(map(len, body.split("\r\n"))), 76)

    def test_large_html_mail(self):
        srv, e = self.go(html="<p>å</p>" * 40000)
        self.assertIsNone(e)
        self.assertIn(b"Content-Type: multipart/alternative", srv.log)
        self.assertEqual(base64.b64decode(srv.log.split(b"base64\r\n\r\n")[2].split(b"\r\n--del")[0]).decode(),
                         "<p>å</p>" * 40000)

    def test_answer_in_pieces(self):
        self.assertIsNone(self.go(EHLO=["250-loc", "alhost\r\n25", "0 AUTH PLAIN\r", "\n"])[1])

    def test_definite_no(self):
        for step, answer in (("HELLO", "554 nej"), ("AUTH", "535 nej"), ("RCPT", "550 nej"), ("DATA", "451 nej"),
                             ("TEXT", "550 nej"), ("TEXT", "451 senare"), ("TEXT", "550-nej\r\n550 nej")):
            _, e = self.go(**{step: answer})
            self.assertEqual((str(e), e.maybe_sent), ("Mejlservern svarade " + answer[:3], False), (step, answer))

    def test_cut_before_the_final_dot(self):
        for answers in ({"HELLO": None}, {"RCPT": None}, {"DATA": None}):
            _, e = self.go(**answers)
            self.assertIs(e.maybe_sent, False, answers)
        # A long text, so that the hang-up comes while it is still being written.
        _, e = self.go(CUT=True, html="x" * 20_000_000)
        self.assertIs(e.maybe_sent, False)

    def test_cut_after_the_final_dot(self):
        for answer in (None, ["250 o"], ["250-ok\r\n"]):
            srv, e = self.go(TEXT=answer, left=5)
            self.assertIs(e.maybe_sent, True, answer)
            self.assertTrue(srv.log.endswith(b"\r\n.\r\n"))

    def test_time_budget(self):
        start = time.monotonic()
        _, e = self.go(TEXT="wait", left=4)
        self.assertEqual((str(e), e.maybe_sent), ("Mejlservern svarar inte", True))
        _, e = self.go(EHLO="wait", left=4)
        self.assertEqual((str(e), e.maybe_sent), ("Mejlservern svarar inte", False))
        self.assertLess(time.monotonic() - start, 6)
        srv, e = self.go(left=3)
        self.assertEqual((e.maybe_sent, srv.log), (False, b""))

    def test_hang_up_after_ok_is_still_sent(self):
        self.assertIsNone(self.go(QUIT=None)[1])

    def test_wrong_certificate(self):
        for how in ({"trust": False}, {"host": "127.0.0.1"}):
            srv, e = self.go(**how)
            self.assertIs(e.maybe_sent, False)
            self.assertEqual(srv.log, b"")               # the password never left

    def test_only_mail_errors(self):
        x = ctx()
        x.smtp = mock.Mock(side_effect=RuntimeError("hemligt"))
        with self.assertRaises(mail.MailError) as e:
            mail.send(x, "a@example.test", "s", "t")
        self.assertEqual((str(e.exception), e.exception.maybe_sent), ("RuntimeError", False))
        for host in ("", "a..b", "x" * 80 + ".test"):
            box = types.SimpleNamespace(host=host or "localhost", port=1, user="u", password="p", sender="")
            with self.assertRaises(mail.MailError):
                mail.send(ctx(box), "a@example.test", "s", "t")

    def test_bad_address(self):
        for to in ("a@example.test\r\nBcc: b@example.test", "<a@example.test>"):
            with self.assertRaises(mail.MailError):
                mail.send(ctx(), to, "s", "t")

    def test_not_connected(self):
        x = ctx()
        self.assertFalse(mail.ready(x))
        mail.send(x, "a@example.test", "Ämne", "Text", "<p>")
        self.assertEqual(x.sent, [("a@example.test", "Ämne", "Text", "<p>")])
        x.cfg.local = False                             # in the cloud it must never look as if the mail was sent
        with self.assertRaises(mail.MailError) as e:
            mail.send(x, "a@example.test", "Ämne", "Text")
        self.assertEqual((e.exception.maybe_sent, len(x.sent)), (False, 1))
        half = types.SimpleNamespace(host="h", port=465, user="u", password="", sender="")
        self.assertFalse(mail.ready(ctx(half)))
        half.password = "p"
        self.assertTrue(mail.ready(ctx(half)))


if __name__ == "__main__":
    unittest.main()
