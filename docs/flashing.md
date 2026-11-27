# 刷机流程、红线与救援

## 前置条件

- 设备在官方 **`OS4.0.8.0.XHPCNXM`** 底包（保证 `vendor` / `odm` / `vendor_dlkm` 一致）
- bootloader **已解锁**（`fastboot getvar unlocked` → `yes`）
- 电量 ≥ 50%
- 数据已备份（刷机过程会清 `userdata`）

## 红线（一条都不能破）

| # | 禁止 | 原因 |
|---|---|---|
| 1 | `fastboot oem lock` / `flashing lock` / 任何 lock 脚本 | 回锁后再也刷不进去，且自签镜像直接变砖 |
| 2 | 刷 `super_empty.img` | 会清空原厂 `vendor` / `odm` / `vendor_dlkm` 驱动 |
| 3 | 刷完整的 `RisingOS-*.zip` 卡刷包 | 不含本项目针对 D2 的补丁 |
| 4 | 碰 `xbl` / `abl` / `modem` / `persist` / `efs` | 底层分区，出错就是硬砖 |
| 5 | 未验证 `product = warsaw` 且 `unlocked = yes` 就 flash | 刷错机型 |
| 6 | `fastboot -w` 或删非当前槽逻辑分区前不问 | 破坏性操作 |

## 绝对不要用 ADB 属性判断 bootloader 锁没锁

这是最危险的一条，因为它会让人**自己把自己吓死**或者**做出错误决策**。

RisingOS 为了过 Play Integrity，会把 ADB 看到的属性**伪装成「已回锁」**：

```
ro.boot.flash.locked          = 1        ← 假
ro.boot.vbmeta.device_state   = locked   ← 假
ro.boot.verifiedbootstate     = green    ← 假
ro.secureboot.lockstate       = locked   ← 假
```

识破方法（**决定性反证**）：
当时刷进去的 `vbmeta` 是用**自己生成的 RSA-4096 密钥**签的，
不是小米的原厂密钥。**真正的 locked bootloader 绝不可能启动这种镜像。**
既然系统能跑，就必然还是 unlocked。

还有伪装痕迹可查：

```
ro.appcompat_override.ro.boot.verifiedbootstate = green    ← 覆盖原值
persist.sys.evox.spoof.migrated = 1
```

**唯一权威：**

```bash
fastboot getvar unlocked
# 期望：unlocked: yes
```

## 完整流程

### 0. 准备

```bash
fastboot devices                  # 确认能看到设备
fastboot getvar product           # 必须：warsaw
fastboot getvar unlocked          # 必须：yes
fastboot getvar current-slot      # 记下 a 或 b
```

### 1. 校验镜像

```bash
sha256sum -c SHA256SUMS
python3 tools/avb_selfcheck.py --vbmeta vbmeta.img \
    --vbmeta-system vbmeta_system.img --images .
```

### 2. 刷 boot 链四件（bootloader 里）

```bash
fastboot flash boot        boot.img
fastboot flash init_boot   init_boot.img
fastboot flash vendor_boot vendor_boot.img
fastboot flash dtbo        dtbo.img
```

这四件在本项目里**用原厂 stock**（见 [`dead-ends.md`](dead-ends.md) 里关于自编译 boot 链的分析）。

### 3. 刷 vbmeta 对（bootloader 里，**不加任何参数**）

```bash
fastboot flash vbmeta        vbmeta.img
fastboot flash vbmeta_system vbmeta_system.img
```

> ⚠️ **不要**加 `--disable-verity` / `--disable-verification`。
> 那会把 flags 改成 3，对 `vbmeta_system` 是**致命**的。
> 详见 [`avb-flags.md`](avb-flags.md)。

### 4. 进 fastbootd 刷动态分区

如果当前槽的 `recovery` 是原厂（有 `fastbootd`）：

```bash
fastboot reboot fastboot
fastboot getvar is-userspace        # 必须：yes
fastboot flash system     system.img
fastboot flash system_ext system_ext.img
fastboot flash product    product.img
```

