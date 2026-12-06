# 让 riva 的 4G modem 在 mainline 下工作

riva 的 modem 是 Qualcomm 的 MSS（modem 子系统），固件在手机自己的 `modem` 分区里，由 postmarketOS 的 `msm-firmware-loader` 挂到 `/run/msm-firmware-loader/`。
内核用 `qcom-q6v5-mss` 把它当 remoteproc 拉起来，用户空间靠两个小服务配合：

- **`rmtfs`** —— 让 modem 读写自己的 EFS/NV 分区（`modemst1`、`modemst2`、`fsg`、`fsc`）；
- **`tqftpserv`** —— 通过 QFTP 把 MCFG 等固件文件喂给 modem。

两者缺一不可。缺 `rmtfs` 时 modem 会以每 41 秒一次的频率崩溃：

```
qcom-q6v5-mss 4080000.remoteproc: fatal error received:
  dog.c:1522:Watchdog detects stalled initialization
```

## 1. 安装

```sh
apt-get install -y --no-install-recommends rmtfs tqftpserv
systemctl enable rmtfs tqftpserv
```

## 2. 把 rmtfs 改成可写（关键）

发行版自带的 unit 是只读的（`/usr/bin/rmtfs -r -P -s`）。只读时 modem 拿不到也写不进 NV，射频起不来，表现为 `AT+CSQ` 永远是 `99,99`。

```sh
mkdir -p /etc/systemd/system/rmtfs.service.d
cat > /etc/systemd/system/rmtfs.service.d/writable.conf <<'EOF'
[Service]
ExecStart=
ExecStart=/usr/bin/rmtfs -P -s
EOF
systemctl daemon-reload && systemctl restart rmtfs
```

## 3. 给 tqftpserv 准备好固件目录

`tqftpserv` 按固定路径找 MCFG，而 `msm-firmware-loader` 把固件挂在 `/run/msm-firmware-loader/mnt/modem/image`，路径对不上，日志里会是：

```
tqftpserv: unable to open /readonly/firmware/image/modem_pr/mcfg/configs/mcfg_hw/mbn_hw.dig (2), reject
```

建一个 oneshot 服务把两条路径接起来（`tqftpserv` 二进制里内置的候选根都要覆盖）：

```sh
cat > /usr/local/sbin/readonly-firmware.sh <<'EOF'
#!/bin/sh
SRC=/run/msm-firmware-loader/mnt/modem/image
[ -d "$SRC" ] || exit 0
mkdir -p /firmware /lib/firmware /readonly/firmware /readonly/vendor/firmware_mnt
for p in /firmware/image /readonly/firmware/image /readonly/vendor/firmware_mnt/image; do
  [ -L "$p" ] || rm -rf "$p"
  ln -sfn "$SRC" "$p"
done
for p in /lib/firmware/modem_pr /readonly/firmware/modem_pr; do
  [ -L "$p" ] || rm -rf "$p"
  ln -sfn "$SRC/modem_pr" "$p"
done
EOF
chmod 755 /usr/local/sbin/readonly-firmware.sh

cat > /etc/systemd/system/readonly-firmware.service <<'EOF'
[Unit]
Description=Expose modem firmware where tqftpserv looks for it
After=msm-firmware-loader.service
Wants=msm-firmware-loader.service
Before=tqftpserv.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/readonly-firmware.sh
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload && systemctl enable --now readonly-firmware.service
systemctl restart tqftpserv
```

## 4. 启动 modem

```sh
echo start > /sys/class/remoteproc/remoteproc0/state
cat /sys/class/remoteproc/remoteproc0/state     # 应为 running
```

正常的话 `dmesg` 里会依次出现：

```
Booting fw image mba.mbn
MBA booted without debug policy, loading mpss
remote processor 4080000.remoteproc is now up
memshare: Got a request from unknown client (id=1, proc=0)
wwan wwan0: port wwan0at0 attached
```

此时 `/dev/wwan0at0`、`/dev/wwan0at1` 出现，`AT` 命令可用。

## 5. 激活 UIM 会话（SIM 才会 READY）

modem 起来后 SIM 默认还是 `+CME ERROR: SIM busy`，必须先给它开一个 provision 会话（相当于 postmarketOS 的 `msm-modem-uim-selection` 做的事）：

```sh
qmicli -d qrtr://0 --uim-change-provisioning-session=\
"session-type=primary-gw-provisioning,activate=yes,slot=1,\
aid=A0000000871002FF86FFFF89FFFFFFFF"
```

AID 从 `qmicli -d qrtr://0 --uim-get-card-status` 里抄，不同运营商的 USIM 可能不同。
成功之后：

```sh
echo -e 'AT+CPIN?\r' > /dev/wwan0at1     # +CPIN: READY
echo -e 'AT+CFUN=1\r' > /dev/wwan0at1    # 打开射频
```

> 重启 modem 这个会话就丢了，要重新执行一次。

## 6. 如果信号还是 99,99：重建 EFS

