# Hombli HBSS-3200 -> OpenBeken + Home Assistant: as-built runbook

End-to-end process that was used to convert a Hombli HBSS-3200 to fully-local
operation (no Tuya cloud). The pilot plug (MAC `7c:f6:66:97:19:26`) is live in
Home Assistant with a relay switch + full energy telemetry and is wired into the
Energy Dashboard.

## Hosts / hardware

| Role | Host | Detail |
| --- | --- | --- |
| Flashing + orchestration | `evox2` (Ubuntu 26.04, `192.168.0.244`) | passwordless sudo |
| Dedicated cloudcutter radio | TP-Link RTL8822BU USB dongle on `evox2` (`wlx105a957e6e84`, driver `rtw88_8822bu`, AP mode OK) | kept separate from the `wlp195s0` uplink so SSH survives the flash |
| Broker + Home Assistant | `homeassistant.local` (`192.168.0.101`, HAOS) | Mosquitto add-on + MQTT integration |

Plug internals: Tuya `WB2S` = **Beken BK7231T** + **BL0937** energy meter, 2.4 GHz
Wi-Fi only (no Bluetooth flashing path). Stock firmware was **1.3.5**, which the
`hombli-hbss-3109-smart-socket-v1.3.5` cloudcutter profile exploits.

## 1. Prepare the flashing host (evox2)

```bash
# Dedicated USB Wi-Fi adapter must support AP mode (check: iw phy phyN info | grep -A8 "interface modes")
cd ~ && git clone --depth 1 https://github.com/tuya-cloudcutter/tuya-cloudcutter.git
cd tuya-cloudcutter && sudo ./install-requirements.sh      # installs docker + iw
sudo docker build --network=host -t cloudcutter .          # pre-build (~1 min)
loginctl enable-linger "$USER"                             # so tmux survives SSH drops (critical)
```

The cloudcutter image ships `custom-firmware/OpenBK7231T_UG_1.18.322.bin` - no
separate OpenBeken download needed.

## 2. Flash OpenBeken OTA (two stages, no opening the plug)

Use [`../scripts/flash-plug.sh`](../scripts/flash-plug.sh) (runs cloudcutter in a
persistent tmux session):

```bash
ADAPTER=wlx105a957e6e84 ./scripts/flash-plug.sh
tmux attach -t cc     # watch; detach with Ctrl-b d
```

Equivalent manual command:

```bash
sudo ./tuya-cloudcutter.sh -w wlx105a957e6e84 \
  -p hombli-hbss-3109-smart-socket-v1.3.5 -f OpenBK7231T_UG_1.18.322.bin
```

Choreography (the plug must be close to the dongle):

1. Stage 1: plug -> **AP mode (slow blink)**. cloudcutter finds `SmartLife-xxxx`,
   connects, runs the exploit (cuts the Tuya cloud), saves a device config.
2. Stage 2: power-cycle the plug back to **AP mode** again. cloudcutter hosts its
   own `cloudcutterflash` AP, the plug joins and pulls the firmware
   (`/files/OpenBK7231T_UG_1.18.322.bin`, progress 5..98%), then reboots into
   OpenBeken broadcasting `OpenBK7231T_<mac>`.

To enter AP mode: hold the button until fast blink, release, hold again until
slow blink; or toggle power ~3x to fast blink then ~3x more to slow blink.

If stage 2 ends with `PSKKEY/AUTHKEY do not match device - Padding is incorrect`, the
exploit's key did not land (the cloud is cut and the plug joins `cloudcutterflash`,
but cloudcutter can't decrypt its firmware request). Just re-run `flash-plug.sh` and
repeat both AP-mode stages - it is flaky, and the 3rd plug needed two full retries
before the key landed. See [troubleshooting.md](troubleshooting.md).

## 3. Configure OpenBeken

Associate the dongle to the `OpenBK7231T_<mac>` AP with a **static IP** so the
host keeps its default route/SSH:

```bash
printf 'ctrl_interface=/run/wpa_supplicant\nnetwork={\n ssid="OpenBK7231T_66971926"\n key_mgmt=NONE\n}\n' | sudo tee /tmp/obk.conf
sudo wpa_supplicant -B -i wlx105a957e6e84 -c /tmp/obk.conf -Dnl80211
sudo ip addr add 192.168.4.2/24 dev wlx105a957e6e84
curl -s http://192.168.4.1/index   # <title>OpenBK7231T_...</title>
```

Then apply the config with [`../scripts/configure-openbeken.sh`](../scripts/configure-openbeken.sh):

