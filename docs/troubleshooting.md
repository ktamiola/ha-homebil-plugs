# Troubleshooting (traps hit during the pilot + rollout)

**tmux/cloudcutter dies mid-flash.** The flashing host killed user processes when
the launching SSH session closed (`Linger=no`). Fix: `loginctl enable-linger "$USER"`
before starting the tmux session. Confirm with `loginctl show-user "$USER" | grep Linger`.

**`/tmp` launcher script vanished.** `/tmp` is cleaned on this host; keep helper
scripts in `$HOME` (`scripts/flash-plug.sh` writes `~/cc-flash.sh`).

**Dongle can't see the plug's AP / scan loops forever.** Two causes:
- The Tuya plug only stays in AP mode a few minutes, then drops out. Start
  cloudcutter first, *then* put the plug in AP mode, and move quickly.
- Weak reception: keep the plug within ~1-2 m of the dongle. Compare with the
  host's other radio: `sudo iw dev <uplink> scan | grep -i smartlife`.
The plug's AP is `SmartLife-xxxx` in stage 1 and `A-xxxx` in stage 2; cloudcutter
matches the `-XXXX` hex suffix.

**Don't seize the host's only Wi-Fi for cloudcutter.** It is moved entirely into
the container; if it is also the uplink the host (and your SSH) goes offline. Use
a dedicated USB adapter (or wire Ethernet to free the Wi-Fi).

**Container name vs tmux name.** The docker container is `cloudcutter`; our tmux
session is `cc`. Use `sudo docker exec cloudcutter ...`.

**Energy readout empty after setting pins.** BL0937 usually auto-starts from the
pin roles, but some units need `startDriver BL0937` once. The boot startup
command includes it so it survives reboots.

**HA entity_ids are `obk<mac>_*`.** OpenBeken derives entity_ids from `ShortName`
(default `obk<mac>`). Set `ShortName` *before the first discovery* for clean ids;
otherwise rename the device in HA (cosmetic) or set `ShortName` + remove the old
device + re-discover.

**Discovery didn't appear.** `scheduleHADiscovery` only publishes after MQTT is
connected, and the HA MQTT integration must already be set up. Re-trigger with
`GET /cm?cmnd=scheduleHADiscovery 1`, then search HA for the device.

**Voltage reads way high (e.g. 260-268 V).** That is the firmware-default voltage
factor, about 10 % high on this hardware: no calibration is stored. Check with
`scripts/calibrate-plug.py --ip <plug> coeffs` and apply the model calibration
(RUNBOOK section 5).

## Post-flash onboarding (2nd plug: `f8:17:2d:6e:91:e3`, OpenBeken already on)

**Never power-cycle a flashed plug to "re-enter AP mode" - it triggers Safe Mode.**
After flashing, the plug runs OpenBeken, *not* Tuya, so the pre-flash slow/fast-blink
power-cycle dance no longer applies. Worse, ~5 quick off/on cycles drop OpenBeken
into **Safe Mode**: it boots *without* joining Wi-Fi and *without* the startup
command, broadcasts **no** config AP, and is invisible on the LAN and to the broker
(status LED ~1/s). This cost a long detour on plug 2. Recovery is a **single clean
power cycle**: off, wait ~10 s, on, and *leave it on*. To reconfigure a flashed
plug, reach it over the LAN (HTTP to its IP) or its OpenBeken config AP - never the
Tuya AP sequence.

**Plug associates once then drops / won't hold Home.** Configuring the plug right
next to the flashing host (far from the router) can let it grab a DHCP lease once
and then lose the weak link, never reaching MQTT. Do the first real Wi-Fi join with
the plug near the router (or its final spot with good signal). Discovery/control is
location-independent once it is on Wi-Fi + MQTT, so relocate afterwards. Check with
`GET /cm?cmnd=State` -> `"RSSI"` (~50+ is fine).

**Powered but invisible everywhere.** `evox2` reaches LAN devices by L2 regardless
of distance (it sees the pilot at `.109`), so a *connected* plug that is missing
from `ip neigh` after a ping sweep is **not** joined to Home - it is either in Safe
Mode or sitting in its config AP out of the dongle's radio range (e.g. moved next to
the router). A phone next to the plug is the fastest AP check; the dedicated USB
dongle is a more reliable AP scanner than the busy uplink radio.