这是这台机器上最关键的一步。**安卓系统留下的 EFS 和 mainline 下的 modem 固件不兼容**，射频前端根本不上电，`AT+CSQ` 恒为 `99,99`、扫描不到任何小区、`ATI` 里连 IMEI 都没有。

**先备份**（`modemst1` 和 `modemst2` 各 4 MiB）：

```sh
mkdir -p /root/modem-backup
for p in modemst1 modemst2 fsg; do
  dd if=/dev/disk/by-partlabel/$p of=/root/modem-backup/$p.img bs=1M conv=fsync
done
dd if=/dev/disk/by-partlabel/fsc of=/root/modem-backup/fsc.img bs=1M conv=fsync
```

然后把 modem 的两块 NV 分区清零，让固件用 `fsg` 里的出厂数据重建：

```sh
echo stop > /sys/class/remoteproc/remoteproc0/state
systemctl stop rmtfs
dd if=/dev/zero of=/dev/disk/by-partlabel/modemst1 bs=1M count=4 conv=fsync
dd if=/dev/zero of=/dev/disk/by-partlabel/modemst2 bs=1M count=4 conv=fsync
systemctl start rmtfs
echo start > /sys/class/remoteproc/remoteproc0/state
```

重建成功后 `modemst1/2` 的哈希会变，`ATI` 里出现 IMEI，`AT+CSQ` 从 `99,99` 变成真实值（实测 `22,99` ≈ -73 dBm），`qmicli --nas-get-serving-system` 显示 `registered` 且 `PS: attached`。

回滚就是把备份 dd 回原分区，重启 modem。

## 7. 验证

```sh
qmicli -d qrtr://0 --dms-get-ids       # IMEI
# IMSI: 直接发 AT+CIMI
qmicli -d qrtr://0 --nas-get-serving-system
qmicli -d qrtr://0 --nas-network-scan
```

实测结果：IMEI `868028034457947`、IMSI `460028507058233`、注册在 CMCC（`MCC 460 / MNC 0`），`CS: attached` + `PS: attached`，`RSSI -71 dBm`、`RSRP -101 dBm`（LTE），扫网能同时看到 CMCC / UNICOM / CT。

激活 SIM 会话这一步已经脚本化为 `/usr/local/sbin/msm8916-modem-up.sh` + `msm8916-modem-up.service`（开机自动执行，不重启 remoteproc），AID 从 `--uim-get-card-status` 里 `Application ID:` 的下一行读。

## 8. 别反复 stop/start modem

`echo stop/start > /sys/class/remoteproc/remoteproc0/state` 用来重启 modem 是"安全"的，但**连续做几次之后 modem 会进入每 14 秒一次的崩溃循环**：

```
qcom-q6v5-mss 4080000.remoteproc: fatal error received:
  smd_dsm_memcpy.c:297:Invalid packet size 0
```

之后 AT 口读写返回 `输入/输出错误`，QRTR 上只剩两个服务。**恢复办法是整机重启**（新的 memshare 状态），而不是再 stop/start 一次。所以把它做成了开机自启的 `msm8916-modem-up.service`，只负责"等它起来 → 激活 SIM 会话"，不碰 remoteproc 状态。


### 还有一处未解：周期性崩溃

即使不去动 remoteproc，modem 也会在运行 5–10 分钟后崩一次：

```
qcom-q6v5-mss 4080000.remoteproc: fatal error received:
  smd_dsm_memcpy.c:297:Invalid packet size 0
```

恢复后 `state` 回到 `running`，但注册会掉成 `not-registered-searching`，需要再跑一次 `msm8916-modem-up.sh`。
一开始怀疑是 kernel 侧 `qcom_memshare` 对 modem 的请求回复了零长度包（dmesg 里有 `memshare: Got a request from unknown client (id=1, proc=0)`）。**这个假设已验证并否定了**：把 `qcom_memshare` 从内核命令行 blacklist 掉后，modem 无崩溃运行时间从约 277 秒延长到约 521 秒，之后仍然崩。

所以 DSM 零长度包不是 memshare 引起的，还得从 kernel 的 `qcom_smd` / diag 通道那条路径上找。

## 9. 已知限制

- **卡槽 2 不可用**：`-uim-switch-slot=2` 返回 `error (94): 'NotSupported'`，`-uim-sim-power-on=2` 返回 `error (26): 'NoEffect'`，这块 modem 固件只认 1 号槽。
- **语音未打通**：`CS: detached`，通话还需要 `q6voiced` 之类的语音通路。
- ModemManager 只有在 `wwan0` 出现之后才愿意接管（见第 11 节）；在此之前它报 `Failed to find a net port in the QMI modem`。

## 10. 崩溃后的自动恢复

因为周期性崩溃暂时治不了，加了两个 unit 让 4G"崩了也能自己回来"：

- `msm8916-modem-up.service`：开机等 modem 起来 → 读 AID → 激活 USIM 会话 → `AT+CFUN=1`；
- `msm8916-modem-watch.timer`（`OnBootSec=3min`、`OnUnitActiveSec=2min`）：每两分钟查一次 `--nas-get-serving-system`，一旦发现不是 `registered` 就再跑一遍上面的 bring-up。

