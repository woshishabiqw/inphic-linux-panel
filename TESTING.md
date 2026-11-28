# 测试步骤

## 当前测试基线（2026-11-27，真实设备）

已验证：

- 单元测试 33/33 通过（协议、宏、按键映射、键盘输入捕获、映射重载、自启动、轮询与 DPI 灯条图片资源）；
- GTK4 面板能读取真实设备并生成页面截图；
- 接收器：`/dev/hidraw4`，`32c2:0027`，报告描述符匹配；
- 鼠标：`0x00710107` / **A9**，固件 `0xE102`；
- 接收器型号：`0x01660003`，固件 `0x0602`；
- `info`、`dpi-get` 读取正常；
- `buttons-get` 可读取 4 个 Flash 配置层中的 12 个按键槽位；
- 轮询率写入并恢复原值，通过；
- **DPI 写入通过**：`0e 62 80 <8 个 sensor value>` 写入后立即回读新值，已测试写入并恢复原值；
- 面板 DPI 切换气泡已实现，鼠标 DPI 键切换时轮询检测并显示；
- 该鼠标没有灯光，面板已移除灯光页面。

2026-11-28 按键绑定真机结果：

- 配置层 3 未使用槽位临时写入 `0x4181`，回读一致，随后恢复为 `0xFFFF`；
- 当前配置层两个侧键临时映射为滚轮上/滚轮下；
- 按下侧键后在 `/dev/hidraw2` 观察到滚轮 `+1` 和 `-1` 报告；
- 两项侧键事件均验证后，原映射 `0x202F/0x2012` 已自动恢复并回读一致；
- 所有测试前后均保存了完整 4 KB 配置 Flash 备份。
- “选择后自动写入”的 GTK 硬件路径临时写入侧键 `0x4184`，回读一致，并恢复原值；
- 恢复后的完整 4 KB Flash SHA-256 与测试前一致。

2026-11-28 轮询灯条联动：

- GTK 运行中从 1000 Hz 切换到 500 Hz，无需重建页面即可更新图片和颜色标签；
- 125/250/500/1000 Hz 四套灯条素材均可正常加载；
- 灯条对应无线轮询率：绿、蓝、黄、红；
- 自动截图和控件状态检查通过。

2026-11-28 DPI 档位灯条联动：

- 默认概览显示当前 DPI 档位色；
- 1 红、2 绿、3 蓝、4 紫、5 黄、6 青蓝；
- 250 Hz 轮询与 DPI 6 共用青蓝色；
- 真实 A9 当前 1600 DPI（档位 2）显示绿色灯条，无线轮询 1000 Hz 数字显示红色；
- 运行中切换 DPI/轮询来源时图片、说明文字和统计数字颜色同步更新。

2026-11-28 键盘输入捕获：

- 键盘页移除按键下拉框和独立修饰键开关；
- 点击输入框后直接捕获实际键盘按键；
- 支持单键、字母、数字、F1-F12、方向键、小键盘以及 Ctrl/Shift/Alt/Win 组合；
- 捕获 `Ctrl+C` 后编码为 `0x3106`，并进入自动写入流程；
- 键盘值映射和 GUI 捕获烟雾测试通过。
- 按键写入后补充原版 `0e 60 80 00` 重载选择器（byte2=`0x80`）；回读正确但运行映射未更新时由该命令刷新。

2026-11-28 开机自启动：

- 高级设置新增“开机自动启动”开关；
- 首次安装默认写入 `~/.config/autostart/io.github.inphic.linux.desktop`；
- 关闭后写入 `Hidden=true`，后续安装不会覆盖用户的关闭状态；
- CLI 提供 `autostart on|off|status`；
- 自启动开关读写和禁用状态保留单元测试通过。

测试顺序：**先只读，记录原值，再少量写入，最后恢复原值**。

## 1. 无硬件界面测试

```bash
cd ~/桌面/英菲克2V探索版驱动
./inphic-linux-gui --demo
```

应看到深色面板，左侧六个页面：

- 设备概览
- 性能设置
- 按键绑定
- 高级设置
- 宏编程
- 关于

确认性能设置页的 DPI 档位可编辑，底部“应用当前设置”可用。

## 2. 权限和只读检测

如果还没安装 udev 规则：

```bash
sudo ./root-test.sh
```

或手动：

```bash
sudo cp inphic_linux/udev/70-inphic-v2.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw
```

重新插拔接收器并确认鼠标已打开，然后：

```bash
./inphic-linux doctor
./inphic-linux info --raw
./inphic-linux dpi-get --raw
```