**Dongle vanishes after `cloudcutterflash`.** The RTL8822BU can re-enumerate right
after hosting the stage-2 AP (`Cannot find device wlx...`) and returns within a few
seconds - just re-run the station association. Killing the dongle's `wpa_supplicant`
over SSH occasionally blips the link (`exit 255`); it is harmless, retry.

**Baseline `VoltageSet` not in effect after configuring.** Plug 2 came back from its
Safe-Mode detour reading 260 V, i.e. on the default factor. This was first blamed on
Safe Mode, but calibration sits in the same config blob as the Wi-Fi credentials,
which survived. More likely the command was rejected: a Set is refused until the
BL0937 driver has its first reading, `/cm` does not report the refusal, and the script
sent `VoltageSet` about a second after starting the driver. `configure-openbeken.sh`
now waits first. Either way, check what is stored with `calibrate-plug.py coeffs`.

## OTA + calibration (3rd plug: `f8:17:2d:6e:8c:5c`, Washing Machine Switch)

**Stage 2 ends with `PSKKEY/AUTHKEY do not match device - Padding is incorrect`.**
The cloud is already cut and the plug *does* join `cloudcutterflash` and request
firmware (`Processing endpoint /v1/url_config`), but cloudcutter can't decrypt the
reply: the key-overwrite half of the exploit did not land, so the plug is using an
auth key cloudcutter does not know. It is flaky, not fatal - **re-run the whole
cloudcutter flow** (`flash-plug.sh`, both AP-mode stages); each run generates a fresh
key. Plug 3 took **two full retries** before it landed and the firmware downloaded
(17..98 %, `Device MAC f8:17:2d:6e:8c:5c ... Done.`). An earlier session saw this same
unit associate to `cloudcutterflash` but never finish the WPA handshake (it TX'd from
a different MAC than its AP BSSID); that cleared on its own after the plug sat and
cold-booted, so if stage 2 stalls at association, let it cold-boot and retry rather
than assuming the unit is unflashable.

**Energy readings + relay both go blank mid-session (BL0937 stall).** On plug 3,
`Status 8` came back empty *and* the relay stopped answering `POWER`/`setChannel`
partway through calibration (after back-to-back relay toggling; `LoadAvg` was low).
Re-apply the pin roles and restart the driver over HTTP and both recover at once:
`GET /cm?cmnd=backlog SetPinRole 7 BL0937CF; SetPinRole 8 BL0937CF1; SetPinRole 24 BL0937SEL; SetPinRole 26 Rel; SetPinChannel 26 1; startDriver BL0937`.
It survived a `restart` afterwards (pins persist in flash and the startup command
re-runs `startDriver BL0937`), so it was a one-off, not a persistence problem.

**`pkill -f "wpa_supplicant.*<iface>"` run inline over SSH kills your own shell.**
When associating the dongle to the config AP, the remote command string contains both
`wpa_supplicant` and the interface name, so `pkill -f` matches the launching shell's
own argv and the SSH session dies instantly (`exit 255`, sub-second). Put the
association in a **script file** on the host (its argv is `bash obk-assoc.sh`, which
the pattern can't match), not an inline `ssh host '...'` command.

## Calibration (plug 2, 2026-12-14)

**A rating label is not a reference load.** Three candidates that looked usable and
were not:
- Basetech LSL-919 soldering station, "30 W (max. 130 W)": temperature-controlled, so
  130 W is only the heat-up ceiling and nothing is steady.
- Heat gun or hair dryer: the fan circuit sits behind a rectifier, so the resistance
  measured at the plug under-reports the load (37 ohm suggests 1430 W; the gun draws
  about 1690 W at 230 V).
- Bench power supply: its display shows the DC output, not the mains input.

**The mains moves while you measure.** With no load it ranged from about 232 to 239 V
during the session, in step on both plugs. Match a multimeter reading to the plug's reading of the same
minute (`calibrate-plug.py --log file.csv sample`), not to a later one.

**A loaded plug reads lower than its neighbours.** With 7.2 A on plug 2 its voltage
fell from about 234 to 225 V (roughly 1.15 ohm upstream), and plug 1 saw about 70 % of
that drop, so most of it is in wiring the two share. Align voltages between plugs
only while the reference plug carries no load.

**Patched stock firmware (no OTA).** 2023+ units may ship a patched Tuya SDK that
cloudcutter can't exploit. Fallback is serial flashing with `ltchiptool`/`tyutool`
on macOS/Linux (open the plug, 3.3 V USB-UART to TX1/RX1/GND, pulse CEN). The
HBSS-3200 pilot was on 1.3.5 and flashed fine over the air.
