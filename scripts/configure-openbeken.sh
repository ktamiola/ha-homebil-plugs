#!/usr/bin/env bash
#
# Configure a freshly-flashed OpenBeken Hombli HBSS-3200 plug over HTTP.
#
# Run this while you can reach the plug:
#   - right after flashing, via its config AP (PLUG_IP=192.168.4.1, associate a
#     Wi-Fi adapter to the "OpenBK7231T_xxxx" network first), or
#   - later, once it is on your LAN (PLUG_IP=<lan ip>).
#
# IMPORTANT: set SHORTNAME before the first HA discovery. OpenBeken derives the
# MQTT topic base AND the Home Assistant entity_ids from ShortName (default
# "obk<mac>"). Setting it up front gives clean entity_ids like
# switch.hombli_1926_1 instead of switch.obk66971926_1.
#
# Example:
#   PLUG_IP=192.168.4.1 \
#   SHORTNAME=hombli_1926 FRIENDLY="Hombli Plug 1926" \
#   MQTT_HOST=192.168.0.101 MQTT_USER=obk MQTT_PASS='<secret>' \
#   WIFI_SSID=Home WIFI_PASS='<secret>' NOMINAL_V=230 \
#   ./configure-openbeken.sh
#
set -euo pipefail

: "${PLUG_IP:?set PLUG_IP (192.168.4.1 on the config AP, or the LAN IP)}"
: "${SHORTNAME:?set SHORTNAME, e.g. hombli_1926}"
: "${FRIENDLY:?set FRIENDLY, e.g. \"Hombli Plug 1926\"}"
: "${MQTT_HOST:?}"; : "${MQTT_USER:?}"; : "${MQTT_PASS:?}"
: "${WIFI_SSID:?}"; : "${WIFI_PASS:?}"
NOMINAL_V="${NOMINAL_V:-230}"

cm() { curl -fsS --max-time 10 -G "http://${PLUG_IP}/cm" --data-urlencode "cmnd=$1" >/dev/null; }

echo "[1/6] pins (verified HBSS-3109/3200 map: WB2S/BK7231T + BL0937)"
cm 'backlog SetPinRole 6 WifiLED_n; SetPinRole 7 BL0937CF; SetPinRole 8 BL0937CF1; SetPinRole 10 Btn; SetPinChannel 10 1; SetPinRole 24 BL0937SEL; SetPinRole 26 Rel; SetPinChannel 26 1'
sleep 1
cm 'startDriver BL0937'          # some units need this once; startup command re-runs it on boot

echo "[2/6] identity (ShortName drives topics + HA entity_ids - set BEFORE discovery)"
cm "ShortName ${SHORTNAME}"
cm "FriendlyName \"${FRIENDLY}\""

echo "[3/6] mqtt"
cm "backlog MqttHost ${MQTT_HOST}; MqttUser ${MQTT_USER}; MqttPassword ${MQTT_PASS}; MqttClient ${SHORTNAME}; MqttGroup hombli_bk7231t"

echo "[4/6] energy stats + boot startup command"
cm 'SetupEnergyStats 1 60 60 0'
cm 'StartupCommand "backlog startDriver NTP; startDriver BL0937; SetupEnergyStats 1 60 60 0; scheduleHADiscovery 10"'

echo "[5/6] rough voltage baseline (replaced by calibrate-plug.py once the plug is on the LAN)"
# VoltageSet is rejected until the BL0937 driver has its first reading, and /cm does
# not report the rejection, so give the driver a few seconds first.
sleep 3
cm "VoltageSet ${NOMINAL_V}"

echo "[6/6] Wi-Fi + reboot (plug leaves the config AP and joins your LAN)"
cm "SSID1 ${WIFI_SSID}"
cm "Password1 ${WIFI_PASS}"
cm 'restart'

echo "Done. The plug will reboot, join '${WIFI_SSID}', connect to MQTT at ${MQTT_HOST}, and publish HA discovery ~10s later."
echo "Next: once it is on the LAN, apply the model calibration from a machine that can reach it:"
echo "  scripts/calibrate-plug.py --ip <lan ip> apply-model    (see docs/RUNBOOK.md section 5)"