如果进不去，用「[借另一个槽](fastbootd.md#实用推论)」的办法。

### 5. 清数据并重启

```bash
fastboot -w
fastboot reboot
```

首次开机 2~5 分钟。

## 常见异常与处置

### `Not enough space to resize partition`

```
Sending sparse 'system_a' ... FAILED
fastboot: error: Not enough space to resize partition
```

`super` 分区被两个槽分掉了。可以删**非当前槽**的逻辑分区让位：

```bash
# 当前槽是 a → 删 b 槽的
fastboot delete-logical-partition product_b
fastboot delete-logical-partition system_ext_b
```

**严禁删当前槽的**。删之前请确认 `current-slot`，并征得同意。

### `Failed to boot into userspace fastboot`

见 [`fastbootd.md`](fastbootd.md)。最快的验证：

```bash
fastboot --set-active=a                  # 先清槽状态
fastboot getvar slot-unbootable:a        # 要变成 no
fastboot reboot fastboot                 # 再试
```

### `Failed to find AVB_MAGIC at offset: 0`

用 `/usr/bin/fastboot`（Fedora android-tools 37.0.0p1）加 `--disable-verity` 时的 bug。
镜像本身没问题（offset 0 就是 `AVB0`）。换 Google platform-tools 37.0.3，
或者干脆不加那两个参数。

### 设备从 USB 上消失 / 宿主机 `fastboot devices` 一直空

先别怀疑手机。检查宿主机 xHCI 控制器是不是挂进了 runtime suspend：

```bash
# 读端口寄存器，若是 0xffffffff 就是控制器休眠了
sudo cat /sys/bus/pci/devices/0000:07:00.4/usb3/ports/port1/portsc 2>/dev/null

# 修法：关掉 runtime PM 后重新扫描
echo on | sudo tee /sys/bus/pci/devices/0000:07:00.4/power/control
echo 1   | sudo tee /sys/bus/pci/devices/0000:07:00.4/remove
echo 1   | sudo tee /sys/bus/pci/rescan
```

这一条曾经让我误判了 6 小时——**手机从头到尾都在正常工作，
是电脑的 USB 控制器读不到**。

### `adb devices` 显示 `unauthorized`

手机屏幕上会有「允许 USB 调试吗？」的弹窗，需要点允许。

注意：**换一个 `HOME` 指向别的 adbkey 目录是没用的**，
手机记住的是它当初同意的那个 key 的指纹，必须重新在屏幕上确认。

## 救援

### 能进 bootloader

切槽或刷回官方：

```bash
fastboot --set-active=b
fastboot reboot
```

注意 `b` 槽在刷过本项目之后 `system` / `system_ext` / `product` 是**空**的
（尺寸 0），切过去只会启动循环，不是真正的回退。

### 进不了系统，也进不了 fastbootd

MiFlash 刷官方包，**选「全部删除」，严禁选 lock**：

```
warsaw_images_OS4.0.8.0.XHPCNXM_20261030.0000.00_17.0_cn_d507a3debd.tgz
```

官方包里有三个 sh 脚本：

| 脚本 | 行为 |
|---|---|
| `flash_all.sh` | 全刷 |
| `flash_all_except_storage.sh` | 全刷但保留 userdata ← **推荐** |
| `flash_all_lock.sh` | 全刷并**回锁** ← **绝对不能碰** |

这些脚本是纯 shell + `fastboot`，没有外部依赖，在 Linux 上直接能跑。
开头会做三重校验（`product` / `anti_version` / `security-patch-level`），
全部通过才动手。

## 平台工具版本

```bash
$ fastboot --version
fastboot version 37.0.3-16887417       # Google platform-tools ← 推荐
```

Fedora 自带的 `android-tools 37.0.0p1` 有个坑：某些状态下 `getvar` 会对
所有变量返回 `FAILED (remote: 'GetVar Variable not found')`，
`fastboot reboot bootloader` 之后会恢复。

**分工建议**：`getvar` 用 `/usr/bin/fastboot`，`flash` 用 platform-tools。
