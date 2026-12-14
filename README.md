# ha-homebil-plugs

Fully local, cloud-free control of **Hombli HBSS-3200 "Smart Swiss Socket"** plugs.

The HBSS-3200 is a Tuya `WB2S` module = **Beken BK7231T** Wi-Fi MCU + a **BL0937**
energy-metering chip (relay, button, Wi-Fi LED). This project replaces the stock
Tuya firmware with the open-source **OpenBeken** firmware and integrates the plugs
into **Home Assistant** over MQTT - no Tuya/Smart Life cloud, no Bluetooth
(the chip has no BLE flashing path; flashing is Wi-Fi OTA or wired serial).

## Why not "firmware over Bluetooth"?

The BK7231T cannot be flashed over Bluetooth. We instead flash the mature,
purpose-built **OpenBeken** over the air using
[`tuya-cloudcutter`](https://github.com/tuya-cloudcutter/tuya-cloudcutter)
(Wi-Fi exploit, no opening the plug). After flashing, all control and telemetry
runs locally over your LAN via MQTT.

## Hardware / host roles

| Role | Host | Notes |
| --- | --- | --- |
| OTA flashing + orchestration | `evox2` (Ubuntu 26.04, `192.168.0.244`) | passwordless sudo |
| Dedicated cloudcutter radio | TP-Link 802.11ac USB dongle on `evox2` (`wlx105a957e6e84`) | kept separate from the server's `wlp195s0` uplink so SSH survives the flash |
| MQTT broker + Home Assistant | `ha` / `homeassistant.local` (`192.168.0.101`, HAOS) | Mosquitto add-on + MQTT integration |

## Device profile (BK7231T + BL0937)

Verified pin map for the Hombli Swiss Socket (shared with HBSS-3109):

| Pin | Role |
| --- | --- |
| P6 | `WifiLED_n` (Wi-Fi status LED, inverted) |
| P7 | `BL0937CF` (active-power pulses) |
| P8 | `BL0937CF1` (V/I RMS pulses) |
| P10 | `Btn` (pushbutton) |
| P24 | `BL0937SEL` (CF1 V/I select) |
| P26 | `Rel` (relay) |

Import [`firmware/hombli-hbss-3200.json`](firmware/hombli-hbss-3200.json) in the
OpenBeken Web App to apply it; the `BL0937` driver auto-starts from these roles.

## Repo layout

```
firmware/        OpenBeken pin profile (hombli-hbss-3200.json) + reference autoexec.bat
scripts/         flash-plug.sh (cloudcutter launcher), configure-openbeken.sh (HTTP config),
                 calibrate-plug.py (energy-meter calibration)
docs/            RUNBOOK.md (as-built end to end) + troubleshooting.md
```

## Flow (summary)

1. On `evox2`: install cloudcutter prerequisites, attach the dedicated USB Wi-Fi dongle, `loginctl enable-linger`.
2. `scripts/flash-plug.sh` + put the plug into AP mode twice; `tuya-cloudcutter` detaches it from Tuya and flashes OpenBeken OTA.
3. `scripts/configure-openbeken.sh` applies pins, MQTT, startup, a rough voltage baseline, and Wi-Fi.
4. On HAOS: Mosquitto add-on + MQTT integration; the plug auto-discovers as a switch + energy sensors; add it to the Energy Dashboard.
5. `scripts/calibrate-plug.py --ip <plug> apply-model` writes the model calibration for the energy meter.

See [`docs/RUNBOOK.md`](docs/RUNBOOK.md) for the full step-by-step and
[`docs/troubleshooting.md`](docs/troubleshooting.md) for the traps.

## As-built status

Three Hombli HBSS-3200 plugs are live and cloud-free - OpenBeken `1.18.322`, flashed
OTA via the `hombli-hbss-3109-smart-socket-v1.3.5` profile (stock fw 1.3.5), MQTT on
Mosquitto/HAOS, 20 Home Assistant entities each (relay + voltage/current/power/
apparent/reactive/power-factor + energy suite), relay control validated both ways,
`energy_total` on the Energy Dashboard (heating/water sources untouched):

| Plug | MAC | LAN IP | HA device | Entity base | Energy-meter calibration |
| --- | --- | --- | --- | --- | --- |
| 1 | `7c:f6:66:97:19:26` | `192.168.0.109` | "Aquarium Light Switch" | `obk66971926` (flashed before `ShortName`) | voltage aligned to plug 2; current and power factors copied from plug 2 |
| 2 | `f8:17:2d:6e:91:e3` | `192.168.0.177` | "Coffee Machine Switch" | `hombli_91e3` (clean - `ShortName` set pre-discovery) | measured on this unit: voltage against a multimeter, current and power against a heat gun |
| 3 | `f8:17:2d:6e:8c:5c` | `192.168.0.229` | "Washing Machine Switch" | `hombli_8c5c` (clean - `ShortName` set pre-discovery) | model factors copied from plug 2 (voltage/current/power); hair dryer as the load carrier |

Calibration (2026-12-14): voltage is good to about 1 %; power and current rest on an
estimate of the heat gun's draw and are good to 5-7 % on plug 2, plus a few percent of
unit-to-unit spread on plugs 1 and 3 (which copy plug 2's factors). The firmware
defaults read 6-14 % high on this hardware.
Values, method and how to apply them to the next plug are in
[`docs/RUNBOOK.md`](docs/RUNBOOK.md) section 5.

Plugs 2 and 3 took the `ShortName`-before-discovery path, so their entity ids are
clean (`switch.hombli_91e3_1`, `switch.hombli_8c5c_1`); plug 1 kept its MAC-derived
ids. Plug 3's OTA needed two full cloudcutter retries before the exploit's auth key
landed. See [`docs/troubleshooting.md`](docs/troubleshooting.md) for the Safe-Mode /
placement traps, the stage-2 auth-key retry, the BL0937 stall, and the calibration
traps.


> Safety: never flash a plug while it is connected to mains. The OTA path does not
> require opening the plug; the serial fallback does and involves mains-isolated low-voltage work only.
