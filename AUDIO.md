# riva 上的音频

riva 的音频链路是：

```
PCM (MultiMedia1) → LPASS CDC RX2 → HPHR → AW8738 功放 (gpio124 使能) → 扬声器
```

codec 是 PM8937 的 WCD（`msm8916-wcd-digital` + `msm8916-wcd-analog`），功放是 `awinic,aw8738`。

## 1. ALSA 路由（不设就完全没声）

内核启动后 `MultiMedia1` 会报：

```
ASoC: no backend DAIs enabled for MultiMedia1, possibly missing ALSA mixer-based routing or UCM profile
```

需要手动把路由接上：

```sh
amixer -c 0 sset "PRI_MI2S_RX Audio Mixer MultiMedia1" on
amixer -c 0 sset "RX2 MIX1 INP1" RX2
amixer -c 0 sset "RDAC2 MUX" RX2
amixer -c 0 sset "HPHR" Switch
amixer -c 0 sset "Speaker" on
```

## 2. UCM 配置（麦克风必需）

发行版自带的 `alsa-ucm-conf` 里没有 riva，PipeWire 只能退回 `output:stereo-fallback`，**输入设备一个都看不到**。
把上游 [msm89x7-mainline/alsa-ucm-conf](https://github.com/msm89x7-mainline/alsa-ucm-conf) 的三个目录拷进 `/usr/share/alsa/ucm2/`：

- `conf.d/xiaomi-riva/xiaomi-riva.conf`
- `Xiaomi/riva/HiFi.conf`
- `codecs/msm8953-wcd/`（SpeakerHPHR / Speaker / Mic1 / Mic2 的 Enable/Disable 序列）

然后 `systemctl --user restart wireplumber pipewire pipewire-pulse`，声卡 profile 会变成 `HiFi (Mic1, Speaker)`，麦克风出现。

## 3. 音量：codec 没有暴露 mixer 控件

内核把 codec 的音量控件挂丢了（`amixer -c 0 scontrols` 里 1116 个控件，含 volume/gain 的 **0 个**），所以：

- PipeWire 滑块只能衰减，不能放大；
- 默认 0 dB 时扬声器声音很小。

绕过办法是直接写 codec 寄存器（`/dev/mem` 允许 MMIO）：基址 `0xc0f0000`，RX2 数字音量在 `0x07C`（s8，dB，范围 −84…+40）。写 `0x1E` = **+30 dB**。

麻烦在于 **codec 每次 DAPM 上电（也就是每次开始播放）都会把它复位回 0 dB**，所以要有个常驻进程在播放时写回。仓库里用两个 systemd 服务实现：

- `msm8916-audio-route.service`（oneshot）：开机等声卡出现，执行上面那串 `amixer`，再写一次 +30 dB；
- `msm8916-codec-gain.service`（常驻）：每 0.5 s 看一次 `/proc/asound/card0/pcm0p/sub0/status`，`state: RUNNING` 就把 `0x1E` 写回 RX1/RX2/RX3 音量寄存器。

两个脚本在 `/usr/local/sbin/msm8916-audio-init.sh` 与 `/usr/local/sbin/msm8916-codec-gain.py`。

## 4. 已知问题

- **GTK4 程序（如 GNOME 录音机）在 Adreno 308 上会整机卡死**：默认的 GL 渲染器会触发 GPU/DRM 的硬挂，看门狗复位。用 `GSK_RENDERER=cairo` 启动即可（可以写进 desktop 文件的 `Exec=env GSK_RENDERER=cairo gnome-sound-recorder`）。
- 功放 `AW8738` 的增益是硬件固定的（16.6 V/V），`awinic,mode` 只改功率上限，改不了音量。
- codec 每次播放都会把增益清零，所以必须靠常驻进程兜底；更干净的做法是修内核把 mixer 控件挂出来。
