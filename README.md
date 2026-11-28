# INPHIC V2 / YU 鼠标 Linux 原生配置工具

这个目录里的 Windows 安装包 `INPHIC YU_SetupV2.2.11.exe` 不是传统的内核
`.sys` 驱动。拆开后可以看到：

- 安装包是 Inno Setup；
- 主体是 **Electron 11** 前端 + **Go** 后端；
- 后端通过 `github.com/karalabe/hid` 访问厂商 HID 集合；
- 设备是标准 HID：接收器 `32c2:0027`，厂商接口使用
  `Usage Page 0xFF0F / Usage 0x0001 / Report ID 0x0E`。

所以 Linux 下**不需要写内核模块**：鼠标移动/按键继续由内核的 `usbhid`
处理，只需要在用户态复刻配置命令。这个目录里有：

- **GTK4 图形面板**：`./inphic-linux-gui`
- **命令行工具**：`./inphic-linux`

图形面板预览（当前实测设备 A9）：

![设备概览](docs/panel-overview-v060.png)

无线轮询率对应的灯条颜色：

![轮询灯条颜色](docs/panel-rate-colors-v060.png)

DPI 档位灯条颜色：

![DPI 灯条颜色](docs/panel-dpi-colors-v060.png)

性能设置与 DPI 切换气泡：

![DPI 切换气泡](docs/panel-osd-v030.png)

原版 A9 鼠标热点与按键绑定面板：

![按键绑定](docs/panel-buttons-v052.png)

键盘输入捕获：

![键盘输入捕获](docs/panel-buttons-keyboard-v061.png)

其他截图：`docs/panel-performance-v030.png`、`docs/panel-advanced-v100.png`、
`docs/panel-macros-v040.png`、`docs/panel-about-v030.png`、`docs/panel-disconnected-v030.png`。

## 已经移植的功能

图形面板：

- 深色游戏风格侧边栏和页面；
- 设备概览：型号、固件、当前 DPI、USB/无线轮询率；
- 设备概览鼠标灯条默认显示当前 DPI 档位色：1 红、2 绿、3 蓝、4 紫、5 黄、6 青蓝；
- DPI 或物理 DPI 键变化时显示 DPI 颜色；轮询率变化时切换为轮询颜色，再用 DPI 键会切回档位色；
- 轮询灯条颜色：125 Hz 绿色、250 Hz 青蓝色、500 Hz 黄色、1000 Hz 红色；
- 性能设置：DPI 档位读写、USB/无线轮询率写入；
- DPI 切换气泡：右下角显示当前 DPI、档位和进度条；
- DPI 变化同时发送原生桌面通知，面板右上角信息按钮和性能页按钮可直接测试；
- DPI 热检测使用鼠标按键事件触发 + 100ms 兜底轮询；实测单次 0x60 往返约 3.6–4.0ms，事件路径通常低于 20ms；
- 高级设置：无线/蓝牙休眠、超低延迟、超低功耗、波纹控制、移动唤醒、直线修正、静音高度，写入后回读确认；
- 高级设置包含“开机自动启动”开关，首次安装默认开启，可随时关闭；
- 按键绑定：复刻原版 A9 鼠标热点图和功能面板，支持鼠标功能、快捷功能、键盘组合、多媒体映射；侧键实际写入事件已在 A9 真机验证；
- 键盘类绑定可直接点击输入框后按下按键或组合键，支持 Ctrl/Shift/Alt/Win 组合；
- 按键写入前自动备份完整 4 KB 配置 Flash，写入后回读校验，失败自动恢复；
- 按键写入后发送原版 `0e 60 80 00` 特殊命令，让固件立即重载新映射；
- 应用 logo、窗口图标、A9 鼠标图和按键热点图均来自原安装包；
- 宏编程：本地宏组/宏步骤编辑、保存和 `.mmf` 文件结构，硬件宏 Flash 写入暂未开放；
- 没有设备时显示未连接页，并提供“演示模式（仅预览）”；
- 设备图片按 ModelID 自动匹配（没有图片时使用通用鼠标图）。

