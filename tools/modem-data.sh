#!/bin/sh
# Keep a 4G data session up on the Xiaomi Redmi 5A (MSM8917, bam-dmux + ModemManager).
set -u

APN="${APN:-cmnet}"
IFACE=wwan0
DPM_ARGS="hw-data-ep-type=bam-dmux,hw-data-ep-iface-number=1,hw-data-rx-id=1,hw-data-tx-id=1"
ROUTE_METRIC="${ROUTE_METRIC:-700}"
log() { echo "modem-data: $*"; }

qmi() { qmicli -d qrtr://0 "$@" 2>/dev/null; }

# 1) the bam-dmux data port creates the wwan netdev; it is lost on modem restart
if [ ! -e "/sys/class/net/$IFACE" ]; then
	qmicli -pd qrtr://0 --dpm-open-port="$DPM_ARGS" >/dev/null 2>&1 || true
	sleep 3
fi
[ -e "/sys/class/net/$IFACE" ] || exit 1

# 2) already configured and working? nothing to do
if ip -4 addr show "$IFACE" 2>/dev/null | grep -q 'inet '; then
	exit 0
fi

# 3) wait for network registration (the watchdog restarts the modem on crashes)
i=0
while [ "$i" -lt 30 ]; do
	state=$(qmi --nas-get-serving-system | sed -n "s/.*Registration state: '\([a-z-]*\)'.*/\1/p" | head -n1)
	[ "$state" = "registered" ] && break
	i=$((i + 1))
	sleep 4
done
[ "${state:-}" = "registered" ] || { log "not registered (${state:-unknown})"; exit 1; }

# 4) ask ModemManager for an IPv4 bearer (it talks QMI over QRTR)
mmcli -m any --simple-connect="apn=$APN,ip-type=ipv4" >/dev/null 2>&1 || true
sleep 4

# 5) read the bearer parameters back and apply them ourselves: MM sets up the
#    QMI connection, but the address has to be pushed onto wwan0
for b in $(mmcli -m any 2>/dev/null | grep -oE '/Bearer/[0-9]+' | grep -oE '[0-9]+$'); do
	info=$(mmcli -b "$b" 2>/dev/null)
	case "$info" in *"ip type: ipv4"*) ;; *) continue ;; esac
	addr=$(echo "$info" | awk -F': *' '/address/{print $2; exit}')
	pfx=$(echo "$info" | awk -F': *' '/prefix/{print $2; exit}')
	gw=$(echo "$info" | awk -F': *' '/gateway/{print $2; exit}')
	dns=$(echo "$info" | awk -F': *' '/dns/{print $2; exit}')
	[ -n "${addr:-}" ] && [ -n "${gw:-}" ] || continue

	ip link set "$IFACE" up
	ip addr replace "$addr/$pfx" dev "$IFACE"
	ip route replace default via "$gw" dev "$IFACE" metric "$ROUTE_METRIC"

	if command -v resolvectl >/dev/null 2>&1 && resolvectl status >/dev/null 2>&1; then
		# shellcheck disable=SC2086
		resolvectl dns "$IFACE" $(echo "$dns" | tr ',' ' ') >/dev/null 2>&1 || true
	fi

	log "up $addr/$pfx gw $gw dns $dns"
	exit 0
done

log "no IPv4 bearer"
exit 1
