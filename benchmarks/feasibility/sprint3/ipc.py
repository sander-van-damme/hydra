"""Mesh plugin v3 local IPC. Upstream owns peer and QUIC transport."""
import os
from pathlib import Path
import socket
import struct
import tempfile
import uuid

LIMIT = 128 * 1024
LENGTH = struct.Struct("<I")


def read_exact(connection, size):
    parts = bytearray()
    while len(parts) < size:
        part = connection.recv(size - len(parts))
        if not part:
            raise EOFError("IPC closed")
        parts.extend(part)
    return bytes(parts)


def receive(connection):
    size = LENGTH.unpack(read_exact(connection, LENGTH.size))[0]
    if size > LIMIT:
        raise ValueError("Frame exceeds lab limit")
    return read_exact(connection, size)


def send(connection, payload):
    if len(payload) > LIMIT:
        raise ValueError("Frame exceeds lab limit")
    connection.sendall(LENGTH.pack(len(payload)) + payload)


class Pipe:
    def __init__(self, handle):
        self.handle = handle

    def recv(self, size):
        import pywintypes
        import win32file
        operation = overlapped()
        buffer = win32file.AllocateReadBuffer(size)
        try:
            win32file.ReadFile(self.handle, buffer, operation)
            actual = win32file.GetOverlappedResult(self.handle, operation, True)
            return bytes(buffer[:actual])
        except pywintypes.error as exc:
            if exc.winerror in (109, 232):
                return b""
            raise OSError("Named pipe read failed") from exc
        finally:
            operation.hEvent.Close()

    def sendall(self, data):
        import win32file
        operation = overlapped()
        try:
            win32file.WriteFile(self.handle, data, operation)
            if win32file.GetOverlappedResult(self.handle, operation, True) != len(data):
                raise OSError("Incomplete named pipe write")
        finally:
            operation.hEvent.Close()

    def close(self):
        self.handle.Close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def overlapped():
    import pywintypes
    import win32event
    operation = pywintypes.OVERLAPPED()
    operation.hEvent = win32event.CreateEvent(None, True, False, None)
    return operation


def connect(endpoint, kind):
    if kind == "unix":
        connection = socket.socket(socket.AF_UNIX)
        try:
            connection.settimeout(20)
            connection.connect(endpoint)
        except OSError:
            connection.close()
            raise
        return connection
    if kind == "pipe" and os.name == "nt":
        import win32file
        import win32pipe
        win32pipe.WaitNamedPipe(endpoint, 10000)
        return Pipe(win32file.CreateFile(endpoint, 0xC0000000, 0, None, 3,
                                        win32file.FILE_FLAG_OVERLAPPED, None))
    raise ValueError("Unsupported local IPC kind")


def listen(directory):
    if os.name == "nt":
        import pywintypes
        import win32file
        import win32pipe
        endpoint = rf"\\.\pipe\hydra-lab-{uuid.uuid4().hex}"
        handle = win32pipe.CreateNamedPipe(endpoint, 3 | win32file.FILE_FLAG_OVERLAPPED,
                                           0, 1, LIMIT, LIMIT, 10000, None)

        def accept():
            operation = overlapped()
            try:
                try:
                    result = win32pipe.ConnectNamedPipe(handle, operation)
                    if result == 997:
                        win32file.GetOverlappedResult(handle, operation, True)
                except pywintypes.error as exc:
                    if exc.winerror == 997:
                        win32file.GetOverlappedResult(handle, operation, True)
                    elif exc.winerror != 535:
                        raise
                return Pipe(handle)
            except BaseException:
                handle.Close()
                raise
            finally:
                operation.hEvent.Close()
        return endpoint, accept

    endpoint = str(Path(directory) / f"s-{uuid.uuid4().hex[:12]}")
    sandbox = None
    if len(os.fsencode(endpoint)) >= 100:
        sandbox = tempfile.TemporaryDirectory(prefix="hydra-ipc-")
        endpoint = str(Path(sandbox.name) / "stream")
    listener = socket.socket(socket.AF_UNIX)
    listener.settimeout(10)
    listener.bind(endpoint)
    os.chmod(endpoint, 0o600)
    listener.listen(1)

    def accept():
        try:
            stream, _ = listener.accept()
            stream.settimeout(20)
            return stream
        finally:
            listener.close()
            Path(endpoint).unlink(missing_ok=True)
            if sandbox:
                sandbox.cleanup()
    return endpoint, accept
