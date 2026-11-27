# 构建流程

这份文档记录 `warsaw`（Redmi K100 / K90 Ultra）的 RisingOS Revived 构建链路，
以及**哪些产物必须来自原厂、哪些必须自己重签**——这是踩坑最多的部分。

> 结论先行：**只重签 `vbmeta` 与 `vbmeta_system`，boot 链四件（boot / init_boot /
> vendor_boot / dtbo）全部用原厂 `OS4.0.8.0.XHPCNXM` 的**。
> 这是唯一在真机上跑通的组合。

---

## 1. 环境

| 项 | 要求 |
|---|---|
| 内存 | 32 GB 起（推荐 64 GB；AOSP 全编实测会吃掉 30 GB+） |
| 磁盘 | 400 GB+（源码 + out 目录） |
| 系统 | Ubuntu 24.04（容器镜像 `warsaw-risingos-builder:ubuntu24.04`） |
| 源码 | RisingOS Revived `seventeen` 分支，约 1267 个 git 仓库 |

---

## 2. 设备坐标

```
product:     warsaw        (Redmi K100 / K90 Ultra, model M786BC)
platform:    SM8750
display:     1280x2772 @ 165Hz, HDR10, peak 3200 nits
D2 引擎:      Novatek NT72336 (dual-DPU / MEMC / LSR / GEX)
底包:        OS4.0.8.0.XHPCNXM   (Android 17 / CP2A.260605.016)
内核:        6.6.118-android15-8-g0908354dac1b-ab16143355-4k
Boot Header: v4, 4K page size
super:       13,421,772,800 B (12.5 GiB), A/B + virtual_ab_device
```

---

## 3. 产物清单与来源

一次「能开机」的刷机需要 9 个文件。**注意来源那一列**——这是全篇最关键的表格。

| 文件 | 来源 | 说明 |
|---|---|---|
| `boot.img` | **原厂** | 内核与原厂逐字节一致，不要重打包 |
| `init_boot.img` | **原厂** | 含 `snapuserd*` / `toolbox_ramdisk` / `setprop` 等，自编译版会漏 |
| `vendor_boot.img` | **原厂** | 含 437 个一阶段 `.ko` + 原厂 DTB + 原厂 `fstab.qcom`（含 `mi_ext` 挂载与 21 条 overlay） |
| `dtbo.img` | **原厂** | 与自编译版内容一致，但没有理由重做 |
| `vbmeta.img` | **自己重签** | 见 §4 |
| `vbmeta_system.img` | **自己重签** | 见 §4 |
| `system.img` | **自编译** | EROFS，RisingOS A17 |
| `system_ext.img` | **自编译** | EROFS，D2 组件（`d2ctl` / `WarsawD2Control.apk` / JNI）在这里 |
| `product.img` | **自编译** | EROFS |

**不要刷的**：

- `super_empty.img` —— 会清掉原厂 `vendor` / `odm` / `vendor_dlkm` 驱动
- `RisingOS-*.zip` —— 不含 D2 补丁，且是卡刷包语义
- 任何 `xbl` / `abl` / `modem` / `persist` / `efs` / `vendor` / `odm` / `vendor_dlkm` 写入

---

## 4. 重签 vbmeta（核心章节）

### 4.1 两条铁律

1. **`vbmeta_system` 必须 `--flags 0`**
   AOSP `libavb/avb_slot_verify.c` 对任何 chained vbmeta 判
   `if (vbmeta_header.flags != 0) → ERROR_INVALID_METADATA`，且该错误在
   `result_should_continue()` 里返回 **false**——解锁设备也不放行。
   详见 [avb-flags.md](avb-flags.md)。

2. **`Minimum libavb version` 必须是 `1.0`**
   `avbtool 1.4.0` 默认产 1.1/1.2。若设备内置 libavb 较老，
   `avb_vbmeta_image.c` 会判 `UNSUPPORTED_VERSION`——同样是致命错误。
   生成时把 `required_libavb_version_minor` 传 `0`。
   详见 [avb-descriptors.md](avb-descriptors.md)。

