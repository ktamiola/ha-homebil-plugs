# Troubleshooting (traps hit during the pilot)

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

**Patched stock firmware (no OTA).** 2023+ units may ship a patched Tuya SDK that
cloudcutter can't exploit. Fallback is serial flashing with `ltchiptool`/`tyutool`
on macOS/Linux (open the plug, 3.3 V USB-UART to TX1/RX1/GND, pulse CEN). The
HBSS-3200 pilot was on 1.3.5 and flashed fine over the air.
