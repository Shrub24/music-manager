"""Shared fixtures for the USB delivery tests."""

from __future__ import annotations

import os
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from paramiko import Channel, SFTPClient
from stick import RecordingStick, Socket

from music_manager.usb import sftp as ssh_delivery


@pytest.fixture
def raw_stick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[RecordingStick, Path]]:
    """A real sftp-server serving ``root``, with remote shell commands run locally."""

    def local_command(_: SFTPClient, command: str, stdin: bytes) -> str:
        return subprocess.run(
            ["sh", "-c", command], input=stdin, capture_output=True, check=True
        ).stdout.decode()

    monkeypatch.setattr(ssh_delivery, "_remote_command", local_command)
    server_binary = os.environ.get("SFTP_SERVER")
    assert server_binary, "SFTP_SERVER must name OpenSSH's sftp-server (set by the dev shell)"
    root = tmp_path / "stick"
    root.mkdir()
    peer, server = socket.socketpair()
    with (
        Socket(fileno=peer.detach()) as client,
        server,
        subprocess.Popen(
            [server_binary, "-d", str(root)], stdin=server.fileno(), stdout=server.fileno()
        ) as proc,
    ):
        server.close()
        # paramiko only needs send/recv/close from its transport, which a socket provides.
        with RecordingStick(cast(Channel, client)) as sftp:
            sftp.published = []
            yield sftp, root
        client.close()
        assert proc.wait(timeout=5) == 0