命令行后端：

- 自动找到接收器的厂商 HID 接口（`/dev/hidraw*`）；
- 读取鼠标型号 ID、固件版本、接收器型号和当前 DPI 档位；
- 读取和写入 DPI（使用安装包内的型号 DPI 表，已实测通过）；
- 设置 USB / 无线轮询率（已实测通过）；
- 读写高级设置（A9 真机逐项写入/回读冒烟测试通过）；
- 读取和写入 A9 按键表（4 个配置层，每层 12 个 16 位映射槽）；
- 原始 16 字节报告收发，便于继续验证未封装的命令；
- 列出安装包内 41 个 INPHIC 型号。

尚未开放：固件升级、硬件宏 Flash 写入和完整 Flash 配置导入导出。
宏本地编辑已完成，但宏绑定不会未经确认写入鼠标 Flash。

## 环境

- Ubuntu / Debian / 其他使用 systemd-udev 的发行版；
- Python 3.10+；
- 命令行不需要 pip 依赖；
- 图形面板需要 GTK4 / libadwaita，Ubuntu 上通常已安装；若缺失：

```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gdkpixbuf-2.0
```

## 安装 udev 权限规则

把规则复制到系统目录后重新加载，并重新插拔接收器：

```bash
sudo cp inphic_linux/udev/70-inphic-v2.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

如果你的桌面会话不是通过 systemd-logind 登录的，规则里的 `TAG+="uaccess"`
可能不生效；此时可以把当前用户加入 `input` 组，或临时执行：

```bash
sudo chmod a+rw /dev/hidrawX
```

## 安装到用户目录（可选）

不安装也可以直接在目录里运行 `./inphic-linux-gui` 或 `./inphic-linux`。
想从应用菜单启动时：

```bash
./install.sh
# 如果 ~/.local/bin 不在 PATH，把它加入 PATH
```

安装脚本会写：

- `~/.local/bin/inphic-linux`
- `~/.local/bin/inphic-linux-gui`
- `~/.local/share/applications/io.github.inphic.linux.desktop`
- `~/.local/share/icons/hicolor/256x256/apps/io.github.inphic.linux.png`

之后在 GNOME 应用菜单里搜索“INPHIC 控制面板”即可。

协议细节见 [PROTOCOL.md](PROTOCOL.md)。

## 测试

第一次测试请按 [TESTING.md](TESTING.md) 的顺序来：先 `--demo` 看界面，再安装 udev 规则做
只读检测，最后才写入。单纯收集环境信息可以运行：

```bash
./test-report.sh
```

如果权限还没配置，可以直接运行受限 root 测试脚本：

```bash
sudo ./root-test.sh
```

它只安装 udev 规则并做只读检测，不会写入鼠标设置。

## 使用图形面板

直接启动：

```bash
./inphic-linux-gui
```

没有接收器时会显示“未检测到接收器”。想先看界面，不访问硬件：

```bash
./inphic-linux-gui --demo
```

面板底部有“应用当前设置”按钮；DPI、轮询率和高级选项分别在对应页面调整。
“按键绑定”页右侧选择功能后约 0.6 秒会自动写入当前配置层；也可以点击“应用按键绑定”立即写入。
鼠标上的 DPI 键切换档位时，面板右下角会显示 DPI 气泡，同时发送系统通知。
面板右上角的信息按钮（或性能页的“测试 DPI 气泡 + 系统通知”）可以直接触发气泡和通知，不依赖鼠标按键。演示模式只会修改内存里的预览值，不会写硬件。

## 使用命令行

先检查设备：

```bash
./inphic-linux doctor
./inphic-linux info
```

如果 `doctor` 找到了 `32c2:0027` 的 hidraw，但 `info` 打不开，就是权限问题。

列出支持型号：

```bash
./inphic-linux models
```

读取 DPI：

```bash
./inphic-linux dpi-get
```

写入 DPI 档位；不写传感器值时可先用 `--dry-run` 查看报告：

```bash
./inphic-linux set-dpi --dry-run --model 0x00710107 800 1600 2400 3200 4800 12800
./inphic-linux set-dpi 800 1600 2400 3200 4800 12800
```

A9 实测协议为 `0e 62 80 <8 个 sensor value>`；写入后 `dpi-get` 立即回读新值。

设置轮询率（125/250/500/1000 Hz）：

```bash
./inphic-linux set-rate --rate 1000
./inphic-linux set-rate --usb 1000 --wireless 500
```

设置 4 个可切换 DPI 档位（档位编号 1..8）：

```bash
./inphic-linux set-levels --levels 1,2,3,4
```

高级选项：

```bash
./inphic-linux set-advance --wl-deep-sleep 1 --wl-primary-sleep 2
./inphic-linux set-advance --line-correct
```

开机自启动：

```bash
./inphic-linux autostart status
./inphic-linux autostart on
./inphic-linux autostart off
```

自启动项写入 `~/.config/autostart/io.github.inphic.linux.desktop`。安装脚本在
首次安装时默认开启，但不会覆盖用户已经关闭的状态。

读取和写入按键绑定：

```bash
./inphic-linux buttons-get --json
./inphic-linux buttons-backup
./inphic-linux buttons-set --dry-run --bindings 3=0x50B6,4=0x50B5
./inphic-linux buttons-set --yes --bindings 3=0x50B6,4=0x50B5
```

按键槽位采用原版 `LogicCode/LocationCode`：左键 `0`、右键 `1`、中键 `2`、
后退 `3`、前进 `4`、DPI 循环 `7`、滚轮上 `8`、滚轮下 `9`。每次写入都会在
`~/.local/share/inphic-linux/backups/buttons/` 保存完整 4 KB Flash 备份。

原始报告收发：

```bash
# 读取型号信息
./inphic-linux raw 0e21

