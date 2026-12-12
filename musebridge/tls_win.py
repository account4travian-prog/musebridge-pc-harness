"""Windows certificate-store verification and TLS context initialization for musegadget."""
from __future__ import annotations

import ssl
import sys


def configure_windows_tls() -> ssl.SSLContext | None:
    """Populate musegadget.tls._context using the Windows ROOT certificate store."""
    if sys.platform != 'win32':
        return None
    from musegadget import tls

    with tls._context_lock:
        if tls._context is not None:
            return tls._context
        certs = [der for der, enc, _trust in ssl.enum_certificates('ROOT') if enc == 'x509_asn']
        if not certs:
            raise tls.TrustStoreError("musegadget won't connect: Windows ROOT certificate store is empty.")
        distrusted = sorted({name for der in certs if (name := tls.distrusted_name(der))})
        retired = getattr(tls, '_RETIRED_NAMES', ())
        compromised = [name for name in distrusted if name not in retired]
        if compromised:
            raise tls.TrustStoreError(
                f"musegadget won't connect: Windows trust store still trusts {', '.join(compromised)}."
            )
        ctx = ssl.create_default_context()
        tls._context = ctx
        return ctx