### 4.2 顶层 vbmeta 必须保留原厂 34 个描述符

原厂 `vbmeta.img` 有 34 个描述符：

```
3  CHAIN     boot(loc 3) / recovery(loc 1) / vbmeta_system(loc 2)
21 PROP      com.android.build.*.fingerprint / os_version / security_patch
4  HASH      dtbo / init_boot / pvmfw / vendor_boot
6  TREE      mi_ext / mi_product / odm / system_dlkm / vendor / vendor_dlkm
```

**精简成「只带自己刷的那几个」会让 bootloader 直接拒绝**。实测对照：

| 顶层描述符集合 | 结果 |
|---|---|
| 只有 dtbo/init_boot/vendor_boot 三条 | ✗ 失败 |
| 原厂全 34 条 | ✓ 通过 |

### 4.3 `vbmeta_system` 只带 hashtree

`vbmeta_system` 里只需要 **3 条 HASHTREE**（product / system / system_ext），
外加从原版继承的 9 条 PROP。描述符直接取自三个镜像**自带的 AVB footer**，
这样哈希天然自洽。

### 4.4 命令

```bash
# vbmeta_system：3 条 hashtree，flags 0，libavb 1.0
avbtool make_vbmeta_image \
  --output vbmeta_system.img \
  --flags 0 --rollback_index 1793491200 --rollback_index_location 0 \
  --include_descriptors_from_image system.img \
  --include_descriptors_from_image system_ext.img \
  --include_descriptors_from_image product.img \
  --include_descriptors_from_image <原厂 vbmeta_system.img> \
  --key testkey.pem --algorithm SHA256_RSA4096 \
  --required_libavb_version_minor 0

# vbmeta：34 条描述符全集 + 三条 chain
avbtool make_vbmeta_image \
  --output vbmeta.img \
  --flags 0 --rollback_index 0 --rollback_index_location 0 \
  --include_descriptors_from_image <原厂 vbmeta.img> \
  --key testkey.pem --algorithm SHA256_RSA4096 \
  --required_libavb_version_minor 0
```

> ⚠️ **不要** `--include_descriptors_from_image <原厂 vbmeta.img>` 之后
> **再**加 `--chain_partition`：原厂 vbmeta 本身已含 3 条 chain，叠加会产生
> 37 个描述符（chain 重复两遍）。要么只 include，要么手工构造描述符列表。
> 详见 [avb-descriptors.md](avb-descriptors.md)。

#### 4.4.1 但只 include 原厂 vbmeta 也不够：`vbmeta_system` 那条 chain 的公钥必须换掉

原厂 `vbmeta.img` 的 3 条 chain 声明的是：

| chain | loc | 原厂声明的公钥 |
|---|---|---|
| `boot` | 3 | `de5be2a5…`（原厂） |
| `recovery` | 1 | `de5be2a5…`（原厂） |
| `vbmeta_system` | 2 | `de5be2a5…`（原厂） |

但我们的 `vbmeta_system.img` 是用 **`testkey.pem`（`2597c218…`）** 重签的。
直接 include 会留下 `vbmeta_system(loc 2) → de5be2a5…` 这条**指向错公钥的 chain**，
`tools/avb_selfcheck.py` 的 chain 公钥对账会直接报 FAIL
（bootloader 侧因为解锁态下 `ERROR_PUBLIC_KEY_REJECTED` 可继续，不一定当场炸，
但校验就不自洽了，属于不该留的隐患）。

正确做法：**保留其余 33 条原厂描述符，只把 `vbmeta_system`（loc 2）那条 chain
的公钥换成 `testkey.pem`**。`avbtool` 没有「覆盖某一条描述符」的命令行参数，
所以要用脚本构造（本仓库实际出包用的就是这个思路）：

