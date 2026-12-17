"""An OpenSSH sftp-server on a socket pair, recording publications and failing on demand."""

from __future__ import annotations

import socket

from paramiko import SFTPClient


class RecordingStick(SFTPClient):
    fail_on: str | None = None
    published: list[str]

    def posix_rename(self, oldpath: str | bytes, newpath: str | bytes) -> None:
        if newpath == self.fail_on:
            raise OSError("connection lost")
        super().posix_rename(oldpath, newpath)
        self.published.append(str(newpath))


class Socket(socket.socket):
    def get_name(self) -> str:
        return "sftp test"
