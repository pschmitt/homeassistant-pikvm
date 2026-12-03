# PiKVM controls

The integration uses the kvmd API for online status, captured-screen camera,
OCR text, CPU temperature, kvmd version, model/hardware identification, stream
reset, ATX power control and keyboard input. The online binary sensor reports
`off` rather than `unavailable` when the API is unreachable. OCR uses the
snapshot endpoint and exposes full results in the `full_text` attribute.
ATX buttons and the target-power binary sensor appear only with ATX enabled.

Optional SSH access enables status LEDs, OLED control, update status, a
connected-clients sensor and host shutdown. Enter an SSH username (default `root`) and a private-key file path
readable by Home Assistant (default `/config/.ssh/id_ed25519`). Authorize the
matching public key on the PiKVM host, or disable SSH features in the config
flow if they are not needed. The update interval defaults to 30 seconds;
OCR enablement, interval and language and the keyboard keymap (default `de`)
are configurable in the options.

## Connected clients

The SSH-backed **Connected clients** sensor counts remote addresses with an
established connection to the web UI (ports 80/443, including its WebSocket),
VNC (5900) or SSH (22). Home Assistant's own address is excluded, so the
integration's polling, OCR, snapshots and SSH sessions, and other Home
Assistant cameras reading from the PiKVM, do not count. A client only counts
once it is seen in two consecutive updates, so short probes such as
monitoring checks do not reset idle timers. Add addresses or networks (for
example a monitoring host) under **Client addresses or networks to ignore**
in the options. The `clients` attribute lists each address with the services
it uses. A client behind a reverse proxy shows up as the proxy's address.

Use it to power the PiKVM off when nobody has used it for a while:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.pikvm_connected_clients
    to: "0"
    for: "00:30:00"
actions:
  - action: button.press
    target:
      entity_id: button.pikvm_shutdown
```

## Keyboard actions

Use `pikvm.send_text` to type through the virtual keyboard:

```yaml
action: pikvm.send_text
data:
  text: "hello there"
```

Set `slow: true` to type character by character when early-boot prompts do
not accept text sent all at once. Use `pikvm.send_key` for an individual key:

```yaml
action: pikvm.send_key
data:
  key: CTRL-ALT-DEL
```