实测崩溃后约两分钟内会自动恢复到 `registered`。

## 11. 移动数据（bam-dmux + DPM）

之前以为「riva 没有 IPA 节点所以数据永远不通」，**结论是错的**：这块 SoC 上数据根本不走 IPA，而是走 `bam-dmux`。

缺的那一步是 **DPM（Data Port Mapper）打开 bam-dmux 的数据端点**：

```bash
qmicli -pd qrtr://0 --dpm-open-port=hw-data-ep-type=bam-dmux,hw-data-ep-iface-number=1,hw-data-rx-id=1,hw-data-tx-id=1
# Successfully opened the port
```

这正是 postmarketOS 里 `msm-modem-wwan-port` 这个包干的事（源码见 pmaports `modem/msm-modem-wwan-port`）。执行后立刻出现 `wwan0` 网络接口（`<POINTOPOINT,NOARP>`），ModemManager 随即可以接管 modem：

```
mmcli -L
/org/freedesktop/ModemManager1/Modem/0 [QUALCOMM INCORPORATED] 0
```

建立承载：

```bash
mmcli -m any --simple-connect="apn=cmnet,ip-type=ipv4"
mmcli -b 0      # interface: wwan0 / address: 10.42.54.32 / prefix: 26 / gateway: 10.42.54.33
```

**关键坑**：ModemManager 只负责把 QMI 会话建起来，`simple-connect` 之后**不会**把地址写到 `wwan0` 上（`ip addr show wwan0` 还是空的）。需要自己把 bearer 里的 address/prefix/gateway 读出来配上去——这一步已经写成脚本：

- `tools/modem-data.sh`：确保 DPM 端口打开 → 等注册 → `mmcli --simple-connect` → 解析 bearer → `ip addr replace` + `ip route replace default ... metric 700`。
  - `metric 700` 比 Wi-Fi 的 600 大，所以**有 Wi-Fi 时走 Wi-Fi，Wi-Fi 断了 4G 自动顶上**。
  - 每次 modem 崩溃/重启后 `wwan0` 会消失，脚本会重新 `--dpm-open-port`。
- `modem-data.service`（oneshot，`After=ModemManager.service rmtfs.service`）+ `modem-data.timer`（`OnBootSec=25s`、`OnUnitActiveSec=30s`），每 30 秒自检一次。
- `/etc/NetworkManager/conf.d/99-modem-unmanaged.conf` 里把 `qrtr0` 设为 unmanaged，避免 NM 和脚本抢同一个 modem（NM 的 gsm 连接建出来的 bearer 是 `ipv4v6`，在这块 modem 上拿不到 IPv4 地址）。

实测：

```
$ curl --interface wwan0 --max-time 15 http://www.baidu.com/ -o /dev/null -w "%{http_code} %{time_total}s"
200 1.334930s
```

APN 默认 `cmnet`（中国移动），换卡时改 `/usr/local/sbin/modem-data.sh` 顶部的 `APN=` 或 `systemctl edit modem-data.service` 加环境变量即可。

## 12. DNS：关掉 Wi-Fi 还能上网的关键

只给手机配了 Wi-Fi 路由器的 DNS 时，**关掉 Wi-Fi 后所有域名解析都会失败**——此时 TCP 其实是通的（用 `curl --interface wwan0 https://www.baidu.com` 可以验证返回 200），但浏览器会显示「没有网络」。

另外，**运营商下发的 DNS 不一定可用**。这台机器实测（中国移动卡）：

| DNS | 结果 |
|---|---|
| 112.4.12.200（运营商下发） | 超时（即使加了到 wwan0 的直连路由也不回包） |
| 112.4.1.36（运营商下发） | 超时 |
| 223.5.5.5（阿里） | 正常，31 字节应答 |
| 119.29.29.29（DNSPod） | 正常，75 字节应答 |

做法：关掉 NetworkManager 的 DNS 管理，自己写一份静态清单。

```sh
cat > /etc/NetworkManager/conf.d/90-dns-none.conf <<'CONF'
[main]
dns=none
CONF

cat > /etc/resolv.conf <<'RESOLV'
# 本地静态文件（NM 设了 dns=none，不会再覆写）
nameserver 192.168.2.1      # Wi-Fi 时用路由器
nameserver 223.5.5.5        # 关掉 Wi-Fi 后靠这两个
nameserver 119.29.29.29
RESOLV
chmod 644 /etc/resolv.conf
systemctl reload NetworkManager
```

验证某个 DNS 是否真能走 4G（不影响默认路由，SSH 不会断）：

```sh
GW=$(ip route show dev wwan0 | awk '/via/{print $3; exit}')
ip route replace 223.5.5.5/32 via "$GW" dev wwan0
getent hosts www.baidu.com          # 或自己发一个 DNS 查询
ip route del 223.5.5.5/32
```
