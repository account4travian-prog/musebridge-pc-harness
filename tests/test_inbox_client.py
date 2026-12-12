import importlib.util
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import weakref

import pytest

from musebridge import inbox_client


def test_copyable_client_imports_without_qt_or_musebridge(monkeypatch):
    monkeypatch.setitem(sys.modules, 'PySide6', None)
    monkeypatch.setitem(sys.modules, 'musebridge', None)
    path = Path(inbox_client.__file__)
    spec = importlib.util.spec_from_file_location('copied_inbox_client', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.submit) and callable(module.status)


def test_cli_reads_secret_only_from_environment(tmp_path, monkeypatch, capsys):
    text = tmp_path / 'text.txt'
    text.write_text('work', encoding='ascii')
    secret = 'private-test-secret'
    monkeypatch.setenv('MUSEBRIDGE_INBOX_SECRET', secret)
    captured = []

    def exchange(pipe, request, timeout):
        captured.append(request)
        return {'ok': True, 'id': 'request', 'state': 'pending'}

    monkeypatch.setattr(inbox_client, '_exchange', exchange)
    args = ['submit', '--pipe', 'MuseBridge-inbox-test', '--inbox', 'Cards',
            '--key', 'key', '--text-file', str(text)]
    assert inbox_client.main(args) == 0
    assert captured[0]['secret'] == secret
    output = capsys.readouterr()
    assert secret not in output.out + output.err
    with pytest.raises(SystemExit) as error:
        inbox_client.main(args + ['--secret'])
    assert error.value.code == 2
    capsys.readouterr()


