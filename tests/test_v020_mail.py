"""v0.2.0 e-mail with a real SMTP conversation (Brevo-like: STARTTLS on 587, TLS on 465, login).

A tiny threaded SMTP server stands in for Brevo (aiosmtpd is not a dependency). It speaks EHLO,
STARTTLS, AUTH PLAIN, MAIL/RCPT/DATA and QUIT, and can use TLS from the first byte (port 465
style). TLS tests use a self-signed certificate made with `cryptography` (skipped without it).
"""

from __future__ import annotations

import base64
import datetime as dt
import email
import email.policy
import logging
import re
import socket
import socketserver
import ssl
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cairn import mail
from cairn.config import set_settings

PASSWORD = "xsmtpsib-s3cret-KEY-0123456789"
LOGIN = "8a1b2c001@smtp-brevo.com"


# --------------------------------------------------------------------------- test SMTP server


@dataclass
class Received:
    mail_from: str
    rcpts: list[str]
    data: bytes
    tls: bool
    login: str | None

    @property
    def message(self) -> email.message.EmailMessage:
        return email.message_from_bytes(self.data, policy=email.policy.default)  # type: ignore[return-value]


@dataclass
class Box:
    """What the server got, and how it behaves."""

    received: list[Received] = field(default_factory=list)
    starttls: bool = True  # offer STARTTLS
    implicit_tls: bool = False  # TLS from the first byte (port 465 style)
    user: str = LOGIN
    password: str = PASSWORD
    refuse_sender: bool = False
    server_ctx: ssl.SSLContext | None = None
    commands: list[str] = field(default_factory=list)


class _Handler(socketserver.StreamRequestHandler):
    server: _Server

    def setup(self) -> None:
        box = self.server.box
        self.tls = False
        if box.implicit_tls:
            assert box.server_ctx is not None
            self.request = box.server_ctx.wrap_socket(self.request, server_side=True)
            self.tls = True
        super().setup()

    def _send(self, line: str) -> None:
        self.wfile.write((line + "\r\n").encode())
        self.wfile.flush()

    def _rewrap(self) -> None:
        box = self.server.box
        assert box.server_ctx is not None
        self.request = box.server_ctx.wrap_socket(self.request, server_side=True)
        self.connection = self.request
        self.rfile = self.request.makefile("rb")
        self.wfile = self.request.makefile("wb")
        self.tls = True

    def handle(self) -> None:  # noqa: C901 - a small state machine
        box = self.server.box
        login: str | None = None
        mail_from, rcpts = "", []
        self._send("220 test ESMTP")
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode(errors="replace").rstrip("\r\n")
            cmd = line.upper()
            box.commands.append(line)
            if cmd.startswith(("EHLO", "HELO")):
                ext = ["250-test", "250-AUTH PLAIN", "250-8BITMIME"]
                if box.starttls and not self.tls:
                    ext.append("250-STARTTLS")
                self._send("\r\n".join([*ext, "250 SMTPUTF8"]))
            elif cmd == "STARTTLS":
                self._send("220 go ahead")
                self._rewrap()
            elif cmd.startswith("AUTH PLAIN"):
                parts = line.split(" ", 2)
                blob = parts[2] if len(parts) > 2 else ""
                _authz, user, pw = base64.b64decode(blob).decode().split("\0")
                if user == box.user and pw == box.password:
                    login = user
                    self._send("235 2.7.0 Authentication successful")
                else:
                    self._send("535 5.7.8 Authentication failed")
            elif cmd.startswith("MAIL FROM:"):
                if box.refuse_sender:
                    self._send("550 5.7.1 Sender not verified")
                    continue
                mail_from, rcpts = line[10:].split()[0].strip("<>"), []
                self._send("250 OK")
            elif cmd.startswith("RCPT TO:"):
                rcpts.append(line[8:].strip().strip("<>"))
                self._send("250 OK")
            elif cmd == "DATA":
                self._send("354 go on")
                buf: list[bytes] = []
                while True:
                    d = self.rfile.readline()
                    if d in (b".\r\n", b".\n", b""):
                        break
                    buf.append(d[1:] if d.startswith(b"..") else d)
                box.received.append(Received(mail_from, rcpts, b"".join(buf), self.tls, login))
                self._send("250 OK queued")
            elif cmd in ("RSET", "NOOP"):
                self._send("250 OK")
            elif cmd == "QUIT":
                self._send("221 bye")
                return
            else:
                self._send("502 not here")


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True
    box: Box


