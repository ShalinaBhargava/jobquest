"""A private certificate authority, so the phone gets a real secure context.

Why this exists: a PWA only installs, and a service worker only registers, on a *secure
context* - HTTPS, or localhost. `http://192.168.x.x:8765` is neither, so on the phone
`navigator.serviceWorker` is simply undefined and the install prompt never appears. No
amount of manifest tuning changes that; it is a browser rule.

Rather than send your data through a tunnel to borrow someone else's certificate, this
mints a CA that never leaves the laptop and signs a certificate for your own LAN address.
You install the CA on the phone once, and the dashboard is genuinely HTTPS from then on.

Everything is generated with the `openssl` binary that ships with Git for Windows, so
there is no new Python dependency.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import subprocess
from pathlib import Path

from . import config

log = logging.getLogger("jobquest.tls")

CERT_DIR = config.DATA_DIR / "tls"
CA_KEY = CERT_DIR / "ca.key"
CA_CRT = CERT_DIR / "ca.crt"
SRV_KEY = CERT_DIR / "server.key"
SRV_CRT = CERT_DIR / "server.crt"          # leaf + CA, so the chain is complete
_STAMP = CERT_DIR / "issued_for.txt"

CA_DAYS = 3650
SRV_DAYS = 825                              # the longest a leaf may live and stay accepted


def openssl() -> str | None:
    """openssl from PATH, or the copy Git for Windows installs."""
    found = shutil.which("openssl")
    if found:
        return found
    for guess in (
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        r"C:\Program Files (x86)\Git\usr\bin\openssl.exe",
    ):
        if Path(guess).exists():
            return guess
    return None


_MINIMAL_CONF = """[req]
distinguished_name = req_dn
prompt = no

[req_dn]
CN = JobQuest
"""


def _conf() -> str:
    """A config file of our own.

    Unrelated software sets OPENSSL_CONF machine-wide - PostgreSQL's ODBC driver does it
    on this machine - and openssl 3 refuses to start if that path has since disappeared.
    Inheriting the ambient value makes certificate generation fail for reasons that have
    nothing to do with JobQuest, so it is replaced rather than trusted.
    """
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    path = CERT_DIR / "openssl.cnf"
    if not path.exists():
        path.write_text(_MINIMAL_CONF, encoding="utf-8")
    return str(path)


def _run(exe: str, *args: str) -> None:
    result = subprocess.run(
        [exe, *args], capture_output=True, text=True,
        env=dict(os.environ, OPENSSL_CONF=_conf()),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise RuntimeError(f"openssl {args[0]} failed:\n{result.stderr.strip()}")


def _san(hosts: list[str]) -> str:
    parts = []
    for h in hosts:
        try:
            ipaddress.ip_address(h)
            parts.append(f"IP:{h}")
        except ValueError:
            parts.append(f"DNS:{h}")
    return "subjectAltName=" + ",".join(parts)


def status(lan_ip: str | None = None) -> dict:
    """What the Setup page needs to explain the current state."""
    issued_for = _STAMP.read_text(encoding="utf-8").split(",") if _STAMP.exists() else []
    return {
        "enabled": bool(config.get("server.https", False)),
        "openssl": openssl() is not None,
        "have_cert": SRV_CRT.exists() and SRV_KEY.exists(),
        "ca_path": str(CA_CRT),
        "issued_for": issued_for,
        # A certificate is only valid for the addresses baked into it, and a DHCP lease
        # change silently invalidates it - so surface that rather than let TLS just fail.
        "stale": bool(lan_ip and issued_for and lan_ip not in issued_for),
    }


def ensure(hosts: list[str], force: bool = False) -> tuple[Path, Path]:
    """Return (certificate, key), generating them if missing or if `hosts` changed."""
    exe = openssl()
    if not exe:
        raise RuntimeError(
            "openssl was not found. It ships with Git for Windows; install that, or set "
            "server.https back to false."
        )

    CERT_DIR.mkdir(parents=True, exist_ok=True)
    wanted = ",".join(hosts)
    current = _STAMP.read_text(encoding="utf-8") if _STAMP.exists() else ""
    if not force and SRV_CRT.exists() and SRV_KEY.exists() and current == wanted:
        return SRV_CRT, SRV_KEY

    if not (CA_KEY.exists() and CA_CRT.exists()):
        log.info("Creating the JobQuest local certificate authority")
        _run(exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", str(CA_KEY), "-out", str(CA_CRT), "-days", str(CA_DAYS),
             "-subj", "/CN=JobQuest Local CA/O=JobQuest",
             "-addext", "basicConstraints=critical,CA:TRUE",
             "-addext", "keyUsage=critical,keyCertSign,cRLSign")

    log.info("Issuing a certificate for %s", wanted)
    csr = CERT_DIR / "server.csr"
    leaf = CERT_DIR / "leaf.crt"
    _run(exe, "req", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(SRV_KEY), "-out", str(csr),
         "-subj", "/CN=JobQuest/O=JobQuest")
    _run(exe, "x509", "-req", "-in", str(csr),
         "-CA", str(CA_CRT), "-CAkey", str(CA_KEY), "-CAcreateserial",
         "-out", str(leaf), "-days", str(SRV_DAYS),
         "-extfile", _ext_file(hosts), "-extensions", "v3_req")

    # Serve leaf + CA together; some clients will not build the chain themselves.
    SRV_CRT.write_bytes(leaf.read_bytes() + CA_CRT.read_bytes())
    for tmp in (csr, leaf):
        tmp.unlink(missing_ok=True)
    _STAMP.write_text(wanted, encoding="utf-8")
    return SRV_CRT, SRV_KEY


def _ext_file(hosts: list[str]) -> str:
    path = CERT_DIR / "ext.cnf"
    path.write_text(
        "[v3_req]\n"
        "basicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"{_san(hosts)}\n",
        encoding="utf-8",
    )
    return str(path)
