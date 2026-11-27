# 走过的死路（每条都有实测依据）

这部分是给未来的自己（或者别的人）看的：**这些方向已经彻底排除，别再浪费时间。**

排查过程持续了一整晚，其中大部分时间花在下面这些**看起来非常合理**的假设上。

---

## 1. 内核段不一致 ❌

**假设**：自编译 `boot.img` 的内核跟原厂不一样，所以起不来。

**实测**：逐字节 diff 原厂与自编译的 `boot.img`（都是 100,663,296 B）：

```
共同长度内仅 5453 字节不同
首个差异 offset 16/17/19  →  os_version 字段
   原厂     0x00000000
   自编译   0x220001ab
其余差异全部集中在 offset ≥ 36,806,683  （AVB footer / vbmeta blob 区）
```

`kernel_size` 都是 36,801,024，内核段 sha256 **完全相同**：

```
1073400e04a4cf94871b40a230b42af0078ff3f07aa6a52bff0469f0c127195b
```

**结论**：内核段一模一样，唯一差别是 `os_version` 字段和 AVB 尾部。

---

## 2. DTB 被替换 ❌

**假设**：`vendor_boot.img` 里的 DTB 来自别的机型。

**实测**：
- 两者 `dtb_size` 都是 4,113,304，`dtb_addr` 都是 `0x1f00000`
- DTB 实际位于 offset `0x23b4000`
- sha256 前缀同为 `76b502b51a56a57a`

**结论**：DTB 完全一致。这个假设作废。

---

## 3. `dtbo.img` 内容不同 ❌

**假设**：`dtbo` 被改过。

**实测**：两者都 18,874,368 B，大端 header
`magic 0xd7b7ab1e / total 489419 / hdr 32 / count 1 / esz 489355 / off 64` 全同，
entry FDT 的 sha256 前缀同为 `2e2a6a9ec4066ee5`。

**结论**：一致。

---

## 4. `cmdline` / `bootconfig` 不匹配 ❌

**实测**：`vendor_boot.img` 的 cmdline（offset 28 起 2048 B）与
bootconfig（204 B）**完全一致**：

```
video=vfb:640x400,bpp=32,memsize=3072000 erofs.reserved_pages=64
swinfo.fingerprint=warsaw:15/OS4.0.5.1.XHPCN:user mtdoops.fingerprint=...
bootmonitor.fingerprint=... erofs.reserved_pages=64 bootconfig
```

```
androidboot.hardware=qcom
memcg=1
usbcontroller=a600000.dwc3
load_modules_parallel=true
hypervisor.protected_vm.supported=true
vendor.qspa=true
```

`vendor_ramdisk_table` 两条都是**全零占位**（size=0/off=0/type=0/name 空）。

`vendor_boot.img` header 的唯一差异是 offset 24 的 `os_version`：
原厂 `0x23b29b7` vs 自编译 `0x23b2e6a`。

---

## 5. `init_boot` 缺 `snapuserd` 导致 virtual A/B 失效 ❌

**假设**（当时觉得最有希望的一条）：设备开了 virtual A/B + userspace snapshots
+ managed verity，一阶段 init 需要 `snapuserd`，而自编译 `init_boot` 里恰好没有。

**实测**，两边 ramdisk 解出来对比：

| | 原厂 `init_boot` | 自编译 `init_boot` |
|---|---|---|
| ramdisk_size | 2,588,339 | 1,746,950 |
| 解压后 | 4,891,904 B | 3,358,464 B |
| `/init` | 2,812,384 B | 3,356,616 B |
| `system/bin/snapuserd` | ✅ | ❌ |
| `system/bin/snapuserd_ramdisk` | ✅ | ❌ |
| `system/bin/toolbox_ramdisk` | ✅ | ❌ |
| `system/bin/setprop` / `getprop` / `modprobe` | ✅ | ❌ |
| `system/etc/init/snapuserd.rc` | ✅ | ❌ |

**把原厂 `init_boot` 换上再试 —— 一样起不来。**

**结论**：缺 `snapuserd` 不是原因。而且两边 `init` 都是**静态链接**的
（`statically linked, for Android 37`），不需要 ramdisk 里的 linker。

---

## 6. hashtree 与实际分区不匹配 ❌

**实测**：