@pytest.fixture
def smtp() -> Iterator[tuple[int, Box]]:
    """A plain local SMTP server (STARTTLS offered only when a certificate is set)."""
    box = Box(starttls=False)
    srv = _Server(("127.0.0.1", 0), _Handler)
    srv.box = box
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], box
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def certs(tmp_path: Path, monkeypatch) -> ssl.SSLContext:
    """A self-signed certificate for 127.0.0.1; Cairn's client trusts it. Returns the server
    context."""
    x509 = pytest.importorskip("cryptography.x509")
    import ipaddress

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(cert_file, key_file)
    monkeypatch.setattr(mail, "_ssl_context", lambda: ssl.create_default_context(cafile=cert_file))
    return server_ctx


def _use(settings, port: int, *, tls: bool = False, user: str = "", password: str = "") -> None:
    settings.smtp_host = "127.0.0.1"
    settings.smtp_port = port
    settings.smtp_tls = tls
    settings.smtp_user = user
    settings.smtp_password = password
    settings.smtp_from = "Cairn <noreply@cairnlab.dev>"
    set_settings(settings)


# --------------------------------------------------------------------------- From, headers


@pytest.mark.parametrize(
    ("raw", "name", "addr"),
    [
        ("Cairn <noreply@cairnlab.dev>", "Cairn", "noreply@cairnlab.dev"),
        ("noreply@cairnlab.dev", "Cairn", "noreply@cairnlab.dev"),
        ("  Lab Robot <robot@lab.example.org>  ", "Lab Robot", "robot@lab.example.org"),
        ('"Cairn, ETH" <noreply@cairnlab.dev>', "Cairn, ETH", "noreply@cairnlab.dev"),
    ],
)
def test_from_accepts_name_and_bare_address(settings, raw, name, addr):
    settings.smtp_host, settings.smtp_from = "smtp-relay.brevo.com", raw
    a = mail.sender(settings)
    assert (a.display_name, a.addr_spec) == (name, addr)


def test_from_fallbacks_and_bad_value(settings):
    settings.smtp_host = "smtp-relay.brevo.com"
    settings.smtp_user = LOGIN
    assert mail.sender(settings).addr_spec == LOGIN  # empty FROM: the login, if it is an address
    settings.smtp_user = "apikey"
    assert mail.sender(settings).addr_spec == "cairn@smtp-relay.brevo.com"
    settings.smtp_from = "not an address"
    with pytest.raises(mail.MailError, match="CAIRN_SMTP_FROM"):
        mail.sender(settings)
    assert "CAIRN_SMTP_FROM" in mail.smtp_status(settings)["problem"]


def test_message_headers_and_plain_text(settings):
    settings.smtp_host = "smtp-relay.brevo.com"
    settings.smtp_from = "Cairn <noreply@cairnlab.dev>"
    settings.admin_email = "admin@cairnlab.dev"
    msg = mail.build_message("ada@example.org", "Hi", "Plain body\n", settings)
    assert msg["From"] == "Cairn <noreply@cairnlab.dev>"
    assert msg["Reply-To"] == "admin@cairnlab.dev"
    assert re.fullmatch(r"<[^@<>]+@cairnlab\.dev>", msg["Message-ID"])
    assert msg["Date"].datetime is not None
    assert msg.get_content_type() == "text/plain"
    both = mail.build_message("ada@example.org", "Hi", "Plain", settings, html="<p>Hi</p>")
    assert both.get_body(("plain",)).get_content().strip() == "Plain"
    assert both.get_body(("html",)) is not None
    settings.admin_email = ""
    assert "Reply-To" not in mail.build_message("ada@example.org", "Hi", "x", settings)


