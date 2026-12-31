# ADAM Audio A Series for Home Assistant

Custom integration that controls ADAM Audio A Series studio monitors
(A4V, A7V, A8H, A44H, A77H) over Ethernet using AES70 (OCA), the same protocol
the official A Control / ADAM Control apps use.

Tested with two A7V on Home Assistant 2026.12.3.

## Features

- Automatic discovery: speakers announce `_oca._udp` over mDNS as `ASeries-xxxxxx`.
- **Power** switch per speaker: on = awake, off = sleep (the speaker's network standby;
  front LED pulses slowly green while asleep).
- **Mute** switch per speaker (front LED flashes red while muted).
- **Voicing** select per speaker: Pure, UNR or Ext (Sonarworks SoundID, marked EXT on
  the rear panel). Ext only selects the profile already stored on the speaker.
- **Input** select per speaker: RCA or XLR.
- **Room adaptation** numbers per speaker, as in A Control's basic adaptation and the
  rear panel: Bass (+2/0/-2/-4 dB), Desk (0/-2/-4 dB), Presence (+1/0/-1 dB), Treble
  (+1.5/0/-1.5 dB). Ranges are read from the speaker.
- **Delay** per speaker: 0–10 ms in 0.1 ms steps.
- **Identify** button per speaker: blinks the front LED (A Control's locate).
- **Speaker group**: an optional virtual device that controls two or more speakers
  together (every control above, applied to all of them at once), for a stereo pair or a
  surround / Dolby Atmos setup. See *Speaker group* below.
- Local push: one AES70 session per speaker stays open and subscribes to changes, so
  sleep/wake, mute, voicing, input and room adaptation and delay changes done from the app or elsewhere show up in Home Assistant immediately.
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

### Speaker group

With two or more speakers set up, *Add integration → ADAM Audio A Series* offers
*Create a speaker group*: tick any number of speakers (at least two) and optionally give
it a name. The group is its own device with the same controls (power, mute, voicing,
input, room adaptation, delay, identify); each change is sent to all its speakers at once.
Create as many groups as you like, e.g. one for the front pair and one for the whole
surround setup; a speaker can be in several groups.

- A control shows a value only while all speakers agree; if they differ (for example
  after changing one speaker on its own or in A Control) it shows as unknown until set
  from the group again.
- To add or remove speakers later, open the group's entry and click *Configure*.
- The group is unavailable while any of its speakers is offline or not set up.
- It opens no extra AES70 sessions; it uses the speakers' existing ones.
- The speakers keep their own devices, for per-speaker settings.

## Known limitations

- **Each speaker accepts only two control sessions at a time.** Home Assistant keeps one
  open permanently, so one more controller (the A Control app, or a setup flow probing
  the speaker) can connect. A third gets no answer until a slot frees up.

- **Do not keep the A Control desktop app running alongside Home Assistant.** While it is
  open it pushes its own sleep state back to the speakers about 3 s after any change made
  by another controller, so a "turn off" from Home Assistant gets undone.
- Uploading Sonarworks profiles or ADV (advanced EQ) settings is not supported; use
  A Control for that. Input gain and LED brightness are not exposed yet.

## How it works

| Object | ONo | Class | Use |
|---|---|---|---|
| `Globals Block/Config Block/Sleep` | 50528364 | OcaSwitch | position 0 = awake, 1 = sleep |
| `Outputs Block/Output Mode` | 33619989 | OcaSwitch | 1 = normal, 5 = muted (2..4 unknown) |
| `Globals Block/DSP Block/Voicing Select` | 50397289 | OcaSwitch | position 0 = Pure, 1 = UNR, 2 = Ext (Sonarworks) |
| `Input Block/Input Select` | 16842763 | OcaSwitch | position 0 = RCA, 1 = XLR |
| `Globals Block/DSP Block/EQ Bass`, `EQ Desk`, `EQ Presence`, `EQ Treble` | 50397285–50397288 | OcaInt8Actuator | room adaptation in steps, 0 = flat (dB per step: bass/desk 2, presence 1, treble 1.5) |
| `Globals Block/DSP Block/Delay` | 50397283 | OcaUint8Actuator | 0..100 = 0..10 ms (0.1 ms steps) |
| `Globals Block/Identify Block/Identify` | 50593804 | OcaInt8Actuator | set 1 to blink the front LED (reads back 0) |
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
