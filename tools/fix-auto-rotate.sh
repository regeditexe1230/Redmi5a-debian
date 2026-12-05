#!/bin/sh
# Install (or repair) the accelerometer auto-rotate service on the Redmi 5A.
# Usage: curl -fsSL <raw url> | sudo bash
set -e
RAW=https://raw.githubusercontent.com/regeditexe1230/Redmi5a-debian/main
TMP=$(mktemp)

echo "== 1/3 下载 auto-rotate.py =="
if curl -fsSL -o "$TMP" "$RAW/tools/auto-rotate.py"; then
	echo "curl ok: $(wc -c < "$TMP") bytes"
elif command -v wget >/dev/null && wget -qO "$TMP" "$RAW/tools/auto-rotate.py"; then
	echo "wget ok: $(wc -c < "$TMP") bytes"
else
	echo "!! 下载失败：手机无法访问 raw.githubusercontent.com（换 ghfast.top 镜像）"
	if curl -fsSL -o "$TMP" "https://ghfast.top/$RAW/tools/auto-rotate.py"; then
		echo "mirror ok: $(wc -c < "$TMP") bytes"
	else
		echo "!! 镜像也失败，终止"; exit 1
	fi
fi
if ! grep -q 'def screen_rot' "$TMP"; then
	echo "!! 下载到的脚本不是新版（缺 screen_rot），终止"; exit 1
fi
install -m 755 "$TMP" /usr/local/sbin/auto-rotate.py
rm -f "$TMP"

echo "== 2/3 写开机自启服务 =="
cat > /usr/local/sbin/auto-rotate-run.sh <<'EOS'
#!/bin/sh
export DISPLAY=:0
export XAUTHORITY=/home/kali/.Xauthority
exec /usr/bin/python3 /usr/local/sbin/auto-rotate.py
EOS
chmod 755 /usr/local/sbin/auto-rotate-run.sh

cat > /etc/systemd/system/auto-rotate.service <<'EOS'
[Unit]
Description=Rotate the DSI panel with the accelerometer
ConditionPathExists=/dev/iio:device1

[Service]
Type=simple
ExecStart=/usr/local/sbin/auto-rotate-run.sh
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOS

systemctl daemon-reload
systemctl enable auto-rotate >/dev/null 2>&1 || true
systemctl restart auto-rotate
sleep 20

echo "== 3/3 结果 =="
printf 'auto-rotate: %s / %s\n' "$(systemctl is-enabled auto-rotate 2>&1)" "$(systemctl is-active auto-rotate 2>&1)"
journalctl -u auto-rotate -b -n 14 --no-pager 2>/dev/null | tail -6

echo "== 附：SSH 排查用的系统状态 =="
for u in ssh dbus systemd-logind systemd-journald; do
	printf '%-18s active=%s enabled=%s\n' "$u" "$(systemctl is-active $u 2>&1)" "$(systemctl is-enabled $u 2>&1)"
done
echo "procs=$(ps -e --no-headers | wc -l) load=$(cut -d' ' -f1-3 /proc/loadavg)"
echo "--- sessions ---"
loginctl list-sessions --no-legend 2>&1 | head -6
echo "--- recent errors ---"
journalctl -b -p err --no-pager 2>&1 | tail -8
echo "== done =="