A9 的正常 DPI 基线：

```text
values: 10 20 30 40 60 80 ff ff current: 0x20 level: 2
对应: 800, 1600, 2400, 3200, 4800, 12800
```

注意：`0x62` 的 byte 2 是 SensorID（0x10），不是当前 DPI；当前档位来自
`0x60` 的 `DPILevels[Mode]`，面板已经按这个逻辑修正。

## 3. DPI 写入测试

先记录原值：

```bash
./inphic-linux dpi-get --raw > before-dpi.txt
```

### 3.1 dry-run

```bash
./inphic-linux set-dpi --dry-run 800 1600 2400 3200 4800 12800
```

应看到：

```text
0e 62 80 10 20 30 40 60 80 ff ff
```

### 3.2 写入原值（确认命令可用）

```bash
./inphic-linux set-dpi 800 1600 2400 3200 4800 12800
./inphic-linux dpi-get --raw
```

应回读 `10 20 30 40 60 80 ff ff`。

### 3.3 写入一个测试值并恢复

```bash
./inphic-linux set-dpi --values 0x11,0x20,0x30,0x40,0x60,0x80
./inphic-linux dpi-get --raw
# 第一项应为 0x11
./inphic-linux set-dpi 800 1600 2400 3200 4800 12800
./inphic-linux dpi-get --raw
```

### 3.4 图形面板测试

1. 打开 `./inphic-linux-gui`，进入“性能设置”；
2. 改一个档位，例如把档位 1 从 800 改成 1600；
3. 点击“应用当前设置”；
4. 观察右下角 DPI 气泡；
5. 按鼠标上的 DPI 键切换，气泡应显示当前 DPI 和档位；
6. 测试后恢复原档位。

## 4. 轮询率测试

```bash
./inphic-linux set-rate --dry-run --rate 1000
./inphic-linux set-rate --rate 1000
./inphic-linux info
```

## 5. 需要反馈的内容

如果失败，保留：

```text
before-dpi.txt
./inphic-linux dpi-get --raw 的完整输出
./inphic-linux set-dpi ... 的完整输出
面板截图 / 终端错误
```

不要未经记录直接运行 `reset` 或 Flash 写入。

## 6. 按键绑定测试（A9）

先只读并生成完整备份：

```bash
./inphic-linux buttons-get --json > before-buttons.json
./inphic-linux buttons-backup
```

安全写入测试建议先改一个未使用的槽位，例如 `slot 11`：

```bash
./inphic-linux buttons-set --dry-run --slot 11 --value 0x4181
./inphic-linux buttons-set --yes --slot 11 --value 0x4181
./inphic-linux buttons-get --json
```

确认回读为 `0x4181` 后恢复槽位为 `0xFFFF`：

```bash
./inphic-linux buttons-set --yes --slot 11 --value 0xFFFF
./inphic-linux buttons-get --json
```

图形面板测试：

1. 打开“按键绑定”，点击鼠标图上的“后退”或“前进”；
2. 选择“多媒体”中的“上一曲/下一曲”或鼠标功能；
3. 等待约 0.6 秒自动写入，或点击底部“应用按键绑定”立即写入；
4. 观察面板提示写入成功，再按鼠标侧键验证；
5. 测试后改回原功能并再次应用。

按键写入会自动备份完整 4 KB 配置 Flash、回读校验；任一提交失败会尝试自动恢复。


## 高级设置冒烟与基准（A9 实机）

已逐项写入并回读验证：

- 超低延迟、超低功耗、波纹控制、移动唤醒、直线修正；
- 静音高度；
- 无线深/浅休眠、蓝牙深/浅休眠；
- 组合 flags 写入和恢复；
- 所有测试结束后恢复到测试前配置。

最近一次基准：

```text
0x60 读取: n=100 min=3.89ms median=4.00ms p95=7.99ms max=8.05ms
0x62 读取: n=30  min=3.96ms median=4.00ms p95=4.04ms max=4.13ms
设置高级选项: n=10 min=3.93ms median=3.97ms p95=4.01ms max=4.03ms
```

## 宏编程本地库

宏页支持创建宏组/宏、编辑 Type/Code/Name/Lang 步骤并保存为 `.mmf` JSON
文件，默认目录：

```text
~/.local/share/inphic-linux/macros/
```

单元测试覆盖了宏保存/加载、空步骤拒绝和路径穿越拒绝。硬件宏 Flash 写入
仍未开放，当前宏页不会自动修改鼠标固件。
