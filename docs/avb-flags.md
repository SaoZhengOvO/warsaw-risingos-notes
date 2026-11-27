# 为什么 `vbmeta_system` 的 AVB flags 必须是 0

这是整个项目里**唯一一个不可恢复的致命错误**，也是最初 6 小时排查的全部症结。

## 症状

用 `--flags 3` 签出来的 `vbmeta_system.img` 刷进去之后：

- `fastboot reboot fastboot` → `Failed to boot into userspace fastboot; one or more components might be unbootable.`
- 设备直接回 bootloader
- `fastboot getvar slot-unbootable:a` → **`yes`**

关键是 `slot-unbootable` 一旦被标 `yes`，后续所有实验都会变成假阴性——
必须先 `fastboot --set-active=a` 清掉，否则连正确的镜像也测不出来。
这个坑让早期的 A/B 测试结果全部污染过一轮。

## 根因（AOSP 源码，逐字）

`external/avb/libavb/avb_slot_verify.c`，`load_and_verify_vbmeta()` 里：

```c
  if (is_main_vbmeta) {
    toplevel_vbmeta_flags = (AvbVBMetaImageFlags)vbmeta_header.flags;
  } else {
    if (vbmeta_header.flags != 0) {
      ret = AVB_SLOT_VERIFY_RESULT_ERROR_INVALID_METADATA;
      avb_error(full_partition_name,
                ": chained vbmeta image has non-zero flags\n");
      goto out;
    }
  }
```

**任何非顶层（chained）的 vbmeta，只要 `flags != 0`，立即 `INVALID_METADATA` 并 `goto out`。**

## 为什么这个错误不可恢复

同一个文件里的 `result_should_continue()` 决定「解锁状态下是否放行」：

```c
// 返回 false —— 致命，即使设备已解锁也不继续
AVB_SLOT_VERIFY_RESULT_ERROR_OOM
AVB_SLOT_VERIFY_RESULT_ERROR_IO
AVB_SLOT_VERIFY_RESULT_ERROR_INVALID_METADATA      // ← 我们撞的就是这个
AVB_SLOT_VERIFY_RESULT_ERROR_UNSUPPORTED_VERSION
AVB_SLOT_VERIFY_RESULT_ERROR_INVALID_ARGUMENT

// 返回 true —— 只是告警，解锁状态下继续启动
AVB_SLOT_VERIFY_RESULT_OK
AVB_SLOT_VERIFY_RESULT_ERROR_VERIFICATION          // 哈希对不上
AVB_SLOT_VERIFY_RESULT_ERROR_ROLLBACK_INDEX        // rollback 不够
AVB_SLOT_VERIFY_RESULT_ERROR_PUBLIC_KEY_REJECTED   // 签名不对
```

**这是理解整个 AVB 体系的关键**：在解锁设备上，
- 哈希对不上 → 告警，继续
- 签名密钥不对 → 告警，继续
- rollback index 不够 → 告警，继续
- **元数据非法 → 死**

所以签名密钥根本不是问题（我们用自建 RSA-4096 密钥重签过，一样能启动）；
`rollback_index` 也不是问题（设成 1793491200 或 0 都能过）。
**唯一能一票否决的，是 flags 与描述符结构的合法性。**

## 为什么上游会写 `--flags 3`

`--flags 3` = `HASHTREE_DISABLED(bit0) | VERIFICATION_DISABLED(bit1)`。

上游的意图是「把 verity 和校验都关掉，省得哈希对不上」。但这里有个逻辑矛盾：

> 如果一个 vbmeta 声明了 `HASHTREE_DISABLED`，却又带着 `system` / `system_ext` / `product`
> 的 `AvbHashtreeDescriptor`——这是**自相矛盾**的元数据。

`VERIFICATION_DISABLED` 更狠，见 `avb_slot_verify.c`：

```c
  if (vbmeta_header.flags & AVB_VBMETA_IMAGE_FLAGS_VERIFICATION_DISABLED) {
    avb_debug(...": VERIFICATION_DISABLED bit is set.\n");
    sub_ret = load_requested_partitions(ops, requested_partitions, ab_suffix, slot_data);
    ...
    goto out;
  }
```

一旦置位，**整个描述符区都不处理了，chained vbmeta 也不会被加载**。
所以对顶层 vbmeta 用 bit1 也会短路整条链——只是表现不像 chained 那样直接 `INVALID_METADATA`。

## 正确做法

```bash
# vbmeta_system.img —— 必须 flags 0
avbtool make_vbmeta_image \
  --output vbmeta_system.img \
  --flags 0 \
  --rollback_index 1793491200 \
  --rollback_index_location 2 \
  --include_descriptors_from_image system.img \
  --include_descriptors_from_image system_ext.img \
  --include_descriptors_from_image product.img \
  --key testkey.pem --algorithm SHA256_RSA4096 \
  --required_libavb_version_minor 0
```

注意最后那个 `--required_libavb_version_minor 0`——见 [`avb-descriptors.md`](avb-descriptors.md)，
它决定 `Minimum libavb version: 1.0`，写错同样是**致命**的 `UNSUPPORTED_VERSION`。

## 实测矩阵（曾经做过的 A/B）

在清干净 `slot-unbootable` 的前提下，只改 `vbmeta_system` 的 flags 与 RI：

| Flags | Rollback Index | `fastboot reboot fastboot` |
|---|---|---|
| 0 | 0 | ✅ 进 fastbootd |
| 0 | 1793491200 | ✅ 进 fastbootd |
| 1 | 0 | ❌ |
| 3 | 0 | ❌ |
| 3 | 1793491200 | ❌ |

**flags 是唯一决定变量，RI 无关。**

除此之外，把 `vbmeta_system` 的三条 hashtree 描述符拆成单条 / 双条 / 三条分别测，
**只要 flags=0 全部都能进 fastbootd**——说明描述符内容本身（哈希对不对）也不影响
bootloader 阶段。

## 附带结论：`--disable-verity --disable-verification` 是毒药

`fastboot --disable-verity --disable-verification flash vbmeta ...` 这个经典组合
会在刷写时**就地改写** vbmeta header 的 flags 位。对于顶层 vbmeta 它还能用（虽然会短路校验），
但对于 chained 的 `vbmeta_system`，用 `/usr/bin/fastboot`（Fedora android-tools 37.0.0p1）
直接报：

```
fastboot: error: Failed to find AVB_MAGIC at offset: 0
```

这不是镜像坏了，是那个版本的 fastboot 解析逻辑有 bug（镜像 offset 0 明明就是 `AVB0`）。
换成 Google platform-tools 37.0.3 能刷进去，但刷进去的是被改坏的 flags。

**结论：什么都不要加，镜像自己已经是 flags 0 了，直接 `fastboot flash vbmeta vbmeta.img`。**
