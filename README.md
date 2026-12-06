# 红米 5A（riva）上的 Debian

Xiaomi Redmi 5A 的代号是 **riva**，SoC 是 Qualcomm **MSM8917**（Snapdragon 425）。
这个仓库保存的是让它在 **mainline Linux 内核**上跑起 **Debian + KDE Plasma** 的那套文件：预编译内核、initramfs、设备树、lk2nd 引导镜像，以及把这些打包成可刷写镜像的脚本。

它不是 Android，也不是 postmarketOS 发行版——引导链借用了 postmarketOS 的内核和 initramfs，用户空间是完整的 Debian。

## 当前可用状态

| 功能 | 状态 | 备注 |
| --- | --- | --- |
| 屏幕显示 | ✅ 可用 | 需要 lk2nd 先识别面板型号 |
| 触摸 | ✅ 可用 | 设备树里是 `edt,edt-ft5306` / `goodix,gt911` |
| Wi-Fi | ✅ 可用 | WCNSS，固件由手机自身的分区加载 |
| 桌面 | ✅ KDE Plasma + SDDM | 跑在 X11 上，Wayland 会话已禁用 |
| 声音 | ✅ 可用 | 扬声器要靠 codec 寄存器补丁（+30 dB）+ ALSA 路由；麦克风需要 riva 的 UCM 配置，详见 [AUDIO.md](AUDIO.md) |
| 蓝牙 | ✅ 可用 | `bluez` + `blueman`，记得 `systemctl enable --now bluetooth` |
| 4G 信号 / 注册 | ✅ 可用 | LTE 已注册（CS+PS attached），要 `rmtfs` 可写、`tqftpserv` 找得到固件、并让 modem 重建 EFS，详见 [MODEM.md](MODEM.md) |
| 移动数据（上网） | ❌ 不可用 | riva 的设备树里没有 IPA 节点，内核建不出 rmnet 数据通道 |
| 通知灯 | ✅ 可用 | AW2013（I²C 0x45），需要给 dtb 补节点，见「通知灯」一节 |
| 屏幕自动旋转 | ✅ 可用 | 读 IIO 缓冲 + xrandr，见「屏幕自动旋转」一节 |
| 通话 / GPS | ⚠️ 未验证 | QMI 已通；通话还需要 `q6voiced`，GPS 未测 |
| 摄像头 | ❌ 不可用 | mainline 的 riva 设备树里没有任何 camera 节点 |
| USB OTG | ❌ 不可用 | postmarketOS 对 riva 也标 Broken |

## 屏幕自动旋转

riva 的加速度计（`qcom-smgr-accel`）在 mainline 下能出数据，只是它只有 IIO 缓冲通道、没有
`in_accel_*_raw`，所以 `iio-sensor-proxy` 认不出它。仓库里带了一个小守护进程绕开这个限制：
直接读 `/dev/iio:device1` 的样本（stride 24 字节、比例 1/65536），平滑后调用
`xrandr --output DSI-1 --rotate ...`，同时把触摸屏（`generic ft5x06 (51)`）的
`libinput Calibration Matrix` 一起改掉，否则转完屏触摸会错位。

关于触摸矩阵有两个坑，都是实测踩出来的：

1. **真正生效的是 `libinput Calibration Matrix`（xf86-input-libinput 的私有属性），不是通用的 `Coordinate Transformation Matrix`。** 只写后者基本无效。
2. **两个属性都写会叠乘**（等于多转 180°）。所以脚本每次先把通用 CTM 置为单位矩阵，再写 libinput 那个。
3. `libinput Rotation Angle` 对坐标**没有**影响，设 90/270 也没用。

本机实测校准结果（`right` 已由真人验证“指哪点哪”，`left`/`inverted` 由 90° 步进推得，未逐一验证）：

| 显示方向 | libinput Calibration Matrix |
|---|---|
| `normal` | `1 0 0  0 1 0  0 0 1` |
| `right` | `0 1 0  -1 0 1  0 0 1` |
| `inverted` | `-1 0 1  0 -1 1  0 0 1` |
| `left` | `0 -1 1  1 0 0  0 0 1` |

如果换成别的面板/触摸 IC，这几个数要重测——把手机横过来，逐个候选试“指哪点哪”即可。

```bash
install -m 755 tools/auto-rotate.py /usr/local/sbin/auto-rotate.py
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
systemctl daemon-reload && systemctl enable --now auto-rotate.service
```