def test_status_never_shows_the_password(settings):
    assert mail.smtp_status(settings) == {"configured": False}
    settings.smtp_host, settings.smtp_port = "smtp-relay.brevo.com", 587
    settings.smtp_user, settings.smtp_password = LOGIN, PASSWORD
    settings.smtp_from = "noreply@cairnlab.dev"
    st = mail.smtp_status(settings)
    assert st["security"] == "starttls" and st["password_set"] is True and st["login"] is True
    assert st["sender"] == "Cairn <noreply@cairnlab.dev>" and st["problem"] is None
    assert PASSWORD not in repr(st)
    settings.smtp_port = 465
    assert mail.smtp_status(settings)["security"] == "ssl"
    settings.smtp_port, settings.smtp_tls = 25, False
    assert mail.smtp_status(settings)["security"] == "none"


# --------------------------------------------------------------------------- transport


def test_send_plain_local_relay(settings, smtp):
    port, box = smtp
    _use(settings, port)
    mail.send_email("ada@example.org", "Hello", "Body text\n", settings)
    (got,) = box.received
    assert got.rcpts == ["ada@example.org"] and got.mail_from == "noreply@cairnlab.dev"
    assert got.message["Subject"] == "Hello" and got.message["Message-ID"]
    assert got.tls is False and got.login is None


def test_starttls_and_login_like_brevo(settings, smtp, certs):
    port, box = smtp
    box.starttls, box.server_ctx = True, certs
    _use(settings, port, tls=True, user=LOGIN, password=PASSWORD)
    mail.send_email("ada@example.org", "Over TLS", "Body\n", settings)
    (got,) = box.received
    assert got.tls is True and got.login == LOGIN
    # STARTTLS came before AUTH (the password never goes in clear text)
    cmds = [c.split()[0].upper() for c in box.commands]
    assert cmds.index("STARTTLS") < cmds.index("AUTH")


def test_starttls_is_required_when_tls_is_on(settings, smtp, caplog):
    port, box = smtp  # this server does not offer STARTTLS
    _use(settings, port, tls=True, user=LOGIN, password=PASSWORD)
    with pytest.raises(mail.MailError, match="STARTTLS"):
        mail.send_email("ada@example.org", "x", "y", settings)
    assert box.received == [] and not any(c.upper().startswith("AUTH") for c in box.commands)


def test_implicit_tls_port_465(settings, smtp, certs, monkeypatch):
    port, box = smtp
    box.implicit_tls, box.server_ctx = True, certs
    monkeypatch.setattr(mail, "IMPLICIT_TLS_PORTS", {465, port})
    _use(settings, port, tls=True, user=LOGIN, password=PASSWORD)
    mail.send_email("ada@example.org", "SMTPS", "Body\n", settings)
    (got,) = box.received
    assert got.tls is True and got.login == LOGIN
    assert not any(c.upper() == "STARTTLS" for c in box.commands)


def test_wrong_password_is_clear_and_never_logged(settings, smtp, caplog):
    port, box = smtp
    _use(settings, port, user=LOGIN, password=PASSWORD + "-wrong")
    caplog.set_level(logging.DEBUG)
    with pytest.raises(mail.MailError) as err:
        mail.send_email("ada@example.org", "x", "y", settings)
    msg = str(err.value)
    assert "Login failed (535" in msg and "SMTP key" in msg
    plain = base64.b64encode(f"\0{LOGIN}\0{PASSWORD}-wrong".encode()).decode()
    for secret in (PASSWORD, plain):
        assert secret not in msg and secret not in caplog.text
    assert "could not send" in caplog.text and "a…@example.org" in caplog.text


