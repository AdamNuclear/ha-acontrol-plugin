# ADAM Audio A Series for Home Assistant

Custom integration that controls ADAM Audio A Series studio monitors
(A4V, A7V, A8H, A44H, A77H) over Ethernet using AES70 (OCA), the same protocol
the official A Control / ADAM Control apps use.

Tested with two A7V on Home Assistant 2026.12.3.

## Features

- Automatic discovery: speakers announce `_oca._udp` over mDNS as `ASeries-xxxxxx`.
- **Power** switch per speaker: on = awake, off = sleep (the speaker's network standby;
  front LED pulses slowly green while asleep).
- Local push: one AES70 session per speaker stays open and subscribes to changes, so
  sleep/wake done from the app or elsewhere shows up in Home Assistant immediately.
- Follows DHCP address changes through rediscovery.
- No Python dependencies; the minimal OCP.1-over-UDP client is in `oca.py`.

## Installation

### HACS (custom repository)

1. HACS → ⋮ → *Custom repositories* → add the GitHub URL of this repository, type *Integration*.
2. Install **ADAM Audio A Series** and restart Home Assistant.

### Manual

Copy `custom_components/adam_audio` into `<config>/custom_components/` and restart.

## Setup

Discovered speakers appear under *Settings → Devices & services*; click *Add*.
Alternatively use *Add integration → ADAM Audio A Series*: it scans the network and
lists the speakers that are not set up yet. Entering an IP address is only needed when
none are found (for example when mDNS does not reach Home Assistant).

Home Assistant must reach the speakers on **UDP 49494**. For discovery it must also see
mDNS on the same network. With Home Assistant in a container or Kubernetes, that means
host networking or an mDNS reflector; otherwise add speakers by IP.

## Known limitations

- **Do not keep the A Control desktop app running alongside Home Assistant.** While it is
  open it pushes its own sleep state back to the speakers about 3 s after any change made
  by another controller, so a "turn off" from Home Assistant gets undone.
- Only power for now. The speakers also expose input gain, input select, voicing,
  EQ (bass/desk/presence/treble), delay, LED brightness and identify, which are candidates
  for `number`/`select` entities.

## How it works

| Object | ONo | Class | Use |
|---|---|---|---|
| `Globals Block/Config Block/Sleep` | 50528364 | OcaSwitch | position 0 = awake, 1 = sleep |
| `Globals Block/Identify Block/Device Name` | 50593843 | OcaStringActuator | user-set name (e.g. `ASeries-left`) |
| Device manager | 1 | OcaDeviceManager | serial number, model, network name |
| Subscription manager | 4 | OcaSubscriptionManager | PropertyChanged subscription |

The speakers only speak OCP.1 over **UDP** (TCP 49494 is closed). The session is held
with a KeepAlive every second (3 s timeout), the same as the official app; commands
are retransmitted until answered.

## Development

`poc/` holds the exploration tools. They need `pip install -r poc/requirements.txt`
(aes70py, used with a UDP transport added in `poc/udp_connection.py`):

- `discover.py <ip>`: dump the full AES70 object tree with current values.
- `power.py status|on|off <ip> [<ip>…]`: sleep/wake from the command line.
- `decode_pcap.py <file.pcap>`: decode OCP.1 traffic captured with
  `sudo tcpdump -i en0 -w out.pcap udp port 49494`.
- `test_client.py`, `test_notify.py`: exercise the integration's client without Home Assistant.
- `sleep_probe.py`, `wake_cause.py`, `hold_test.py`: the experiments that found the
  A Control app was re-waking the speakers.
