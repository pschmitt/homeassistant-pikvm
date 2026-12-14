"""SSH helper for PiKVM system-level features (LEDs, OLED, updates, clients, shutdown)."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from dataclasses import dataclass

import asyncssh

from .const import DEFAULT_SSH_TIMEOUT

_LOGGER = logging.getLogger(__name__)

# Local ports whose established TCP connections count as someone using the
# PiKVM: SSH, the web UI (nginx, including its kvmd WebSocket) and VNC.
CONNECTION_SERVICES: dict[int, str] = {22: "ssh", 80: "web", 443: "web", 5900: "vnc"}

# One round trip per coordinator refresh: everything in a single command.
STATUS_COMMAND = (
    # The connection this command arrives on, so that it is not counted: SSH
    # Host keeps it open between polls.
    'echo "self=$SSH_CONNECTION"; '
    "test -e /var/lib/pacman/db.lck && echo updating=1 || echo updating=0; "
    "grep -q '\\[none\\]' /sys/class/leds/led*/trigger && echo leds=0 || echo leds=1; "
    "systemctl --quiet is-active kvmd-oled && echo oled=1 || echo oled=0; "
    "conns=$(ss -Htn state established '( "
    + " or ".join(f"sport = :{port}" for port in CONNECTION_SERVICES)
    + " )') && echo ss=0 && "
    'printf \'%s\\n\' "$conns" | awk \'NF {print "conn=" $(NF-1) " " $NF}\''
)
LEDS_ON_COMMAND = (
    "echo mmc0 > /sys/class/leds/led0/trigger; echo default-on > /sys/class/leds/led1/trigger"
)
LEDS_OFF_COMMAND = (
    "echo 0 | tee /sys/class/leds/led0/brightness /sys/class/leds/led1/brightness "
    ">/dev/null; "
    "echo none | tee /sys/class/leds/led0/trigger /sys/class/leds/led1/trigger "
    ">/dev/null"
)
OLED_ON_COMMAND = "systemctl restart kvmd-oled kvmd-oled-reboot kvmd-oled-shutdown"
OLED_OFF_COMMAND = (
    "kvmd-oled --height=32 --interval=5 --clear-on-exit --text='turning off'; "
    "systemctl stop kvmd-oled kvmd-oled-reboot kvmd-oled-shutdown"
)
SHUTDOWN_COMMAND = "shutdown -h now"


class PiKVMSshError(Exception):
    """Raised when an SSH command fails."""


@dataclass
class PiKVMSshStatus:
    """SSH-sourced state of the PiKVM host."""

    updating: bool | None = None
    leds_on: bool | None = None
    oled_on: bool | None = None
    # Established remote connections (peer address, peer port, service),
    # None when unknown
    connections: list[tuple[str, int, str]] | None = None
    # Persistent remote clients (peer address -> services), set by the
    # coordinator from connections seen in consecutive polls
    clients: dict[str, list[str]] | None = None
    # Persistent remote clients matching the configured ignore list
    ignored_clients: dict[str, list[str]] | None = None


def _split_host_port(endpoint: str) -> tuple[str, int] | None:
    """Split an ss endpoint ("1.2.3.4:443", "[::ffff:1.2.3.4]:443")."""
    host, _, port = endpoint.rpartition(":")
    try:
        address = ipaddress.ip_address(host.split("%")[0].strip("[]"))
        port_number = int(port)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(address), port_number


def _parse_ssh_connection(value: str) -> tuple[str, int] | None:
    """Return the peer of $SSH_CONNECTION ("client port server port")."""
    fields = value.split()
    if len(fields) != 4:
        return None
    address, port = fields[:2]
    return _split_host_port(f"{address}:{port}")


def parse_connections(lines: list[str]) -> list[tuple[str, int, str]]:
    """Parse "local peer" lines into (peer address, peer port, service)."""
    connections: list[tuple[str, int, str]] = []
    for line in lines:
        local, _, peer = line.partition(" ")
        local_parts = _split_host_port(local)
        peer_parts = _split_host_port(peer.strip())
        if local_parts is None or peer_parts is None:
            continue
        service = CONNECTION_SERVICES.get(local_parts[1])
        address, port = peer_parts
        if service is None or ipaddress.ip_address(address).is_loopback:
            continue
        connections.append((address, port, service))
    return connections


class PiKVMSshClient:
    """Run commands on the PiKVM host over SSH."""

    def __init__(
        self,
        host: str,
        username: str,
        port: int,
        key_path: str | None,
        timeout: float = DEFAULT_SSH_TIMEOUT,
    ) -> None:
        """Initialize the SSH client."""
        self._host = host
        self._username = username
        self._port = port
        self._key_path = key_path
        self._timeout = timeout

    async def async_run(self, command: str) -> str:
        """Run a command and return its stdout."""
        try:
            async with asyncio.timeout(self._timeout):
                async with asyncssh.connect(
                    self._host,
                    port=self._port,
                    username=self._username,
                    client_keys=[self._key_path] if self._key_path else None,
                    known_hosts=None,
                ) as conn:
                    result = await conn.run(command)
        except (
            TimeoutError,
            OSError,
            ValueError,
            asyncssh.Error,
            asyncssh.KeyImportError,
        ) as err:
            raise PiKVMSshError(f"SSH command failed on {self._host}: {err}") from err

        stdout = result.stdout or ""
        return stdout if isinstance(stdout, str) else stdout.decode()

    async def async_get_status(self) -> PiKVMSshStatus:
        """Fetch update/LED/OLED status in a single SSH round trip."""
        output = await self.async_run(STATUS_COMMAND)
        status = PiKVMSshStatus()
        connections: list[str] = []
        ss_ok = False
        own_peer: tuple[str, int] | None = None
        for line in output.splitlines():
            key, _, value = line.strip().partition("=")
            if key == "conn":
                connections.append(value)
            elif key == "self":
                own_peer = _parse_ssh_connection(value)
            elif key == "ss":
                ss_ok = value == "0"
            elif key == "updating":
                status.updating = value == "1"
            elif key == "leds":
                status.leds_on = value == "1"
            elif key == "oled":
                status.oled_on = value == "1"
        if ss_ok:
            status.connections = [
                connection
                for connection in parse_connections(connections)
                if connection[:2] != own_peer
            ]
        return status

    async def async_set_leds(self, enabled: bool) -> None:
        """Toggle the Raspberry Pi status LEDs."""
        await self.async_run(LEDS_ON_COMMAND if enabled else LEDS_OFF_COMMAND)

    async def async_set_oled(self, enabled: bool) -> None:
        """Toggle the kvmd OLED screen services."""
        await self.async_run(OLED_ON_COMMAND if enabled else OLED_OFF_COMMAND)

    async def async_shutdown(self) -> None:
        """Shut down the PiKVM host."""
        await self.async_run(SHUTDOWN_COMMAND)


class PiKVMSshHostClient(PiKVMSshClient):
    """Run commands through an SSH Host device (the ssh_host integration).

    Nothing is imported from ssh_host, so PiKVM also works without it.
    """

    def __init__(self, hass, entry_id: str, timeout: float = DEFAULT_SSH_TIMEOUT) -> None:
        """Initialize the client; the SSH Host entry is resolved on every call."""
        super().__init__(host="", username="", port=0, key_path=None, timeout=timeout)
        self._hass = hass
        self._entry_id = entry_id

    async def async_run(self, command: str) -> str:
        """Run a command on the SSH Host and return its stdout."""
        from homeassistant.config_entries import ConfigEntryState
        from homeassistant.exceptions import HomeAssistantError

        entry = self._hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.domain != "ssh_host":
            raise PiKVMSshError("The selected SSH host no longer exists")
        if entry.state is not ConfigEntryState.LOADED:
            raise PiKVMSshError(f"SSH host {entry.title} is not loaded")
        host = entry.runtime_data
        try:
            result = await host.async_run(command, timeout=self._timeout)
        except HomeAssistantError as err:
            raise PiKVMSshError(f"SSH command failed on {host.label}: {err}") from err
        return result.stdout