```bash
$ avbtool verify_image --image vbmeta_system.img
vbmeta: Successfully verified SHA256_RSA4096 vbmeta struct
system:     Successfully verified sha1 hashtree ... for image of 531222528 bytes
system_ext: Successfully verified sha1 hashtree ... for image of 788377600 bytes
product:    Successfully verified sha1 hashtree ... for image of 1069264896 bytes
```

描述符与三个镜像自带 footer 逐字段相同（`image_size` / `salt` / `root_digest`）。

**结论**：完全自洽。

---

## 7. 签名密钥不同 ❌

**假设**：镜像用 testkey 签的，设备不认。

**实测**：用自建 RSA-4096 密钥（`ec3786225f43f010530546037f6ed1e21fdc2a0e`）
重新签名所有 vbmeta，刷进去 —— **一样失败**。

而且反过来，把原厂公钥的 chain 描述符配上自签名的实际镜像，
**也能正常启动**（见 [`avb-flags.md`](avb-flags.md) 的 `result_should_continue()`）。

**结论**：解锁设备上公钥不匹配只是告警。

---

## 8. `misc` 分区的 BCB 残留 ❌

**假设**：之前 `fastboot reboot fastboot` 在 `misc` 留下了 `boot-fastboot` 命令，
每次开机都去启动 fastbootd。

**实测**：

```bash
fastboot erase misc     # OKAY
```

擦掉之后**表现变了**：不再落原厂 recovery，改成「黑屏 ~30 秒 → retry 耗尽 → 回 fastboot」。
**但启动依旧失败。**

**结论**：BCB 影响的是「失败后落到哪」，不是「为什么失败」。

补充：官方包的 `images/misc.img` 是 **8,192 B 全 0**，`nonzero bytes 0`。

---

## 9. vendor SEPolicy 202404 与 system 202604 不兼容 ❌

**假设**：vendor 的 `plat_sepolicy_vers.txt` 是 `202404`，
而 system 的 `mapping/` 里最新到 `202604`，分版本映射失败 → `secilc` 编译不出来
→ `ReadPolicy()` 的 `LOG(FATAL) << "Unable to open SELinux policy"` → 一阶段 init 放弃。

**这个假设的证据链其实很漂亮**，一直到 AOSP 源码都对上了：

`system/core/init/selinux.cpp:411`
```c
bool ok = IsSplitPolicyDevice() ? OpenSplitPolicy(&policy_file)
                                : OpenMonolithicPolicy(&policy_file);
if (!ok) { LOG(FATAL) << "Unable to open SELinux policy"; }
```

`selinux.cpp:342-352` 的编译参数：
```c
{"/system/bin/secilc", plat_policy_cil_file, "-m","-M","true","-G","-N","-c",
 version_as_string, plat_mapping_file, "-o", compiled_sepolicy,
 "-f","/sys/fs/selinux/null"}
```

**然后真的跑了一遍**：

```bash
secilc plat.cil map_202404.cil map_202404.compat.cil se.cil pv.cil v.cil \
       -m -M true -G -N -c 35 -o merged.bin -f fc.txt
→ EXIT=0，产出 merged.bin 1,701,422 B
```

输入全是设备上的真实文件：
`plat_sepolicy.cil`(3,445,496) / `mapping/202404.cil`(167,343) /
`system_ext_sepolicy.cil`(153,648) / `plat_pub_versioned.cil`(386,813) /
`vendor_sepolicy.cil`(1,727,272)。

**结论**：202404 映射 + A17 平台策略能成功编译。假设排除。

---

## 10. `ro.board.api_level = 202404` 太老 ❌

**假设**：vendor API level 202404 vs system API 37 代差太大，被拒。

**实测**：`property_service.cpp:1107` 的
`property_initialize_ro_vendor_api_level()` 只打 `LOG(ERROR)`，**不致命**：

```c
if (vendor_api_level < 0) {
  LOG(ERROR) << "Unexpected vendor api level for " << VENDOR_API_LEVEL_PROP
             << ". Check " << ...
}
```

而且 `system/etc/vintf/` 下**所有** matrix 文件里都**没有**
`min-vendor-api-level` / `max-vendor-api-level` 标签（`grep -rl` 零命中）。

**结论**：不会在 vintf 层被拒。

