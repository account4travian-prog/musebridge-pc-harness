"""Copyable stdlib-only Windows client for an owner-granted MuseBridge inbox.

The inbox keyword is required because the shared pipe serves multiple inboxes.
The CLI reads its secret only from MUSEBRIDGE_INBOX_SECRET.
"""

import argparse
import base64
import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
import sys
import time


CANCEL_GRACE_MS = 50
MAX_STDIN_TEXT_BYTES = 60000
_UTF8_BOM = b'\xef\xbb\xbf'


def _read_stdin_text():
    """Read at most MAX_STDIN_TEXT_BYTES of UTF-8 content from stdin.

    An optional leading UTF-8 BOM is stripped and does not count toward
    the limit. The read itself is bounded. Oversized input and invalid
    UTF-8 raise ValueError/UnicodeError, which main() maps to the generic
    CLI error; the input is never echoed.
    """
    limit = MAX_STDIN_TEXT_BYTES + len(_UTF8_BOM) + 1
    buffer = getattr(sys.stdin, 'buffer', None)
    if buffer is not None:
        raw = buffer.read(limit)
    else:
        data = sys.stdin.read(limit)
        raw = data.encode('utf-8') if isinstance(data, str) else bytes(data or b'')
    if raw is None:
        raw = b''
    if raw.startswith(_UTF8_BOM):
        raw = raw[len(_UTF8_BOM):]
    if len(raw) > MAX_STDIN_TEXT_BYTES:
        raise ValueError('Standard input exceeds the maximum size.')
    return raw.decode('utf-8')


class InboxUnavailable(Exception):
    """The pipe could not complete the exchange within the allotted time."""