```bash
PLUG_IP=192.168.4.1 SHORTNAME=hombli_1926 FRIENDLY="Hombli Plug 1926" \
MQTT_HOST=192.168.0.101 MQTT_USER=obk MQTT_PASS='<secret>' \
WIFI_SSID=Home WIFI_PASS='<secret>' NOMINAL_V=230 \
./scripts/configure-openbeken.sh
```

It sends (all via `GET /cm?cmnd=...`):

- Pins: `SetPinRole 6 WifiLED_n; 7 BL0937CF; 8 BL0937CF1; 10 Btn (+SetPinChannel 10 1); 24 BL0937SEL; 26 Rel (+SetPinChannel 26 1)` then `startDriver BL0937`.
- Identity: `ShortName hombli_1926` (**set before first discovery** - it drives the
  MQTT topic base and the HA `entity_id`s; default is `obk<mac>`), `FriendlyName`.
- MQTT: `MqttHost/MqttUser/MqttPassword/MqttClient/MqttGroup`.
- `SetupEnergyStats 1 60 60 0` and a boot `StartupCommand "backlog startDriver NTP; startDriver BL0937; SetupEnergyStats 1 60 60 0; scheduleHADiscovery 10"`.
- `VoltageSet 230` as a rough placeholder (section 5 replaces it), then
  `SSID1`/`Password1` and `restart`.

Device roles map (verified): `P6 WifiLED_n, P7 BL0937CF, P8 BL0937CF1, P10 Btn, P24 BL0937SEL, P26 Rel`.

## 4. Home Assistant (HAOS)

The Supervisor API is reachable from the HAOS host shell via `$SUPERVISOR_TOKEN`:

```bash
ha apps install core_mosquitto
curl -s -X POST http://supervisor/addons/core_mosquitto/options \
  -H "Authorization: Bearer $SUPERVISOR_TOKEN" -H "Content-Type: application/json" \
  -d '{"options":{"logins":[{"username":"obk","password":"<secret>"}],"require_certificate":false,"certfile":"fullchain.pem","keyfile":"privkey.pem","customize":{"active":false,"folder":"mosquitto"}}}'
curl -s -X POST http://supervisor/addons/core_mosquitto/start -H "Authorization: Bearer $SUPERVISOR_TOKEN"
```

Then complete the auto-discovered MQTT integration (HA shows a `hassio`-sourced
MQTT flow once Mosquitto runs - confirm it). After the plug reboots it connects
and publishes HA discovery; a device `obk<mac>` appears with `switch.*_1` plus
voltage/current/power/apparent/reactive/power-factor and the energy suite
(`energy_total`, `energy_today`, `energy_yesterday`, ...).

- Rename the device (optional): set `name_by_user` to e.g. "Hombli Plug 1926".
- Energy Dashboard: add `sensor.<short>_energy_total` as a tracked device
  (`stat_consumption`), with `sensor.<short>_power` as `stat_rate`.

## 5. Calibration

OpenBeken's stock BL0937 factors read high on this hardware (voltage +10.6 %, current
+6.3 %, power +13.7 % on plug 2). The model values below were measured on plug 2
(`hombli_91e3`) on 2026-12-14 and live in
[`../scripts/calibrate-plug.py`](../scripts/calibrate-plug.py) as `MODEL`:

| Factor (per pulse in a 1 s window) | Firmware default | Model value | Reference |
| --- | --- | --- | --- |
| Voltage (V) | 0.13253012 | 0.119827121 | multimeter reading of 234 V matched to the plug's 1 Hz log; about 1 % |
| Current (A) | 0.0118577075 | 0.0111533916 | derived from power, power factor 1 on a heater |
| Power (W) | 1.5 | 1.31879604 | heat gun stage II taken as 1690 W at 230 V; an estimate, 5-7 % |

**Where the power reference comes from.** The load was an 1800 W two-stage heat gun.
Measured cold at its plug it is 56 ohm at stage I and 37 ohm at stage II, which
accounts for only about 1430 W at 230 V. On the plug, stage I drew 61.3 % of stage II
at equal voltage, against 66 % for those heater paths alone, so stage II carries a fan
circuit that a multimeter cannot see through its rectifier. The label's lower
tolerance limit (-10 %) puts stage II at 1620 W or more; a fan circuit of at most
about 350 W on top of the heater paths puts it at 1750 W or less; 1690 W was used.
It cannot plausibly be below about 1480 W (heater paths plus the stage ratio) or
above about 1890 W (label +5 %).

**Units differ.** On the same circuit, plug 1 needed a voltage factor 2.35 % below
plug 2's to read the same voltage. A factor copied from another unit therefore carries
a few percent of unit-to-unit spread on top of the reference uncertainty.

