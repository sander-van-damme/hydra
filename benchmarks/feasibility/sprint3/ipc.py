"""Mesh plugin v3 local IPC. Upstream owns peer and QUIC transport."""
import os
from pathlib import Path
import socket
import struct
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
        try:
            return win32file.ReadFile(self.handle, size)[1]
        except pywintypes.error as exc:
            if exc.winerror in (109, 232):
                return b""
            raise OSError("Named pipe read failed") from exc

    def sendall(self, data):
        import win32file
        win32file.WriteFile(self.handle, data)

    def close(self):
        self.handle.Close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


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
        return Pipe(win32file.CreateFile(endpoint, 0xC0000000, 0, None, 3, 0, None))
    raise ValueError("Unsupported local IPC kind")


def listen(directory):
    if os.name == "nt":
        import pywintypes
        import win32pipe
        endpoint = rf"\\.\pipe\hydra-lab-{uuid.uuid4().hex}"
        handle = win32pipe.CreateNamedPipe(endpoint, 3, 0, 1, LIMIT, LIMIT, 10000, None)

        def accept():
            try:
                win32pipe.ConnectNamedPipe(handle, None)
            except pywintypes.error as exc:
                if exc.winerror != 535:
                    handle.Close()
                    raise
            return Pipe(handle)
        return endpoint, accept

    endpoint = str(Path(directory) / f"s-{uuid.uuid4().hex[:12]}")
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
    return endpoint, accept