def test_refused_sender_is_explained(settings, smtp):
    port, box = smtp
    box.refuse_sender = True
    _use(settings, port)
    with pytest.raises(mail.MailError, match="refused the sender noreply@cairnlab.dev"):
        mail.send_email("ada@example.org", "x", "y", settings)


def test_scrub_removes_password_forms(settings):
    settings.smtp_user, settings.smtp_password = LOGIN, PASSWORD
    b64 = base64.b64encode(PASSWORD.encode()).decode()
    assert mail._scrub(f"a {PASSWORD} b {b64}", settings) == "a *** b ***"


@pytest.fixture
def silent_server() -> Iterator[int]:
    """Accepts connections and never answers (a slow or blocked mail server)."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    conns: list[socket.socket] = []
    stop = threading.Event()

    def accept() -> None:
        srv.settimeout(0.1)
        while not stop.is_set():
            try:
                conns.append(srv.accept()[0])
            except OSError:
                continue

    threading.Thread(target=accept, daemon=True).start()
    yield srv.getsockname()[1]
    stop.set()
    for c in conns:
        c.close()
    srv.close()


def test_slow_server_times_out_with_a_clear_message(settings, silent_server, monkeypatch):
    monkeypatch.setattr(mail, "SMTP_TIMEOUT", 0.5)
    _use(settings, silent_server)
    t0 = time.monotonic()
    with pytest.raises(mail.MailError, match=r"No answer from 127\.0\.0\.1:\d+"):
        mail.send_email("ada@example.org", "x", "y", settings)
    assert time.monotonic() - t0 < 5


def test_no_server_is_a_clear_message(settings):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    _use(settings, free)
    with pytest.raises(mail.MailError, match="Could not connect"):
        mail.send_email("ada@example.org", "x", "y", settings)


# --------------------------------------------------------------------------- invites, reset


@pytest.fixture
def owner_project(client, make_user, make_project, login):
    owner = make_user("owner@example.org", name="Olga Owner")
    project = make_project(owner, slug="lab", name="Glacier Lab")
    login(client, owner)
    return project


def test_invite_email_goes_out_with_the_base_url_link(settings, smtp, client, owner_project):
    port, box = smtp
    _use(settings, port)
    settings.base_url = "https://cairn.example.org"
    r = client.post(
        "/api/projects/lab/invites", json={"role": "viewer", "email": "new@example.org"}
    )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["emailed"] is True and out["email_error"] is None
    assert out["url"].startswith("https://cairn.example.org/invite/")
    (got,) = box.received
    msg = got.message
    assert got.rcpts == ["new@example.org"]
    assert msg["Subject"] == 'Olga Owner invited you to "Glacier Lab" on Cairn'
    assert msg["From"] == "Cairn <noreply@cairnlab.dev>" and msg["Message-ID"] and msg["Date"]
    assert out["url"] in msg.get_content()


def test_invite_still_returns_its_link_when_mail_fails(settings, smtp, client, owner_project):
    port, box = smtp
    _use(settings, port, user=LOGIN, password="wrong")
    r = client.post(
        "/api/projects/lab/invites", json={"role": "viewer", "email": "new@example.org"}
    )
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["emailed"] is False and "Copy the link" in out["email_error"]
    assert "/invite/" in out["url"] and out["token"]
    assert "wrong" not in out["email_error"]


def test_slow_mail_server_does_not_hold_the_invite(
    settings, silent_server, client, owner_project, monkeypatch
):
    monkeypatch.setattr(mail, "SMTP_TIMEOUT", 3.0)
    monkeypatch.setattr(mail, "INVITE_WAIT_SECONDS", 0.3)
    _use(settings, silent_server)
    t0 = time.monotonic()
    r = client.post(
        "/api/projects/lab/invites", json={"role": "viewer", "email": "new@example.org"}
    )
    assert time.monotonic() - t0 < 2.5
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["emailed"] is False and "slow" in out["email_error"] and out["url"]


def test_password_reset_email_goes_out(settings, smtp, anon_client, make_user):
    port, box = smtp
    _use(settings, port)
    settings.base_url = "https://cairn.example.org"
    make_user("ann@example.org", name="Ann")
    r = anon_client.post("/api/auth/forgot", json={"email": "ann@example.org"})
    assert r.status_code == 202
    (got,) = box.received
    assert got.rcpts == ["ann@example.org"]
    assert got.message["Subject"] == "Reset your Cairn password"
    assert re.search(r"https://cairn\.example\.org/reset\?token=\S+", got.message.get_content())


def test_failing_reset_mail_does_not_break_the_request(settings, smtp, anon_client, make_user):
    port, box = smtp
    box.refuse_sender = True
    _use(settings, port)
    make_user("ann@example.org", name="Ann")
    r = anon_client.post("/api/auth/forgot", json={"email": "ann@example.org"})
    assert r.status_code == 202 and box.received == []


def test_inbox_email_round_uses_real_smtp(settings, smtp, monkeypatch):
    port, box = smtp
    _use(settings, port)
    one = mail.Mail("u1", "ada@example.org", "Cairn: 1 item needs you", "text", [], False)
    bad = mail.Mail("u2", "bob@example.org", "Cairn: 1 item needs you", "text", [], False)
    monkeypatch.setattr(mail, "collect", lambda db, now: [bad, one])
    real = mail._deliver

    def flaky(msg, s, timeout):
        if msg["To"] == "bob@example.org":
            raise OSError("boom")
        real(msg, s, timeout)

    monkeypatch.setattr(mail, "_deliver", flaky)
    assert mail.send_due(settings=settings) == 1  # one failure does not stop the others
    assert [r.rcpts for r in box.received] == [["ada@example.org"]]


# --------------------------------------------------------------------------- manage test-mail


def _run(*args: str):
    from cairn.manage import app

    return CliRunner().invoke(app, list(args))


def test_test_mail_command_success(settings, smtp):
    port, box = smtp
    _use(settings, port, user=LOGIN, password=PASSWORD)
    res = _run("test-mail", "me@example.org")
    assert res.exit_code == 0, res.output
    assert "Sent" in res.output and "password set" in res.output
    assert PASSWORD not in res.output
    (got,) = box.received
    assert got.rcpts == ["me@example.org"] and got.message["Subject"] == "Cairn test e-mail"
    assert "http://testserver" in got.message.get_content()


def test_test_mail_command_prints_the_smtp_error(settings, smtp):
    port, _box = smtp
    _use(settings, port, user=LOGIN, password=PASSWORD + "x")
    res = _run("test-mail", "me@example.org")
    assert res.exit_code == 1
    assert "Failed: Login failed (535 5.7.8 Authentication failed)" in res.output
    assert PASSWORD not in res.output


def test_test_mail_command_without_smtp(settings):
    set_settings(settings)
    res = _run("test-mail", "me@example.org")
    assert res.exit_code == 1 and "CAIRN_SMTP_HOST is empty" in res.output


def test_health_says_only_whether_mail_is_set_up(client, settings) -> None:
    """/api/health is public: it tells whether e-mail is set up and how it connects, never the
    host, login, sender or password, and a mail problem never makes the server unhealthy."""
    r = client.get("/api/health").json()
    assert r["status"] == "ok"
    assert r["smtp"] == {"configured": False, "security": None}
    assert "smtp" not in r["checks"]

    settings.smtp_host = "smtp-relay.example.org"
    settings.smtp_port = 587
    settings.smtp_user = "login@smtp.example.org"
    settings.smtp_password = "very-secret-key"
    settings.smtp_from = "not an address"  # a bad sender must not make health fail
    r = client.get("/api/health")
    body = r.text
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert r.json()["smtp"]["configured"] is True
    assert r.json()["smtp"]["security"]
    for leaked in ("smtp-relay.example.org", "login@smtp.example.org", "very-secret-key"):
        assert leaked not in body