注意几点，都是开机/重启场景实测踩出来的：

1. **不要写 `After=graphical.target`。** 它和 `WantedBy=multi-user.target` 会构成 ordering cycle
   （`multi-user.target/stop` ← `graphical.target/stop` ← `auto-rotate.service/stop`），systemd
   为了打破循环会删掉关机的 stop 作业——表现为「重启后自动旋转就没了」。服务自己会等 X 就绪，
   不需要显式依赖图形目标。
2. `XAUTHORITY` 要指向**当前登录用户**的授权文件（root 也要读到它，否则 `xrandr` 报
   `Can't open display`）。
3. **开机那一刻 `buffer/enable` 写不进去。** 传感器驱动/ADSP 还没就绪时 `echo 1 > buffer/enable`
   会失败（`rc=1`，`/dev/iio:device1` 报「设备或资源忙」），等几秒或重启服务才能成功。旧写法把异常
   吞掉且不重试，于是进程活着但一个样本都收不到——「服务是 active，屏幕却永远不转」就是这个。
   现在的脚本会**写入后读回校验、最多重试 40 次**（每次 0.5 秒）。
4. 数据流中断（比如 ADSP 重启）时，脚本静默 5 秒就会关掉 fd、重新 enable、重开流。
5. 上次实例异常退出时缓冲区可能还停在 enable 状态，脚本启动时会先关再开，否则 `Device or resource busy`。

排查时先看这三样：

```bash
systemctl status auto-rotate --no-pager
cat /sys/bus/iio/devices/iio:device1/buffer/enable    # 应为 1
journalctl -u auto-rotate -b | grep -E "hb |rotated" # 每 60 秒一条 hb，转屏时一条 rotated
```

`hb g=9.8 orient=None` 里 `orient=None` 是正常的：手机平放时重力在 z 轴，按设计不转屏。

## 通知灯

红米 5A 的白色指示灯是一颗 **AW2013** LED 控制器，挂在 `i2c@78b6000`（blsp1_i2c2）的
**0x45** 地址上。内核侧是现成的（`CONFIG_LEDS_AW2013=m`），但**原厂/上游早期的设备树里没有这个
节点**，所以 `ls /sys/class/leds/` 里只有 `mmc0::`、`mmc1::`，看起来像"这台机器没有灯"。

把这个节点加进 dtb 就有了（`tools/add-led-node.sh` 会自动做这件事，含备份）：

```dts
&blsp1_i2c2 {                   /* i2c@78b6000 */
	led-controller@45 {
		compatible = "awinic,aw2013";
		reg = <0x45>;
		vcc-supply = <&pm8937_l10>;   /* 2.8 V */
		vio-supply = <&pm8937_l5>;    /* 1.8 V */
		#address-cells = <1>;
		#size-cells = <0>;

		led@0 {
			reg = <0>;
			led-max-microamp = <5000>;
			function = LED_FUNCTION_INDICATOR;
			color = LED_COLOR_ID_WHITE;
		};
	};
};
```

两个关键点，都是实测踩出来的：

1. **`vcc-supply` / `vio-supply` 必须有。** 芯片的供电要由驱动去开；用
   `/sys/bus/i2c/devices/i2c-0/new_device` 手工实例化时只能拿到 dummy regulator，芯片不上电，
   `i2cdetect` 在整个总线上都看不到 0x45（连同一总线上的 tps65132 也不回应），于是很容易误判成
   「硬件没有灯」。
2. 这是挂在 I²C 总线下的子节点，**探针失败不会影响开机**（最坏是灯不亮），但仍然建议先备份 dtb。

改完重启即可：

```bash
ls /sys/class/leds/                       # 应出现 white:indicator
echo 255 > /sys/class/leds/white:indicator/brightness
```

默认把它当**充电指示灯**用：插上充电器亮、拔掉灭。做法是一个两秒轮询的小服务（比 udev 规则可靠，
`power_supply` 的 `change` 事件不一定都会派发到 udev）：