def _exchange(pipe_name, request, timeout):
    if (os.name != 'nt' or not isinstance(pipe_name, str)
            or not pipe_name.startswith('MuseBridge-inbox-')
            or any(char not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-'
                   for char in pipe_name)
            or not isinstance(timeout, (float, int)) or not math.isfinite(timeout) or timeout <= 0):
        raise InboxUnavailable('The local inbox is unavailable.')
    deadline = time.monotonic() + timeout
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)

    class Overlapped(ctypes.Structure):
        _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                    ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD),
                    ('hEvent', wintypes.HANDLE)]

    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    kernel.WaitNamedPipeW.restype = wintypes.BOOL
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(Overlapped)]
    kernel.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(Overlapped),
                                         ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
    for name in ('ReadFile', 'WriteFile'):
        function = getattr(kernel, name)
        function.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                             ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(Overlapped)]
        function.restype = wintypes.BOOL

    def remaining_ms():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InboxUnavailable('The local inbox timed out.')
        return max(1, min(0xfffffffe, int(remaining * 1000)))

    path = '\\\\.\\pipe\\' + pipe_name
    invalid = wintypes.HANDLE(-1).value
    handle = invalid
    try:
        while True:
            remaining_ms()
            handle = kernel.CreateFileW(path, 0xc0000000, 0, None, 3, 0x40000000, None)
            if handle != invalid:
                break
            if ctypes.get_last_error() != 231:  # ERROR_PIPE_BUSY
                raise InboxUnavailable('The local inbox is unavailable.')
            kernel.WaitNamedPipeW(path, min(50, remaining_ms()))
            # WaitNamedPipe can report busy immediately. Bound CPU and retries.
            time.sleep(min(.005, max(0, deadline - time.monotonic())))

        def transfer(function, buffer, length):
            nonlocal handle
            overlap = Overlapped()
            overlap.hEvent = kernel.CreateEventW(None, True, False, None)
            if not overlap.hEvent:
                raise InboxUnavailable('The local inbox is unavailable.')
            transferred = wintypes.DWORD()
            try:
                wait_ms = remaining_ms()
                success = function(handle, buffer, length, ctypes.byref(transferred), ctypes.byref(overlap))
                if not success:
                    if ctypes.get_last_error() != 997:  # ERROR_IO_PENDING
                        raise InboxUnavailable('The local inbox connection closed.')
                    if kernel.WaitForSingleObject(overlap.hEvent, wait_ms) != 0:
                        kernel.CancelIoEx(handle, ctypes.byref(overlap))
                        cancel_ms = min(0xfffffffe, max(0, int((deadline - time.monotonic()) * 1000))
                                        + CANCEL_GRACE_MS)
                        if kernel.WaitForSingleObject(overlap.hEvent, cancel_ms) == 0:
                            kernel.GetOverlappedResult(handle, ctypes.byref(overlap),
                                                       ctypes.byref(transferred), False)
                        # Keep buffer and OVERLAPPED alive until the pipe is closed,
                        # even when cancellation never signals its event.
                        kernel.CloseHandle(handle)
                        handle = invalid
                        raise InboxUnavailable('The local inbox timed out.')
                    if not kernel.GetOverlappedResult(handle, ctypes.byref(overlap),
                                                       ctypes.byref(transferred), False):
                        raise InboxUnavailable('The local inbox connection closed.')
                return transferred.value
            finally:
                kernel.CloseHandle(overlap.hEvent)

        payload = json.dumps(request, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'
        offset = 0
        while offset < len(payload):
            buffer = ctypes.create_string_buffer(payload[offset:])
            count = transfer(kernel.WriteFile, buffer, len(payload) - offset)
            if count == 0:
                raise InboxUnavailable('The local inbox connection closed.')
            offset += count
        reply = bytearray()
        while len(reply) <= 65536:
            buffer = ctypes.create_string_buffer(4096)
            count = transfer(kernel.ReadFile, buffer, 4096)
            if count == 0:
                break
            reply.extend(buffer.raw[:count])
            if b'\n' in reply:
                value = json.loads(bytes(reply).decode('utf-8'))
                if isinstance(value, dict):
                    return value
                break
        raise InboxUnavailable('The local inbox reply was invalid.')
    except (OSError, ValueError, UnicodeError):
        raise InboxUnavailable('The local inbox exchange failed.') from None
    finally:
        if handle != invalid:
            kernel.CloseHandle(handle)


def submit(pipe_name, secret, key, text, image_bytes=None, image_mime=None, timeout=5.0, *, inbox):
    """Queue one request; retries with the same key return the original id."""
    request = {'v': 1, 'op': 'submit', 'inbox': inbox, 'secret': secret, 'key': key, 'text': text}
    if image_bytes is not None:
        request['image'] = {'mime': image_mime,
                            'base64': base64.b64encode(image_bytes).decode('ascii')}
    return _exchange(pipe_name, request, timeout)


def status(pipe_name, secret, request_id, timeout=5.0, *, inbox):
    """Read only the queue state of a request created by this inbox."""
    return _exchange(pipe_name, {'v': 1, 'op': 'status', 'inbox': inbox,
                                'secret': secret, 'id': request_id}, timeout)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    operations = parser.add_subparsers(dest='op', required=True)
    for op in ('submit', 'status'):
        sub = operations.add_parser(op)
        sub.add_argument('--pipe', required=True)
        sub.add_argument('--inbox', required=True)
        sub.add_argument('--timeout', type=float, default=5.0)
        if op == 'submit':
            sub.add_argument('--key', required=True)
            sub.add_argument('--text-file', required=True,
                             help="Path to a UTF-8 text file, or '-' to read UTF-8 text from standard input (at most 60000 bytes, optional BOM)")
            sub.add_argument('--image')
            sub.add_argument('--image-mime')
        else:
            sub.add_argument('--id', required=True)
    args = parser.parse_args(argv)
    secret = os.environ.get('MUSEBRIDGE_INBOX_SECRET')
    if not secret:
        parser.exit(2, 'Set MUSEBRIDGE_INBOX_SECRET before using the local inbox.\n')
    try:
        if args.op == 'submit':
            image = Path(args.image).read_bytes() if args.image else None
            mime = args.image_mime
            if image is not None and mime is None:
                mime = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
                        '.gif': 'image/gif', '.webp': 'image/webp'}.get(Path(args.image).suffix.lower())
            if args.text_file == '-':
                text = _read_stdin_text()
            else:
                text = Path(args.text_file).read_text(encoding='utf-8')
            reply = submit(args.pipe, secret, args.key, text,
                           image, mime, args.timeout, inbox=args.inbox)
        else:
            reply = status(args.pipe, secret, args.id, args.timeout, inbox=args.inbox)
    except (InboxUnavailable, OSError, UnicodeError, ValueError):
        parser.exit(1, 'The local inbox request could not be completed.\n')
    print(json.dumps(reply, ensure_ascii=True))
    return 0 if reply.get('ok') else 1


if __name__ == '__main__':
    raise SystemExit(main())
