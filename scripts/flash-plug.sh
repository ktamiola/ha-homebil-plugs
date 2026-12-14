#!/usr/bin/env bash
#
# Launch tuya-cloudcutter to OTA-flash OpenBeken onto a Hombli HBSS-3200,
# inside a persistent tmux session so a dropped SSH session can't kill it.
#
# Run ON the flashing host (evox2). Prerequisites (see docs/RUNBOOK.md):
#   - tuya-cloudcutter cloned in ~/tuya-cloudcutter, container image built
#   - a dedicated AP-mode USB Wi-Fi adapter (NOT the host uplink)
#   - loginctl enable-linger "$USER"   (so tmux survives SSH disconnects)
#
# Usage:
#   ADAPTER=wlx105a957e6e84 ./flash-plug.sh
#
# Then put the plug in AP (slow-blink) mode. Watch with:
#   tmux attach -t cc        (or: tmux capture-pane -t cc -p | tail -n 40)
#
set -euo pipefail
ADAPTER="${ADAPTER:?set ADAPTER to the dedicated USB Wi-Fi interface, e.g. wlx...}"
PROFILE="${PROFILE:-hombli-hbss-3109-smart-socket-v1.3.5}"   # 3200 shares 1.3.5 fw
FIRMWARE="${FIRMWARE:-OpenBK7231T_UG_1.18.322.bin}"
CC_DIR="${CC_DIR:-$HOME/tuya-cloudcutter}"

cat > "$HOME/cc-flash.sh" <<EOF
#!/usr/bin/env bash
cd "$CC_DIR"
exec sudo ./tuya-cloudcutter.sh -w "$ADAPTER" -p "$PROFILE" -f "$FIRMWARE"
EOF
chmod +x "$HOME/cc-flash.sh"

command -v tmux >/dev/null || sudo apt-get install -y tmux
tmux kill-session -t cc 2>/dev/null || true
tmux new-session -d -s cc -x 200 -y 50
tmux send-keys -t cc "$HOME/cc-flash.sh" Enter
echo "Flash started in tmux session 'cc'."
echo "Put the plug in AP (slow-blink) mode near the adapter, keep it there."
echo "Follow progress: tmux attach -t cc"
