# INPHIC V2 厂商 HID 协议笔记

这些结论来自对 `INPHIC YU_SetupV2.2.11.exe` 内层 Go 二进制的静态分析
（项目路径：`smurfs-go_INPHIC-V2`）。

## 端点

- 接收器：`32c2:0027`，产品名 `OM6239 2.4G Wireless Receiver`
- 厂商 HID 接口的 report descriptor 包含：
  `06 0f ff 09 01 a1 01 85 0e`
- Usage Page：`0xFF0F`，Usage：`1`，Report ID：`0x0E`
- 输出报告：16 字节（ID + 15 data）
- 输入报告：32 字节（ID + 31 data）
- INPHIC 的 Go 后端使用 `github.com/karalabe/hid` 打开该接口；Linux 下
  对应 `/dev/hidrawN`。

## 基本收发

命令包：

```
byte 0      0x0e
byte 1      command
byte 2..15  payload
```

响应包：

```
byte 0      0x0e
byte 1      command / subcommand
byte 2..31  data
```

原版 Go 代码的重试逻辑：写一次，读 100–500 ms；失败重试 3 次。读取时
要求 `resp[0] == 0x0e` 且 `resp[1] == request[1]`。

## 已定位命令

| 命令 | 作用 | 备注 |
|---|---|---|
| `0x20` | GetDeviceInfo | 返回基础设备信息 |
| `0x21` | GetDongleModelInfo | 返回接收器型号；`resp[0x0e..0x11]` 为大端 ModelID |
| `0x2d` | GetMouseID | RF/鼠标 ID |
| `0x2e` | GetKBID | 键盘 ID |
| `0x50` | WriteMouseFlash | 写 Flash：`addr LE16, len, 0xa5, data` |
| `0x51` | WriteMouseFIFO | 写 FIFO |
| `0x52` | ReadMouseFlash | 读 Flash：`addr LE16, len`；数据从响应 offset 5 开始 |
| `0x53` | EraseMouseFlash | 擦除 Flash |
| `0x55` / `0x5f` | Reset / Boot | 具体用途需按型号验证 |
| `0x60` | 鼠标配置命令 | 由 byte 2/3 选择子命令 |
| `0x61` | GetMouseModelInfo | 返回鼠标本体型号；`resp[0x0e..0x11]` 为大端 ModelID |
| `0x62` | Get/SetMouseDPI | 普通读取返回 SensorID、8 个 sensor value、DPIType；byte2=`0x80` 时写入 8 个 sensor value |
| `0x63` | GetMouseDPIs | 全部 DPI 表；有 mode 1/2 两种解析分支 |

## 当前 DPI 读取

`0x62` 的 byte 2 是 **SensorID（A9 为 0x10）**，不是当前 DPI。
当前档位来自 `0x60` 响应：

```
byte 2       Mode（当前 profile）
byte 4..7    DPILevels[0..3]，低 3 位有效，是 0 基档位索引
```

当前 sensor value = `0x62` 响应中 8 个 values 的
`DPILevels[Mode]` 项。例如 A9 的 `DPILevels=(1,1,1,1)` 表示
当前为 `values[1] = 0x20 = 1600 DPI`。

## DPI 写入（A9 真机已验证）

```
0e 62 80 v0 v1 v2 v3 v4 v5 v6 v7
```

- byte2 `0x80` 是 DPI 写入选择器，不是独立命令 `0x80`；
- `v0..v7` 是 8 个 sensor value（不是人类 DPI 数值）；
- 未使用的档位填 `0xff`；
- 响应仍为 `0x62`，格式与 `GetMouseDPIInfo` 相同；
- 写入后普通 `dpi-get` 立即回读新值。

以 A9 为例：`800/1600/2400/3200/4800/12800` 对应
`0x10/0x20/0x30/0x40/0x60/0x80`。

## `0x60` 子命令

### 设置 4 个 DPI 档位

```
0e 60 00 0f L0 L1 L2 L3
```

`L0..L3` 是 3-bit 档位选择（这里工具把 CLI 的 1..8 写成 0..7）。

### 设置 USB / 无线轮询率

```
0e 60 00 f0 R0 R1 R2 R3
```

每个字节：

```
bits 7..6 = USB rate index (0..3)
bits 5..4 = wireless rate index (0..3)
```

原版 profile 的常见 index 映射是 `0=125, 1=250, 2=500, 3=1000 Hz`。

### 高级设置

```
0e 60 40 00 00 00 00 00 00 00 00 00 B12 B13 B14 B15
```

- `B12 = WLDeepSleep | (WLPrimarySleep << 4)`
- `B13 = BLEDeepSleep | (BLEPrimarySleep << 4)`
- `B14 = SilentAltitude | flags`
- `B15` 保留/低位

## 按键表 Flash（A9 真机写入、回读、恢复已验证）

按键表和宏共用地址 `0x0000..0x0FFF` 的 4 KB 配置区，分为 4 个
`0x400` 字节配置层。每层第一个 `0x100` 字节 bank 的结构：

```
offset 0x00..0x17   12 个 16 位按键值（小端，槽位 0..11）
offset 0x1e         配置层编号 0..3
offset 0x1f         校验和 = 0x5A XOR data[0..30]
offset 0x20..0xff   当前 A9 为 0xff
```

例如左键 `0x4181` 在 Flash 中是 `81 41`。常用槽位：

```text
0 左键  1 右键  2 中键  3 后退  4 前进
7 DPI 循环  8 滚轮上  9 滚轮下
```

写 Flash 使用以下顺序：

```text
0x53 bank, ~bank, 0x55, 0xaa          # 擦除指定 0x100 bank
0x51 00 <len> <data...>                # 填 FIFO，响应必须回显
0x50 <addr LE16> <len> 0xa5 <sum LE16> # 提交，响应 byte5 必须为 1
```

其中 `sum` 的初值为 `0xFA21`，按小端 16 位字累加。写完后用 `0x52`
回读整个 bank 比较。工具在写入前备份完整 4 KB 配置区，校验失败会自动
尝试写回原 bank。

Flash 回读正确并不等于当前固件已经使用新映射。原版 `SetKeyDefine` 在
`WriteFlash` 成功后还会发送：

```text
0e 60 80 00
```

`byte2=0x80` 这个特殊选择器会要求鼠标重新加载 Flash 中的按键表。缺少该命令时可能出现
“回读到新值，但侧键仍执行旧功能”的现象；Linux 工具现在会在每次写入或
自动恢复后发送该重载命令。

## 尚未移植

Flash 配置的完整 encode/decode（`DongleMouseDevice.encodeConfigData` /
`decodeConfigData`）已定位，但布局较复杂，涉及 DPI 表、按键表、宏和
profile 的 `0x1000` 字节块。当前已安全实现按键表所在 bank 的读写，但硬件
宏内容编码、固件升级和任意 Flash 地址写入仍未开放。
