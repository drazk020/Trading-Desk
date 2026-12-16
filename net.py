"""
HTTPS setup that trusts the operating system's certificate store.

Python normally trusts only its own bundled certificate list (certifi). Antivirus
HTTPS scanning (Norton, Avast, Kaspersky...) and corporate proxies re-sign traffic with
a root certificate that only the OS store knows about, so every request fails with
"certificate verify failed: unable to get local issuer certificate". This module makes
the app trust the OS store, the same way a browser does.
"""
from __future__ import annotations

import os
import ssl
import sys
import tempfile
from functools import lru_cache

import certifi


def setup() -> None:
    """Make requests/urllib use the OS trust store. Safe to call more than once."""
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass  # fall back to certifi; works everywhere without HTTPS interception


@lru_cache(maxsize=1)
def ca_bundle() -> str:
    """Path to a PEM bundle for clients that don't use Python's ssl (curl_cffi).

    On Windows: certifi plus the Windows ROOT/CA stores. Elsewhere: certifi.
    """
    if sys.platform != "win32":
        return certifi.where()
    pems = [open(certifi.where(), encoding="ascii").read()]
    for store in ("ROOT", "CA"):
        try:
            for cert, encoding, _trust in ssl.enum_certificates(store):
                if encoding == "x509_asn":
                    pems.append(ssl.DER_cert_to_PEM_cert(cert))
        except OSError:
            continue
    path = os.path.join(tempfile.gettempdir(), "quant-terminal-ca-bundle.pem")
    with open(path, "w", encoding="ascii") as f:
        f.write("\n".join(pems))
    return path
