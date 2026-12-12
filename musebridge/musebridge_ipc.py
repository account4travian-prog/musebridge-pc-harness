"""Local IPC endpoint that lets a program on this PC ask the running
MuseBridge app to queue a request to Muse.

Modeled directly on musebridge/activation.py: a QLocalServer restricted to
the current Windows user, a bounded single message per connection, no
replay, and no listener on any network interface. It differs from the
activation endpoint only in payload: instead of the single word "show", a
connection carries one JSON request defined in musebridge/musebridge_protocol.py
and receives one JSON response.

Safety properties, by construction:
- Only processes running as the same Windows user can connect
  (QLocalServer UserAccessOption), same as the activation endpoint.
- The request is admitted through the app's own RequestQueue, so every
  existing guard still applies: dedicated conversation only (never main),
  archived conversations refused by the handler, Stop Work / pause holds
  the queue before anything is sent (Worker.queue_send_guard), and an
  uncertain send outcome holds the queue instead of replaying.
- Nothing here touches pairing, credentials, or the gadget transport.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .musebridge_protocol import MAX_REQUEST_BYTES, encode_response, handle_request, server_name

CLIENT_TIMEOUT_MS = 5000


def install_musebridge_ipc(window, directory, *, catalog, queue):
    """Listen for Atlas CLI requests and admit them to the request queue.

    `window` is the MuseBridge main window (QObject parent / event thread).
    `catalog` and `queue` are window.worker.catalog and window.worker.queue.
    Returns the server; keep it referenced for the app's lifetime, e.g.
    `window.musebridge_server = install_musebridge_ipc(...)`.
    """
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    name = server_name(directory)
    if not server.listen(name):
        message = server.errorString()
        server.close()
        server.deleteLater()
        raise OSError("Could not install MuseBridge CLI IPC listener: " + message)
    server._cli_clients = set()

    def accept_connections():
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            if socket is None:
                continue
            socket.setReadBufferSize(MAX_REQUEST_BYTES + 1)
            server._cli_clients.add(socket)
            state = {"buffer": bytearray(), "done": False}
            timer = QTimer(socket)
            timer.setSingleShot(True)
            timer.setInterval(CLIENT_TIMEOUT_MS)

            def finish(st=state, client=socket, local_timer=timer):
                if st["done"]:
                    return
                st["done"] = True
                try:
                    local_timer.stop()
                except RuntimeError:
                    pass
                response = handle_request(bytes(st["buffer"]),
                                          catalog=catalog, queue=queue)
                try:
                    client.write(encode_response(response))
                    client.flush()
                    client.disconnectFromServer()
                except RuntimeError:
                    pass
                server._cli_clients.discard(client)
                try:
                    client.deleteLater()
                except RuntimeError:
                    pass

            def reject_slow(st=state, client=socket):
                if not st["done"]:
                    finish()

            def collect(st=state, client=socket):
                if st["done"]:
                    return
                try:
                    allowed = MAX_REQUEST_BYTES + 1 - len(st["buffer"])
                    chunk = bytes(client.read(min(allowed, client.bytesAvailable())))
                except RuntimeError:
                    st["done"] = True
                    return
                st["buffer"].extend(chunk)
                if len(st["buffer"]) > MAX_REQUEST_BYTES:
                    finish()
                elif b"\n" in st["buffer"]:
                    finish()

            socket.readyRead.connect(collect)
            socket.disconnected.connect(lambda st=state, c=socket: finish() if not st["done"] and st["buffer"] else None)
            timer.timeout.connect(reject_slow)
            timer.start()
            collect()

    server.newConnection.connect(accept_connections)
    return server
