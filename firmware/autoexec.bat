// OpenBeken autoexec.bat - Hombli HBSS-3200 (BK7231T + BL0937)
//
// This mirrors the persisted "Short startup command" set by
// scripts/configure-openbeken.sh (StartupCommand "..."). You normally do NOT
// need this file - the config command path is what we use. It is kept for
// reference and for flashing via LittleFS upload.
//
// Notes:
//   - BL0937 auto-starts from the pin roles; some HBSS-3200 units still need an
//     explicit "startDriver BL0937" once, so we include it here and on boot.
//   - MQTT host/user/password are set in Config -> MQTT (kept out of git).
//   - scheduleHADiscovery only fires once MQTT is connected.
//
// Equivalent one-liner for Config -> "Short startup command":
//   backlog startDriver NTP; startDriver BL0937; SetupEnergyStats 1 60 60 0; scheduleHADiscovery 10

startDriver NTP
startDriver BL0937
SetupEnergyStats 1 60 60 0
scheduleHADiscovery 10
