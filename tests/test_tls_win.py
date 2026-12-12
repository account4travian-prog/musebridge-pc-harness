import ssl
import sys

import pytest
from musegadget import tls

from musebridge.tls_win import configure_windows_tls


def test_configure_windows_tls_populates_client_context():
    if sys.platform != 'win32':
        pytest.skip('Windows-only test')
    with tls._context_lock:
        previous = tls._context
        tls._context = None
    try:
        ctx = configure_windows_tls()
        assert isinstance(ctx, ssl.SSLContext)
        assert tls.client_context() is ctx
    finally:
        with tls._context_lock:
            tls._context = previous


def test_configure_windows_tls_rejects_compromised_root(monkeypatch):
    if sys.platform != 'win32':
        pytest.skip('Windows-only test')
    with tls._context_lock:
        previous = tls._context
        tls._context = None
    try:
        monkeypatch.setattr(ssl, 'enum_certificates', lambda store: [(b'fake-der', 'x509_asn', True)])
        monkeypatch.setattr(tls, 'distrusted_name', lambda der: 'CompromisedTestCA')
        with pytest.raises(tls.TrustStoreError):
            configure_windows_tls()
    finally:
        with tls._context_lock:
            tls._context = previous
