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

**Voltage reads way high (e.g. 268 V).** Factory calibration is gone; set
`VoltageSet 230` (baseline) and do a load-based `PowerSet`/`CurrentSet`.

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

**Calibration lost after Safe Mode.** `VoltageSet`/`PowerSet` may not survive
Safe-Mode cycling; re-apply `VoltageSet 230` once the plug is back on the LAN.

**Patched stock firmware (no OTA).** 2023+ units may ship a patched Tuya SDK that
cloudcutter can't exploit. Fallback is serial flashing with `ltchiptool`/`tyutool`
on macOS/Linux (open the plug, 3.3 V USB-UART to TX1/RX1/GND, pulse CEN). The
HBSS-3200 pilot was on 1.3.5 and flashed fine over the air.