```bash
cat > /usr/local/sbin/led-charging.sh <<'EOS'
#!/bin/sh
LED=/sys/class/leds/white:indicator
CHG=/sys/class/power_supply/bq256xx-charger/online
[ -e "$LED" ] || exit 0
printf none > "$LED/trigger" 2>/dev/null || true     # 有 trigger 时 brightness 会被它接管
prev=""
while :; do
	on=$(cat "$CHG" 2>/dev/null)
	if [ "$on" != "$prev" ]; then
		if [ "$on" = "1" ]; then echo 255 > "$LED/brightness"; else echo 0 > "$LED/brightness"; fi
		prev="$on"
	fi
	sleep 2
done
EOS
chmod 755 /usr/local/sbin/led-charging.sh

cat > /etc/systemd/system/led-charging.service <<'EOS'
[Unit]
Description=Notification LED as charging indicator
After=multi-user.target
[Service]
Type=simple
ExecStart=/usr/local/sbin/led-charging.sh
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
EOS
systemctl daemon-reload && systemctl enable --now led-charging.service
```

充电状态来自 `bq256xx-charger`：`/sys/class/power_supply/bq256xx-charger/online`（1=插着）。

想换成别的效果也很简单：

- 呼吸灯：`echo heartbeat > /sys/class/leds/white:indicator/trigger`（先把上面的服务停掉，否则会被它改回 `none`）；
- 可用触发器：`cat /sys/class/leds/white:indicator/trigger` 会列出全部（`heartbeat`、`timer`、
  `mmc0`、`usb-gadget`、`kbd-capslock` 等）；亮度范围 0–255。

## 硬件

- SoC：Qualcomm MSM8917（Snapdragon 425），4×Cortex-A53 @1.4 GHz，Adreno 308
- 屏幕：5.0 英寸 720×1280
- 架构：arm64（aarch64）
- 摄像头：riva 不同批次混用 s5k3l8 / ov13855 / ov5675 / gc5025 / ov8856 / s5k5e8，**具体型号看批次**，而且 mainline 没有驱动

> 旧版 README 把摄像头写成 OV13850（13MP）/ OV5648（5MP）——这两个型号在 riva 的资料里都不存在，已改正。

## 引导链

```
boot 分区               lk2nd.img
   │                    (初始化屏幕、识别面板、提供 boot 菜单)
   ▼
userdata 里的 p1        /extlinux/extlinux.conf
   │                    KERNEL /vmlinuz  INITRD /initramfs  FDTDIR /dtbs
   ▼
vmlinuz + initramfs + msm8917-xiaomi-riva.dtb
   ▼
postmarketOS initramfs   用 pmos_boot_uuid / pmos_root_uuid 找分区
   ▼
userdata 里的 p2  =  Debian rootfs  →  SDDM  →  KDE Plasma (X11)
```

几个关键点：

1. **lk2nd 不能省。** riva 有四种面板（`hx8394f-boe`、`ili9881c-ebbg`、`ili9881c-ebbgdjn`、`ili9881c-tianma`），lk2nd 负责探测是哪一块并从 `lk2nd,dtb-files` 里选对应的 dtb。不走 lk2nd，mainline 内核选不到面板，开机就是黑屏。
2. **内核与 initramfs 来自 postmarketOS，根文件系统是 Debian。** pmOS 的 initramfs 支持把根分区换成别的发行版，它只负责找到 `pmOS_root` 分区、挂载、`switch_root`。
3. **initramfs 不认识 Debian 的引导方式。** 内核参数里的 `pmos_boot_uuid` / `pmos_root_uuid` / `force_partition_resize=y` 都是 pmOS initramfs 的参数；`force_partition_resize=y` 会把根分区撑满整块存储。

## 内核

`boot/vmlinuz` 是 gzip 压缩的 arm64 Image，解压后版本串是：

```
Linux version 7.0.9-msm89x7 (pmos@build) (Alpine clang version 22.1.3, LLD 22.1.3)
#1-postmarketOS SMP PREEMPT Sat May 30 06:21:09 UTC 2026
```

