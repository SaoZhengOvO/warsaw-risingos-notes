# fastbootd 到底住在哪个分区里

这个问题卡了整整一晚上，因为它违反直觉，而且网上的说法几乎全是错的。

## 症状

ROM 的 9 个镜像全部刷入成功（每条都是 `Writing 'xxx' OKAY`），
但：

```bash
$ fastboot reboot fastboot
Rebooting into fastboot                            OKAY [  0.002s]
< waiting for 8d7d4679 >
fastboot: error: Failed to boot into userspace fastboot; one or more components might be unbootable.
```

设备直接退回 bootloader，`is-userspace: no`。

结果就是：**动态分区（`system` / `system_ext` / `product`）一个都刷不进去**，
因为那几个分区只能在 fastbootd 里操作。

## 排查：把 boot 链拆开逐件测

前提是每次测之前必须清干净槽状态：

```bash
fastboot --set-active=a    # 清掉 slot-unbootable
```

不然前一次的失败会一直污染后续结果，被测的明明是好的也会报失败。

以原厂全套为底，每次只替换一件：

| 替换件 | 能否进 fastbootd |
|---|---|
| `boot.img`（自编译） | ✅ |
| `dtbo.img`（自编译） | ✅ |
| `vendor_boot.img`（自编译） | ✅ |
| `init_boot.img`（自编译） | ✅ |
| **`vbmeta_system.img`（自编译，flags=3）** | ❌ |

前四件单独替换都没问题 → fastbootd 跟 **boot 链无关**。
只有 `vbmeta_system` 能把槽打哑，但那是因为 [flags 的 bug](avb-flags.md)，不是内容问题。

## 真正的答案

把原厂的 `recovery.img` 解开，答案直接摊在脸上：

```bash
# recovery.img 是 Android bootimg，header kernel_size=0 ramdisk_size=0
# 真正的 ramdisk 从 offset 4096 开始，是 lz4 legacy 帧（magic 02214c18）
lz4 -d <(dd if=recovery.img bs=1 skip=4096 2>/dev/null) recovery.cpio
cpio -idm < recovery.cpio
```

```
$ ls recovery_root/system/bin/ | grep -i fastboot
fastbootd

$ grep -rl "fastbootd" recovery_root/
recovery_root/system/etc/init/hw/init.rc
recovery_root/system/bin/recovery
recovery_root/system/bin/fastbootd          ← 就是它
recovery_root/sepolicy
```

**`fastbootd` 是 recovery 分区里的一个二进制。**

再回头看自编译 ROM 的分布：

| 来源 | 是否含 `fastbootd` |
|---|---|
| `recovery` 分区（原厂） | ✅ `system/bin/fastbootd` |
| `init_boot` ramdisk | ❌ |
| `vendor_boot` vendor_ramdisk | ❌ |
| `system`（自编译） | ❌（461 个 binary 里没有，只有 `init` 里有字符串） |
| `system_ext`（自编译） | ⚠️ 只有 2 处字符串命中，不是二进制 |

ROM 包**根本没打包 `recovery.img`**，所以刷完之后那个槽位的 recovery 还是原厂的——
反过来说，**如果槽位里 recovery 是原厂的，为什么进不去 fastbootd？**

因为 bootloader 读的是 `misc` 分区里的 BCB（boot command block），
`fastboot reboot fastboot` 会往 `misc` 写一条 `boot-fastboot` 命令，
然后 bootloader 按这条命令去启动 **recovery**。但 `vbmeta_system`
被打哑的状态下，bootloader 在验证阶段就直接放弃了，压根没走到「启动 recovery」。

换句话说：

> `vbmeta_system` 的 flags=3 让 bootloader 在 AVB 验证阶段就中止，
> **根本轮不到它去启动 recovery 里的 fastbootd**。

## 印证：原厂能进，说明机制成立

实验：把槽切到 `b`（原厂槽，`system`/`system_ext`/`product` 的尺寸都是 0），
执行 `fastboot reboot fastboot` —— **直接进去了，`is-userspace: yes`**。

一个 `system` 全是 0 的空槽都能进 fastbootd，这彻底证明：
**fastbootd 不依赖 `system`，它来自 `recovery`。**

## 实用推论

### 1. 想刷动态分区，可以借另一个槽的 fastbootd

`system` 那三个分区是 per-slot 的（`system_a` / `system_b`），
但 fastbootd 是「当前槽的 recovery」提供的。

所以可以：

```bash
# 切到 b 槽（原厂，有完整 recovery），进它的 fastbootd
fastboot --set-active=b
fastboot reboot fastboot

# 进去之后，把目标槽切回 a —— 注意这个操作在 fastbootd 里也行
fastboot --set-active=a
# 现在 current-slot: a 但仍在 fastbootd 里，可以往 a 槽刷动态分区
fastboot flash system system.img
fastboot flash system_ext system_ext.img
fastboot flash product product.img
```

这一招是突破那晚上的关键——在 fastbootd 会话里直接 `--set-active=a`
不会重启设备，`is-userspace` 保持 `yes`。

### 2. fastbootd 下 `getvar` 要用带槽后缀的名字

```bash
$ fastboot getvar partition-size:system
Could not open partition

$ fastboot getvar partition-size:system_a
partition-size:system_a: 0x2045E000
```

### 3. `getvar current-slot` 有时会先输出 `< waiting for any device >` 再给值

解析输出时不要只取第一行。

### 4. `fastboot reboot fastboot` 失败后要清槽状态

```bash
fastboot --set-active=a      # 把 slot-unbootable 清掉
fastboot getvar slot-unbootable:a    # 确认变成 no
```

否则下一次即使刷对了也测不出来。

## 补充：想给 ROM 加上 fastbootd 该怎么做

把 `fastbootd` 二进制塞进 `vendor_boot` 是**没用的**——它不是一个能单独跑的
init 阶段程序，它依赖 recovery 那套 init.rc 和环境。

正确做法是打包一个完整的 `recovery.img`（`recovery` 分区 100 MiB，`0x6400000`），
或者干脆不打包、按上面的「借另一个槽」的办法刷机。

对本项目来说，后者的成本是零，所以选择了后者。