---

## 11. EROFS 特性代差（`compr_cfgs` / `big_pcluster`）❌

**假设**：自编译镜像用了新 EROFS 特性，内核不认。

**实测对比**：

| 镜像 | incompat features | 需要内核 |
|---|---|---|
| 自编译 `system`/`system_ext`/`product` | `lz4_0padding compr_cfgs big_pcluster` | 5.13 |
| 原厂 `system_a`/`system_ext_a`/`product_a` | 仅 `lz4_0padding` | 5.4 |

看起来有代差。但从内核里扒出的特性名表：

```
strings boot.img-kernel | grep -E 'compr_cfgs|big_pcluster'
→ compr_cfgs     YES
→ big_pcluster   YES
→ chunked_file   YES
→ device_table   YES
→ compr_head2    YES
→ ztailpacking   YES
→ fragments      YES
→ dedupe         YES
```

内核 6.6.118 完全支持。

**旁证**：在 Fedora 7.3.3 上 `mount -t erofs -o loop,ro system.img` **成功挂载**，
内容完整。

---

## 12. 自编译 `system` 缺启动必需文件 ❌

**实测**（`fsck.erofs --extract` 出来逐项核对）：

```
system/bin/init                     2,658,032 B   ✅
system/bin/servicemanager             137,128 B   ✅
system/bin/vold                     1,074,472 B   ✅
system/bin/toybox                     611,200 B   ✅
system/bin/secilc                     387,408 B   ✅
system/etc/init/hw/init.rc             60,309 B   ✅
system/framework/framework.jar     45,329,471 B   ✅
system/framework/services.jar      25,633,836 B   ✅
system/apex/                        38 个 capex    ✅
```

`fsck.erofs` 对三个镜像全部 **exit=0、零错误**；
`blocks × blksz` 与 AVB 描述的 `Image Size` **精确相等**。

**唯一真缺的**：`fastbootd`（但那在 recovery 里，见 [`fastbootd.md`](fastbootd.md)）。

---

## 13. 自编译 boot 链本身有问题 ❌（重要）

这条最反直觉：**四件 boot 链单独替换，全都能正常进 fastbootd**。

| 测试 | 替换件 | fastbootd |
|---|---|---|
| T1 | 自编译 `boot.img` | ✅ |
| T2 | 自编译 `dtbo.img` | ✅ |
| T3 | 自编译 `vendor_boot.img` | ✅ |
| T4 | 自编译 `init_boot.img` | ✅ |

**结论**：boot 链没有原罪。最终采用的方案里 boot 链四件用原厂 stock，
纯粹是因为「跟原厂基线保持一致最省事」，不是因为自编译的不能跑。

---

## 一个必须记住的方法论陷阱

**`slot-unbootable` 会污染后续所有实验。**

任何一次 `fastboot reboot fastboot` 失败，都会把当前槽标成：

```
slot-unbootable:a: yes
slot-retry-count:a: 6
slot-successful:a: no
```

在这个状态下，**即使刷了完全正确的镜像，下一次测试也会失败**。

所以每次测试前必须：

```bash
fastboot --set-active=a
fastboot getvar slot-unbootable:a    # 必须变成 no
```

早期有一批「失败」的结论就是这么来的，后来重测发现其实是成功的。
**如果看到连续多次失败，第一件事是查 `slot-unbootable`。**

---

## 还有一个：判断"启动成功"的误区

`journalctl -k` 里看到设备枚举成 `2717:ff40`（`Product: M786BC`, `Manufacturer: Xiaomi`）
之后 6 秒就 `disconnect`——这**不代表启动失败**。

`2717:ff40` 是小米的 **MTP 复合设备 PID**，是 Android 系统起来的标志。
它消失是因为宿主机 USB 控制器进了 runtime suspend（见
[`flashing.md`](flashing.md#设备从-usb-上消失--宿主机-fastboot-devices-一直空)），
不是手机挂掉。

我因为这一点误判了整整 6 小时，以为系统一直起不来。

**验证系统是否真起来了，看 `/proc/uptime` 倒推启动时刻**，比看 USB 事件靠谱：

```bash
adb shell cat /proc/uptime      # 23801.84 秒 = 6.61 小时
# 和当前时间一减，就是真实启动时刻
```