def test_cli_missing_environment_refuses(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('MUSEBRIDGE_INBOX_SECRET', raising=False)
    with pytest.raises(SystemExit) as error:
        inbox_client.main(['status', '--pipe', 'MuseBridge-inbox-test', '--inbox', 'Cards', '--id', 'id'])
    assert error.value.code == 2
    assert 'MUSEBRIDGE_INBOX_SECRET' in capsys.readouterr().err


def test_client_wire_includes_inbox_image_and_status(monkeypatch):
    frames = []
    monkeypatch.setattr(inbox_client, '_exchange', lambda pipe, request, timeout: frames.append(request) or {'ok': True})
    inbox_client.submit('pipe', 'private-test-secret', 'key', 'work', b'bytes', 'image/png', inbox='Cards')
    inbox_client.status('pipe', 'private-test-secret', 'id', inbox='Cards')
    assert frames[0]['image'] == {'mime': 'image/png', 'base64': 'Ynl0ZXM='}
    assert frames[0]['inbox'] == frames[1]['inbox'] == 'Cards'
    assert frames[1]['op'] == 'status' and 'text' not in frames[1]


def test_busy_pipe_retries_stay_within_total_timeout(monkeypatch):
    clock = [0.0]
    attempts = []
    waits = []

    class Function:
        def __init__(self, callback=lambda *args: 1):
            self.callback = callback

        def __call__(self, *args):
            return self.callback(*args)

    def busy(*args):
        attempts.append(clock[0])
        inbox_client.ctypes.set_last_error(231)
        return inbox_client.wintypes.HANDLE(-1).value

    def wait(path, milliseconds):
        waits.append(milliseconds)
        clock[0] += milliseconds / 1000
        return 0

    kernel = SimpleNamespace(**{name: Function() for name in (
        'CreateEventW', 'CloseHandle', 'WaitForSingleObject', 'CancelIoEx',
        'GetOverlappedResult', 'ReadFile', 'WriteFile')})
    kernel.CreateFileW = Function(busy)
    kernel.WaitNamedPipeW = Function(wait)
    monkeypatch.setattr(inbox_client.ctypes, 'WinDLL', lambda *args, **kwargs: kernel)
    monkeypatch.setattr(inbox_client.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(inbox_client.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    with pytest.raises(inbox_client.InboxUnavailable):
        inbox_client.submit('MuseBridge-inbox-test', 'private-test-secret', 'key', 'work',
                            timeout=.12, inbox='Cards')
    assert 1 < len(attempts) < 10
    assert all(0 < value <= 50 for value in waits)
    assert .12 <= clock[0] < .122


def test_client_refuses_remote_or_malformed_pipe_names():
    with pytest.raises(inbox_client.InboxUnavailable):
        inbox_client.status('\\\\other-host\\pipe\\inbox', 'private-test-secret', 'id', inbox='Cards')


@pytest.mark.parametrize('phase', ['read', 'write'])
@pytest.mark.parametrize('cancel_completes', [False, True])
def test_timed_out_io_bounds_cancellation_and_keeps_buffers_until_close(monkeypatch, phase, cancel_completes):
    clock = [0.0]
    waits = []
    closed = []
    pending_refs = []
    completions = []
    cancelled = []
    events = []
    pipe_handle = 101

    class Function:
        def __init__(self, callback):
            self.callback = callback

        def __call__(self, *args):
            return self.callback(*args)

    def transfer(kind, handle, buffer, length, transferred, overlap):
        assert handle == pipe_handle
        if kind != phase:
            transferred._obj.value = length
            return 1
        pending_refs.extend([weakref.ref(buffer), weakref.ref(overlap._obj)])
        inbox_client.ctypes.set_last_error(997)
        return 0

    def event(*_args):
        value = 200 + len(events)
        events.append(value)
        return value

    def wait(handle, milliseconds):
        assert handle in events and milliseconds != 0xffffffff
        waits.append(milliseconds)
        if cancelled and cancel_completes:
            return 0
        clock[0] += milliseconds / 1000
        return 258

    def result(handle, overlap, transferred, wait):
        assert wait is False, 'Cancellation must never use a blocking result wait'
        completions.append(handle)
        return 0

    def close(handle):
        if handle == pipe_handle:
            assert pending_refs and all(reference() is not None for reference in pending_refs)
        closed.append(handle)
        return 1

    kernel = SimpleNamespace(
        CreateFileW=Function(lambda *_: pipe_handle), WaitNamedPipeW=Function(lambda *_: 1),
        CreateEventW=Function(event), CloseHandle=Function(close), WaitForSingleObject=Function(wait),
        CancelIoEx=Function(lambda handle, overlap: cancelled.append(handle) or 1),
        GetOverlappedResult=Function(result),
        ReadFile=Function(lambda *args: transfer('read', *args)),
        WriteFile=Function(lambda *args: transfer('write', *args)))
    monkeypatch.setattr(inbox_client.ctypes, 'WinDLL', lambda *_args, **_kwargs: kernel)
    monkeypatch.setattr(inbox_client.time, 'monotonic', lambda: clock[0])
    with pytest.raises(inbox_client.InboxUnavailable, match='timed out'):
        inbox_client.submit('MuseBridge-inbox-test', 'private-test-secret', 'key', 'work',
                            timeout=.12, inbox='Cards')
    assert len(waits) == 2 and 0 < waits[1] <= 51
    assert .119 <= clock[0] <= .172
    assert cancelled == [pipe_handle]
    assert completions == ([pipe_handle] if cancel_completes else [])
    assert closed.count(pipe_handle) == 1
    assert closed.index(pipe_handle) < closed.index(events[-1])
    assert all(closed.count(handle) == 1 for handle in events)


class _RecordingBuffer:
    def __init__(self, data):
        self._bio = io.BytesIO(data)
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        return self._bio.read(size)


class _FakeStdin:
    def __init__(self, data):
        self.buffer = _RecordingBuffer(data)


class _ExplodingStdin:
    @property
    def buffer(self):
        raise AssertionError('stdin must not be read')

    def read(self, *args):
        raise AssertionError('stdin must not be read')


_SUBMIT = ['submit', '--pipe', 'MuseBridge-inbox-test', '--inbox', 'Cards', '--key', 'key']
_GENERIC = 'The local inbox request could not be completed.'


def _mock_pipe(monkeypatch):
    captured = []
    monkeypatch.setenv('MUSEBRIDGE_INBOX_SECRET', 'private-test-secret')
    monkeypatch.setattr(inbox_client, '_exchange', lambda pipe, request, timeout: captured.append(request) or {'ok': True, 'id': 'r', 'state': 'pending'})
    return captured


def test_cli_submit_reads_unicode_from_stdin_preserving_newlines(monkeypatch, capsys):
    captured = _mock_pipe(monkeypatch)
    text = 'héllo — ünïcode\nsecond line ✓\n'
    monkeypatch.setattr(sys, 'stdin', _FakeStdin(text.encode('utf-8')))
    assert inbox_client.main(_SUBMIT + ['--text-file', '-']) == 0
    assert captured[0]['text'] == text
    assert 'private-test-secret' not in capsys.readouterr().out


def test_cli_submit_stdin_strips_utf8_bom(monkeypatch):
    captured = _mock_pipe(monkeypatch)
    monkeypatch.setattr(sys, 'stdin', _FakeStdin(b'\xef\xbb\xbf' + 'bödy ✓'.encode('utf-8')))
    assert inbox_client.main(_SUBMIT + ['--text-file', '-']) == 0
    assert captured[0]['text'] == 'bödy ✓'


def test_cli_submit_stdin_accepts_exactly_60000_bytes(monkeypatch):
    captured = _mock_pipe(monkeypatch)
    text = 'é' * 30000
    assert len(text.encode('utf-8')) == 60000
    monkeypatch.setattr(sys, 'stdin', _FakeStdin(text.encode('utf-8')))
    assert inbox_client.main(_SUBMIT + ['--text-file', '-']) == 0
    assert captured[0]['text'] == text
    captured.clear()
    monkeypatch.setattr(sys, 'stdin', _FakeStdin(b'\xef\xbb\xbf' + b'a' * 60000))
    assert inbox_client.main(_SUBMIT + ['--text-file', '-']) == 0
    assert captured[0]['text'] == 'a' * 60000


def test_cli_submit_stdin_rejects_oversized_with_bounded_read_and_no_pipe_call(monkeypatch, capsys):
    captured = _mock_pipe(monkeypatch)
    fake = _FakeStdin(b'a' * 70000)
    monkeypatch.setattr(sys, 'stdin', fake)
    with pytest.raises(SystemExit) as error:
        inbox_client.main(_SUBMIT + ['--text-file', '-'])
    assert error.value.code == 1
    assert captured == []
    out = capsys.readouterr()
    assert _GENERIC in out.err and 'a' * 100 not in out.out + out.err
    assert 'private-test-secret' not in out.out + out.err
    assert fake.buffer.read_sizes and all(0 < size <= 60004 for size in fake.buffer.read_sizes)


def test_cli_submit_stdin_rejects_invalid_utf8_without_pipe_call(monkeypatch, capsys):
    captured = _mock_pipe(monkeypatch)
    monkeypatch.setattr(sys, 'stdin', _FakeStdin(b'valid \xff\xfe invalid'))
    with pytest.raises(SystemExit) as error:
        inbox_client.main(_SUBMIT + ['--text-file', '-'])
    assert error.value.code == 1
    assert captured == []
    out = capsys.readouterr()
    assert _GENERIC in out.err and 'private-test-secret' not in out.out + out.err


def test_cli_submit_file_behavior_unchanged(tmp_path, monkeypatch):
    captured = _mock_pipe(monkeypatch)
    path = tmp_path / 'question.txt'
    text = 'file ünïcode\nkept as-is'
    path.write_text(text, encoding='utf-8')
    monkeypatch.setattr(sys, 'stdin', _ExplodingStdin())
    assert inbox_client.main(_SUBMIT + ['--text-file', str(path)]) == 0
    assert captured[0]['text'] == text


def test_cli_status_does_not_read_stdin(monkeypatch):
    captured = _mock_pipe(monkeypatch)
    monkeypatch.setattr(sys, 'stdin', _ExplodingStdin())
    assert inbox_client.main(['status', '--pipe', 'MuseBridge-inbox-test', '--inbox', 'Cards', '--id', 'id']) == 0
    assert captured[0]['op'] == 'status'
