# 产物清单与获取方式

**本仓库不放镜像**。理由是：单个 `super` 就 11 GB，git 这种线性 diff 的存储
完全不适合分发二进制；而且这些镜像是可以重建的（见
[`build.md`](build.md)），不值得进版本库。

镜像全部放在 NAS 上，通过 SMB 共享。

## NAS 位置

```
//192.168.2.191/Document/deepseekharness-workspace/warsaw-risingos-build/
```

一个 SMB 客户端就够：

```bash
smbclient //192.168.2.191/Document -U '<user>%<pass>' -c 'cd deepseekharness-workspace\warsaw-risingos-build; ls'
```

## 当前版本（v5）

### 增量补刷包（3 个镜像，757 MB）

```
warsaw-v5-update-3imgs.zip
  sha256  93b9f7d3cf07c62c09568f88a9d9c5316c0c50a7428581f56bc979c7d7653d17
  12288      vbmeta.img
  4096       vbmeta_system.img
  794624000  system_ext.img
             SHA256SUMS
```

这就是日常刷新版需要的全部——**只刷这 3 个**，不动 boot 链、不清数据：

```bash
fastboot flash vbmeta        vbmeta.img
fastboot flash vbmeta_system vbmeta_system.img
# 以下需要 fastbootd
fastboot flash system_ext    system_ext.img
```

### 完整 dist（9 件镜像 + 卡刷包）

```
dist/RisingOS-9-261126-CORE-COMMUNITY-warsaw-public-test-key-UNTESTED/
```

| 文件 | 大小 | sha256 |
|---|---|---|
| `boot.img` | 100,663,296 | `3236645f…` （原厂 stock） |
| `init_boot.img` | 8,388,608 | `fbd58ad0…` （原厂 stock） |
| `vendor_boot.img` | 100,663,296 | `4c84bf52…` （原厂 stock） |
| `dtbo.img` | 18,874,368 | `a0464465…` （原厂 stock） |
| `vbmeta.img` | 12,288 | `9d9237f5…` |
| `vbmeta_system.img` | 4,096 | `993381a3…` （挖孔屏适配版） |
| `system.img` | 541,450,240 | `42aadd84…` |
| `system_ext.img` | 794,624,000 | `b7a91e18…` |
| `product.img` | 1,089,757,184 | `f3ff89eb…` （挖孔屏适配版） |

> **注意**：`boot` / `init_boot` / `vendor_boot` / `dtbo` 四件是**原厂 stock 的副本**，
> sha256 与官方 `OS4.0.8.0.XHPCNXM` 包里的完全一致。这是刻意为之——
> 见 [`dead-ends.md`](dead-ends.md) 第 13 条。

### 热修包（只有 D2 相关的三件套）

```
warsaw-v5-m3-ui-fix.zip     ← 最新，Material 3 新界面
  d2_hotfix/WarsawD2Control.apk     107,955 B  45f78831…
  d2_hotfix/libwarsaw_d2_jni.so      13,848 B  0d11bc29…
  d2_hotfix/d2ctl                    20,176 B  6d27971c…
```

这三个文件的 sha256 与 `system_ext.img` 里打包的**逐字节相同**，可以互相印证。
如果只想换 D2 的 APK 而不想刷整个 `system_ext`，可以用这个。

## 官方底包

救援用，以及需要原厂 `vendor` / `odm` / `recovery` 时用：

```
warsaw_images_OS4.0.8.0.XHPCNXM_20261030.0000.00_17.0_cn_d507a3debd.tgz
https://bkt-sgp-miui-ota-update-alisgp.oss-ap-southeast-1.aliyuncs.com/OS4.0.8.0.XHPCNXM/
  11,894,992,309 B
```

解开后的关键内容：

```
warsaw_images_OS4.0.8.0.XHPCNXM_17.0/
  flash_all.sh                     ← 全刷
  flash_all_except_storage.sh      ← 全刷保留数据（推荐）
  flash_all_lock.sh                ← 全刷并回锁（绝对不要用）
  flash_gen_crc_list.py
  misc.txt
  images/
    boot.img          100,663,296
    init_boot.img       8,388,608
    vendor_boot.img   100,663,296
    dtbo.img           18,874,368
    vbmeta.img             12,288
    vbmeta_system.img       4,096
    recovery.img      104,857,600   ← 内含 fastbootd！
    super.img      11,107,428,876   ← Android sparse 格式
    pvmfw.img           1,048,576
    misc.img                8,192   ← 全 0
    ...
    anti_version.txt            = 1
    platform_security_patch.txt = 2026-09-01
```

`super.img` 是 **Android sparse** 格式，`lpdump` 直接读会报
`Logical partition metadata has invalid geometry magic signature`，
要先转 raw：

```bash
simg2img super.img super_raw.img        # → 11,034,427,392 B
lpdump super_raw.img
```

## 原厂 super 布局（留着备查）

Metadata version 10.2、slot count 3、Header flags `virtual_ab_device`。

| 分区 | group | sectors | 起始 | 大小 |
|---|---|---|---|---|
| `odm_a` | qti_dynamic_partitions_a | 0..6490671 | 2048 | 3,323,224,064 B |
| `product_a` | qti_dynamic_partitions_a | 0..9881655 | 6494208 | 5,059,407,872 B |
| `system_a` | qti_dynamic_partitions_a | 0..1908735 | 16377856 | 977,272,832 B |
| `system_dlkm_a` | qti_dynamic_partitions_a | 0..29871 | 18286592 | 15,294,464 B |
| `system_ext_a` | qti_dynamic_partitions_a | 0..1594639 | 18317312 | 816,455,680 B |
| `vendor_a` | qti_dynamic_partitions_a | 0..1450455 | 19912704 | 742,633,472 B |
| `vendor_dlkm_a` | qti_dynamic_partitions_a | 0..172895 | 21364736 | 88,522,752 B |
| `mi_product_a` | qti_dynamic_partitions_a | 0..679 | 21538816 | 348,160 B |
| `mi_ext_a` | qti_dynamic_partitions_a | 0..233863 | 21540864 | 119,738,368 B |

**b 槽全部为空**（extents 全 0）。

Group `qti_dynamic_partitions_a` / `_b` 各 max `13,411,287,040 B`。

抽出三个分区做对照：

```bash
lpunpack --slot 0 --partition system_a --partition system_ext_a \
         --partition product_a super_raw.img stock_dyn/
```

三者都是 EROFS，`Algorithm: NONE`（未签名，只有 hash 描述符供 `vbmeta_system` 校验）。