```python
# 关键：avbtool 必须用 spec_from_loader 加载（spec_from_file_location 对无 .py 后缀返回 None）
import importlib.util, importlib.machinery, sys
loader = importlib.machinery.SourceFileLoader("avbtool", "/usr/bin/avbtool")
spec = importlib.util.spec_from_loader("avbtool", loader)
avb = importlib.util.module_from_spec(spec); sys.modules["avbtool"] = avb
spec.loader.exec_module(avb)

t = avb.Avb()
stock = t._parse_image(avb.ImageHandler("<原厂 vbmeta.img>", read_only=True))[2]

keep = [d for d in stock if not isinstance(d, avb.AvbChainPartitionDescriptor)]  # 去掉原厂 3 条 chain

def chain(name, loc, keyfile):
    d = avb.AvbChainPartitionDescriptor()
    d.partition_name = name
    d.rollback_index_location = loc
    d.public_key = avb.read_file(keyfile)
    return d

descs = keep + [
    chain("boot",          3, "/tmp/stock.avbpubkey"),   # 原厂 boot
    chain("recovery",      1, "/tmp/stock.avbpubkey"),   # 原厂 recovery
    chain("vbmeta_system", 2, "/tmp/testkey.avbpubkey"), # ← 换成我们的
]

# 第 20 个位置参数 = required_libavb_version_minor，传 0 才得到 1.0
blob = t._generate_vbmeta_blob(
    "SHA256_RSA4096", "testkey.pem", None, descs,
    False, False, 0, 0, 0, {}, None, None, None, None, None, None,
    "avbtool 1.4.0", "", 0)
open("vbmeta.img", "wb").write(blob)
```

然后跑 `avb_inspect.py` 确认 34 条无重复 chain、`avb_selfcheck.py` 确认三条 chain 公钥全对。

### 4.5 刷前必跑

```bash
python3 tools/avb_inspect.py vbmeta.img vbmeta_system.img
python3 tools/avb_selfcheck.py \
    --vbmeta vbmeta.img --vbmeta-system vbmeta_system.img --images ./warsaw_images
```

两个脚本都通过，再去刷。`avb_selfcheck.py` 会核对描述符与镜像 footer、
核算 hashtree 空间、对账 chain 公钥。

---

## 5. 镜像体积与 hashtree 空间

EROFS 分区刷进 super 时，fastboot 会按文件大小重设逻辑分区尺寸。
**但 AVB 要求 `image_size + tree_size` 必须放得下**，否则报
`Not enough space to resize partition` 或者写进去了却验不过。

实测（v5）：

| 分区 | data | tree | 文件 | 余量 |
|---|---|---|---|---|
| product | 1,069,264,896 | 8,425,472 | 1,089,757,184 | 12,066,816 |
| system | 531,222,528 | 4,190,208 | 541,450,240 | 6,037,504 |
| system_ext | 788,402,176 | 6,213,632 | 794,624,000 | **8,192** |

`system_ext` 只余 8 KB 是历史遗留：早期版本文件比分区小 24,576 B，
刷的时候设备自己做了 `Resizing 'system_ext_a' OKAY`。
现在已对齐到 794,624,000 B。

**教训**：改 `system_ext` 内容后一定要重新算 `tree_size` 和文件大小，
别只改 data。

---

## 6. 已知的构建期坑

| 症状 | 原因 | 处理 |
|---|---|---|
| `fastboot: error: Failed to find AVB_MAGIC at offset: 0` | Fedora `android-tools` 37.0.0p1 的 `--disable-verity` 路径 bug | 换 Google platform-tools 的 `fastboot`（37.0.3） |
| `Failed to boot into userspace fastboot` | 当前槽没有 recovery（fastbootd 住在 recovery 分区） | 见 [fastbootd.md](fastbootd.md) |
| 设备反复回 bootloader、`slot-retry-count` 被吃光 | `vbmeta_system` flags ≠ 0 | 重签为 flags 0 |
| 刷完 `-w` 后卡 logo 循环 | 另一槽 system 为空 + 原厂 boot | 判据是 `2717:ff40` MTP 枚举，不是「USB 消失」 |

---

## 7. 参考

- AOSP libavb：<https://android.googlesource.com/platform/external/avb/+/refs/heads/main/libavb/>
- RisingOS Revived：<https://github.com/RisingOS-Revived>
- 原厂底包：见 [artifacts.md](artifacts.md)
