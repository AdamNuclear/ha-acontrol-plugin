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
- Speakers are stored by mDNS name (`ASeries-xxxxxx.local`), not IP. The name is
  resolved through Home Assistant's zeroconf on every (re)connect, so DHCP address
  changes are followed. Entries added by IP are switched to the mDNS name automatically
  when the speaker is discovered.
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
lists the speakers that are not set up yet. Entering an address (mDNS name or IP) is only
needed when none are found (for example when mDNS does not reach Home Assistant).

Home Assistant must reach the speakers on **UDP 49494**. For discovery it must also see
mDNS on the same network. With Home Assistant in a container or Kubernetes, that means
host networking or an mDNS reflector; otherwise add speakers by IP.

## Known limitations

- **Each speaker accepts only two control sessions at a time.** Home Assistant keeps one
  open permanently, so one more controller (the A Control app, or a setup flow probing
  the speaker) can connect. A third gets no answer until a slot frees up.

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

The object numbers were found by walking the device tree with
[aes70py](https://aes70py.org/) (plus a UDP transport), and the official app's
traffic was compared by capturing it with `tcpdump -w out.pcap udp port 49494`:
it sends exactly the same `SetPosition` on the Sleep switch.