也就是 postmarketOS 用 Alpine clang 编的 mainline 内核，源码在 [msm89x7-mainline/linux](https://github.com/msm89x7-mainline/linux)，配置见 `pmOS/linux-postmarketos-qcom-msm89x7/config-postmarketos-qcom-msm89x7.aarch64`。

`pmOS/` 下的四个 APKBUILD 是当时从 postmarketOS 拷下来的打包配方，里面内核写的是 6.19.5，**实际用的是 7.0.9**，以 `boot/vmlinuz` 里的版本串为准。

## 仓库内容

```
├── boot/
│   ├── vmlinuz                        # 压缩内核（arm64 Image.gz）
│   ├── initramfs                      # postmarketOS initramfs
│   ├── initramfs-extra                # initramfs 的第二个 cpio（udev / plymouth / 分区 resizer）
│   └── dtbs/msm8917-xiaomi-riva.dtb   # 设备树
├── pmOS/                              # 当时参考的 postmarketOS 打包配方（device / firmware / kernel / soc）
├── lk2nd.img                          # lk2nd-msm8952 编译产物，刷进 boot 分区
├── build.sh                           # 把 boot/ + rootfs/ 打成整盘镜像（需要 root）
├── LICENSE
└── README.md
```

## 从零打包镜像

`build.sh` 只做最后一件事：把 `boot/` 里的内核、initramfs、设备树和一份现成的 Debian rootfs 打成一块磁盘镜像。

需要准备：

- `boot/`：仓库里已有，不用动
- `rootfs/`：**不在仓库里**，是一个装好的 Debian arm64 根文件系统。用 debootstrap 生成：

  ```bash
  sudo debootstrap --arch=arm64 --foreign trixie rootfs https://mirrors.tuna.tsinghua.edu.cn/debian/
  sudo cp /usr/bin/qemu-aarch64-static rootfs/usr/bin/
  sudo chroot rootfs /debootstrap/debootstrap --second-stage
  # 进 chroot 配好 apt 源、root 密码、/etc/fstab（只保留 boot 分区那一行）、网络
  ```

  注意：**rootfs 里不要装内核包和引导器**，内核由 `boot/` 提供，引导由 lk2nd 负责。
- root 权限（要用 `losetup` / `parted` / `mkfs`）

然后：

```bash
sudo bash build.sh
```

产出 `debian-riva.img`：

- p1：ext2，300 MB，label `pmOS_boot`，带 boot 标志；里面放 `vmlinuz`、`initramfs`、`initramfs-extra`、`dtbs/`、`extlinux/extlinux.conf`
- p2：ext4，占满镜像剩余空间，label `pmOS_root`，就是 `rootfs/` 的内容

镜像总大小 ≈ `rootfs/` 已用空间 + 500 MB，**不会**预先占满 userdata（详见下面「第一次开机会扩容」）。

`extlinux/extlinux.conf` 由脚本生成，内容是：

```
KERNEL /vmlinuz
INITRD /initramfs
FDTDIR /dtbs
APPEND pmos_root_uuid=<p2 的 UUID> pmos_boot_uuid=<p1 的 UUID> rootwait rw console=ttyMSM0,115200 force_partition_resize=y quiet
```

## 刷入

两条命令，注意**系统镜像刷的是 `userdata`，不是 `boot`**：

```bash
fastboot flash boot      lk2nd.img
fastboot flash userdata  debian-riva.img
fastboot reboot
```

`debian-riva.img` 是一整块磁盘镜像（MBR + `pmOS_boot` ext2 300 MB + `pmOS_root` ext4），直接塞进 `userdata` 分区，等于在 userdata 里套了一块"盘"。能这么干是因为两边都认嵌套分区：

- **lk2nd 侧**：它会把物理分区再扫一层分区表（`bio_publish_subdevice()` 发布 `wrp0pN`，随后对每个分区调 `partition_publish()`），于是 userdata 里面的 `pmOS_boot` 也成了一个块设备。lk2nd 遍历所有分区、逐个试挂 ext2，在 p1 上找到 `/extlinux/extlinux.conf`，按里面的 `KERNEL` / `INITRD` / `FDTDIR` 加载内核。
- **内核侧**：pmOS initramfs 会把这种"分区里还有分区表"的分区重新 `losetup --partscan` 当磁盘用（代码里叫 subpartition），在里面认出 `PMOS_ROOT` 再挂载、`switch_root` 进 Debian。内核参数里的 `pmos_root_uuid` / `pmos_boot_uuid` 就是这个镜像里两个分区的 UUID（每次 `build.sh` 都会重新生成）。

### 第一次开机会扩容

镜像只有几个 GB，`userdata` 有十几个 GB。`force_partition_resize=y` 让 pmOS initramfs 在第一次启动时把**内层**分区表扩到整块 userdata：

```
init_functions_2nd.sh: resize_root_partition()
  # Always resize if using subpartitions, which means the partition is
  # stored as a nested GPT inside another partition. In this case we want
  # to resize the GPT so the inner root partition can make use of all the
  # available space.
```

这一步当时出过问题：扩容没跑通，根分区停在镜像原本的 4 GB，剩下的空间全用不上，KDE 一登录就卡死（磁盘写满）。如果复现，进系统后手动补：

```bash
findmnt /                          # 先看根挂在哪个 loop 上，例如 /dev/loop0p2
sudo parted /dev/loop0 resizepart 2 100%
sudo resize2fs /dev/loop0p2
```

更省事的办法是别依赖扩容：把桌面环境提前装进 `rootfs/` 再跑 `build.sh`，镜像本身就够大。

## 刷完之后

镜像里是干净的 Debian 13（trixie）+ Xorg，**没有桌面环境**——dpkg 里一共 367 个包，只有 `xorg` 那一套，`plasmashell`、`sddm` 都不存在。KDE 是刷完机、进系统之后在设备上装的。

但**关 Wayland 的那份 SDDM 配置是提前放进镜像里的**，因为这件事必须赶在装 KDE 之前做。文件是 `/etc/sddm.conf.d/10-x11.conf`：

```ini
[General]
DisplayServer=x11

[Wayland]
Enable=false
```

它不属于任何 Debian 包，`apt install` 不会覆盖它；换成 LXQt、XFCE 这类只支持 X11 的桌面也一样能直接用。反过来，如果等装完桌面再手写，第一次登录很可能先进 Wayland 会话——在 Adreno 308 上表现是黑屏一下、退回登录界面。

装桌面：

```bash
sudo apt install kde-plasma-desktop sddm
sudo systemctl enable sddm
cat /etc/sddm.conf.d/10-x11.conf    # 确认配置还在
```

自己重新打 rootfs 的话，记得把这份配置提前写进去，别等装完 KDE 再补。

## 已知问题

- 摄像头没有驱动，设备树里也没有 camera 节点，别指望。
- Plasma Wayland 会话不可用，只能走 X11。
- USB OTG 未通（pmOS 对 riva 同样标 Broken）。
- 面板有四个批次，换一台机器可能需要重新确认 lk2nd 是否认到了正确的那块。
- 第一次开机的自动扩容不一定成功（当时根分区停在了 4 GB，KDE 一用就卡死），补救办法见「刷入」一节。

## 关于已删除的红米 2 内容

这个仓库的第一个提交（2026-07-26，一次性上传 8 万多个文件）里混进了一整套**红米 2（wt88047 / MSM8916）**的 Linux 6.6 内核工程，与红米 5A 无关，现已全部删除：

| 删掉的东西 | 它其实是什么 |
| --- | --- |
| `linux-6.6/`（80400 个文件） | 原版 Linux 6.6.0 内核树；唯一被改过的是 `arch/arm64/boot/dts/qcom/msm8916-wingtech-wt88047.dts`（红米 2 的设备树），被加了 OV8865/OV2680 摄像头的调压器和 pinctrl，目录里还留着这次改动的 `.bak` 和 `.rej` |
| `dt.img` | 红米 2 的设备树镜像：内部是 `qcom,msm8916-qrd-skum`，声卡节点 `msm8x16-wt88047-snd-card`，没有任何 msm8917 的 compatible |
| `config.gz` | 红米 2 的内核配置：`CONFIG_MSM_GCC_8916=y`、`CONFIG_PINCTRL_MSM8916=y`，而 `# CONFIG_MSM_GCC_8917 is not set` |
| `ramdisk.gz` | Android ramdisk，既不是 pmOS 的也不是 Debian 的 |
| `mkimg.py` / `Makefile` | 打 Android boot.img 的脚本；`Makefile` 缺省还会去找一个仓库里并不存在的 `config_redmi2.gz` |
| `modules/` | msm8916/qdsp6 的音频、CAMSS overlay 等内核模块源码 |

留着它们最危险的地方：`make all` 打出来的 `boot_new.img` 里是 **6.6 的内核 + 红米 2 的设备树**，照旧版 README 刷进 5A 只会黑屏，严重的话要进 9008。

## 致谢

- [postmarketOS](https://postmarketos.org/) 与 [msm89x7-mainline](https://github.com/msm89x7-mainline)——内核、initramfs、lk2nd、设备树
- Barnabás Czémán 等 upstream 作者，mainline 的 msm8917/riva 支持是他们做的
- lk2nd、Linux mainline

## 许可证

Linux 内核及 `boot/` 下的二进制产物为 GPL-2.0，其余脚本同许可，见 [LICENSE](LICENSE)。