# 不打开设备，只显示报告
./inphic-linux set-rate --dry-run --rate 1000
```

`--dry-run` 可以放在子命令后面，也可以放在最前面。

## 关于 “2V 探索版”

安装包内部的编译路径是 `smurfs-go_INPHIC-V2`，说明它是 INPHIC V2 系列
的通用配置程序。程序不按商品名选择配置，而是读取鼠标回报的 4 字节
ModelID，再匹配安装包里的 41 个型号表。因此第一次使用时请先运行：

```bash
./inphic-linux info
```

如果型号显示为空或未知，把 `info --raw` 的输出保留下来，可以据此补充型号表。

## 验证状态

本工具的协议来自对安装包内 Go 后端的静态分析：

- 输出报告固定 16 字节（`0E` + 15 字节）；
- 输入报告固定 32 字节（`0E` + 31 字节）；
- 超时 100–500 ms，失败重试 3 次；
- 从 Go 二进制中定位到的命令：`0x20`、`0x21`、`0x50`、`0x52`、`0x53`、
  `0x5F`、`0x60`、`0x61`、`0x62`、`0x63`。
- DPI 写入使用 `0x62 / 0x80` 子命令，已在 A9 真机上验证：写入后 `dpi-get`
  回读值立即变化；已测试写入并恢复原值。
- `0x62` 的 byte 2 是 SensorID，不是当前 DPI；当前 DPI 由 `0x60` 的
  `DPILevels[Mode]` 计算，面板已按该逻辑修正。

建议的首次验证顺序：`doctor` → `info` → `dpi-get` → 图形面板检查
→ `set-rate --dry-run` → `set-rate`（只改轮询率）→ `set-dpi`（记录并恢复原值）。
写入前建议记录原始设置，且不要用它刷固件。

图形面板的写入按钮调用同一套协议实现，因此同样建议先确认 `doctor` / `info`
正常，再在面板里点击应用。