As applied:

| Plug | Voltage | Current, power |
| --- | --- | --- |
| 2 `hombli_91e3` | measured (0.119827121) | measured (model values) |
| 1 `obk66971926` | aligned to plug 2 on the same circuit (0.117007665) | copied from plug 2 |
| 3 `hombli_8c5c` | model value (0.119827121) | copied from plug 2 (model values); hair dryer as the load carrier |

### Apply it to a plug

```bash
# new plug, once it is on the LAN; power and current need any load of 5 W or more
# running through the plug (the command says so if there is none)
scripts/calibrate-plug.py --ip <plug> apply-model

# better voltage if a calibrated plug sits on the same circuit and carries no load
scripts/calibrate-plug.py --ip <plug> apply-model --align-voltage-to 192.168.0.177

scripts/calibrate-plug.py --ip <plug> coeffs          # what is stored, read from flash
```

To make another plug agree with plug 2 on power and current to a few tenths of a
percent, run the same heat gun on it. As seen by the calibrated plug 2 it is 19.573 mS
at stage I and 31.947 mS at stage II (watts = siemens x volts^2). Switch the plug's
relay off, plug the gun in with its switch at stage I, point it into free air, then:

```bash
scripts/calibrate-plug.py --ip <plug> load-run --siemens 0.019573
```

The relay is switched off again on every exit path, and a timer inside the plug cuts
the power after 200 s even if the script or the network dies.

### Refine it with a plug-in meter

A plug-in power meter (for example Brennenstuhl PM 231 E CH, +/- 1 %) removes the
5-7 %. Put it in line with the plug through a power strip rather than stacking the
two, run a steady heater, read the meter, and run this straight away with what it
shows while the heater is still on:

```bash
scripts/calibrate-plug.py --ip <plug> match --voltage 231.4 --power 2043 --current 8.83
```

Then copy the new factors into `MODEL` and re-run `apply-model` on the other plugs.

### Firmware behaviour to know (OpenBeken 1.18.322)

- `VoltageSet` / `CurrentSet` / `PowerSet` store `value / raw`, where `raw` is the
  pulse count of the single latest 1 s window. A Set is a one-window snapshot, and
  there is no command that sets a factor directly. The script instead asks for
  `reading x wanted / current`, reads the stored factor back from flash and repeats
  until it is right, so any load works as the carrier.
- `GET /cm?cmnd=...` never reports a rejected command; `POST /api/cmnd` does. A Set is
  rejected while the driver has no reading: no load for power and current, or the first
  seconds after the driver starts.
- The factors sit in the config blob at flash `0x1E1000 + 0x498` (three floats) and
  reach flash within about a second. A zero there means "firmware default".
- Readings show occasional one-second dips of 2-4 %; use trimmed statistics.

## 6. Per-plug rollout checklist

1. `ADAPTER=... ./scripts/flash-plug.sh`, do the two-stage AP-mode dance
   (plug within ~1-2 m of the dongle). Note the MAC printed at `Done.`
   (`<mac>` -> AP `OpenBK7231T_<last4hex>`, `SHORTNAME hombli_<last2hex>`).
2. Associate dongle to the new `OpenBK7231T_<mac>` AP (static IP).
3. `PLUG_IP=192.168.4.1 SHORTNAME=hombli_<id> FRIENDLY="..." ... ./scripts/configure-openbeken.sh`
   (unique `SHORTNAME` per plug - set it here so entity_ids are clean).
4. Confirm it joins Wi-Fi + MQTT (`State` -> `MqttCount`/`RSSI`), find it on the
   LAN by MAC (`ip neigh | grep <mac prefix>`), rename device, add its
   `energy_total` to the Energy Dashboard.
5. Apply the model calibration: `scripts/calibrate-plug.py --ip <lan ip> apply-model`
   with any load of 5 W or more running through the plug (section 5).

> **Two rollout rules learned on plug 2 (`f8:17:2d:6e:91:e3`):**
> - **First Wi-Fi join must be near the router.** Configuring next to the flashing
>   host (far from the router) let the plug grab a lease once then drop the weak
>   link and never reach MQTT. Onboarding is location-independent once it is on
>   Wi-Fi + MQTT, so relocate afterwards.
> - **Never rapid power-cycle a flashed plug.** The Tuya AP-mode dance does not
>   apply to OpenBeken, and ~5 quick cycles trip **Safe Mode** (no Wi-Fi, no AP,
>   invisible). Recover with one clean power cycle (off, ~10 s, on, leave it).

See [troubleshooting.md](troubleshooting.md) for the full set of traps encountered.
