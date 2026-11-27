# 顶层 vbmeta 必须保留原厂的 34 个描述符

第二个致命问题，比 flags 那个更隐蔽，因为它的失败表现和 flags 那条**一模一样**
（都报 `Failed to boot into userspace fastboot`），极容易混在一起排查。

## 症状

自己 `avbtool make_vbmeta_image` 造了个顶层 `vbmeta.img`，只带真正会刷的那几个分区
（`dtbo` / `init_boot` / `vendor_boot`），flags=0、libavb 1.0、签名也对，
刷进去——**进不了 fastbootd，槽被打哑**。

## 结论

顶层 `vbmeta.img` 必须保留原厂的 **全部 34 个描述符**：

| 类型 | 数量 | 内容 |
|---|---|---|
| `AvbChainPartitionDescriptor` | **3** | `boot`(loc 3) / `recovery`(loc 1) / `vbmeta_system`(loc 2) |
| `AvbPropertyDescriptor` | **21** | `com.android.build.*.fingerprint`、`*.security_patch` 等 |
| `AvbHashDescriptor` | **4** | `dtbo` / `init_boot` / `pvmfw` / `vendor_boot` |
| `AvbHashtreeDescriptor` | **6** | `mi_ext` / `mi_product` / `odm` / `system_dlkm` / `vendor` / `vendor_dlkm` |
| **合计** | **34** | |

实测过的对照：

| 顶层描述符集合 | 结果 |
|---|---|
| 只有 `dtbo`/`init_boot`/`vendor_boot`（3 条 hash，无 chain） | ❌ |
| 3 条 hash + chain | ❌ |
| 无 chain 无描述符（纯空壳） | ❌ |
| 原厂 34 条全集（boot chain loc 改 3 或 4） | ✅ |
| 原厂 34 条全集 + boot/init_boot/vendor_boot 哈希换成自编译镜像 | ✅ |

**只要少了描述符就死。** 为什么，官方文档没写清楚，但从 libavb 的行为看，
顶层 vbmeta 的描述符集合定义了「这个 slot 由哪些分区组成」，
bootloader（或者 XBL 里的校验逻辑）会拿它跟实际分区布局对账，对不上就认为系统不完整。

## 那 `pvmfw` / `odm` / `vendor` 这些没刷的分区怎么办

它们**必须保留描述符，但哈希指向原厂**。

因为我们没刷这些分区——设备上跑的就是原厂内容（`vendor` / `odm` / `vendor_dlkm` /
`system_dlkm` / `mi_ext` / `mi_product` 全部来自底包 `OS4.0.8.0.XHPCNXM`），
所以描述符指向原厂镜像的哈希是**完全自洽**的。

```python
# 从原厂 vbmeta.img 读出全部描述符，丢掉 chain，替换真正刷了的分区
all_descs = parse_descriptors(stock_vbmeta)
new_descs = [d for d in all_descs if not isinstance(d, AvbChainPartitionDescriptor)]
for d in new_descs:
    if d.partition_name in ('dtbo', 'init_boot', 'vendor_boot'):
        # 用实际要刷的镜像自带 footer 里的描述符替换
        d = parse_descriptors(our_image)[d.partition_name]
# 再手工追加 3 条 chain
```

这正是最终生效方案的做法。

## 顺带的坑：`--include_descriptors_from_image` + `--chain_partition` 会产生重复 chain

如果这么写：

```bash
avbtool make_vbmeta_image --output vbmeta.img \
  --include_descriptors_from_image stock_vbmeta.img \   # ← 这里面本来就有 3 条 chain
  --chain_partition boot:3:boot_key.avbpubkey \          # ← 又加 3 条
  ...
```

会得到一个 **37 个描述符**的 vbmeta（`boot` / `recovery` / `vbmeta_system` 的 chain **各两份**）。

这个虽然**实测不影响启动**（脏但不致命），但没有任何理由留着。正确做法是先过滤掉原厂的
chain，再自己加。

## 另一个致命项：`required_libavb_version` 必须 1.0

`external/avb/libavb/avb_vbmeta_image.c`：

```c
  if ((h.required_libavb_version_major != AVB_VERSION_MAJOR) ||
      (h.required_libavb_version_minor > AVB_VERSION_MINOR)) {
    avb_error("Mismatch between image version and libavb version.\n");
    ret = AVB_VBMETA_VERIFY_RESULT_UNSUPPORTED_VERSION;
    goto out;
  }
```

而 `UNSUPPORTED_VERSION` 在 `result_should_continue()` 里返回 **false（致命）**。

| 产物 | `Minimum libavb version` |
|---|---|
| 原厂 `vbmeta.img` | **1.0** |
| 原厂 `vbmeta_system.img` | **1.0** |
| RisingOS v2 `vbmeta.img` | **1.0** |
| `avbtool 1.4.0` 默认生成 | **1.1 ~ 1.3** ← 危险 |

`avbtool` 会按你用到的特性自动抬高这个值。要强制 1.0：

```bash
avbtool make_vbmeta_image ... --required_libavb_version_minor 0
```

用 Python API 时是 `_generate_vbmeta_blob()` 的**第 20 个位置参数**：

```python
blob = t._generate_vbmeta_blob(
    "SHA256_RSA4096", key_path, None, descriptors,
    False, False,              # use_ab / do_not_use_ab
    rollback_index, flags, rollback_index_location,
    {}, None, None, None, None, None, None,
    "avbtool 1.4.0", "",
    0)                         # ← 这个 0 就是 required_libavb_version_minor
```

## avbtool header 字段偏移（踩过 3 次）

手写解析时这些偏移必须准确。`AvbVBMetaImageHeader` 是**大端**、`SIZE = 256`：

| 偏移 | 类型 | 字段 |
|---|---|---|
| 0 | `4s` | magic `AVB0` |
| 4 | `L` | required_libavb_version_major |
| 8 | `L` | required_libavb_version_minor |
| 12 | `Q` | authentication_data_block_size |
| 20 | `Q` | auxiliary_data_block_size |
| 28 | `L` | algorithm_type |
| 32 / 40 | `Q` | hash_offset / hash_size |
| 48 / 56 | `Q` | signature_offset / signature_size |
| 64 / 72 | `Q` | public_key_offset / public_key_size |
| 80 / 88 | `Q` | public_key_metadata_offset / public_key_metadata_size |
| 96 / 104 | `Q` | descriptors_offset / descriptors_size |
| **112** | `Q` | **rollback_index** |
| **120** | `L` | **flags** |
| **124** | `L` | **rollback_index_location** |
| 128 | `47s` | release_string |

**flags / rollback_index / rollback_index_location 在 offset 112 / 120 / 124**。
早先按 72 / 76 / 80 读，读到的是 `public_key_size` / `public_key_metadata_offset`，
得出一整张错的对照表，浪费了很多时间。

**更靠谱的做法**：直接让 `avbtool` 解析，别手写。

```python
import importlib.util, importlib.machinery, sys
spec = importlib.util.spec_from_loader(
    "avbtool", importlib.machinery.SourceFileLoader("avbtool", "/usr/bin/avbtool"))
avb = importlib.util.module_from_spec(spec); sys.modules["avbtool"] = avb
spec.loader.exec_module(avb)

footer, header, descs, image_size = avb.Avb()._parse_image(
    avb.ImageHandler("vbmeta.img", read_only=True))
print(header.rollback_index, header.flags, header.rollback_index_location)
```

注意 `importlib.util.spec_from_file_location("avbtool", "/usr/bin/avbtool")` 会返回 `None`
（`/usr/bin/avbtool` 没有 `.py` 后缀），必须用 `spec_from_loader` + `SourceFileLoader`。

## 描述符的二进制结构（另一台机器上的 agent 踩过 5 次）

- 每个描述符 = `64 位 tag` + `64 位 num_bytes_following` + 内容
- **所有偏移相对 aux block 起始**，而 `aux_start = 256 + authentication_data_block_size`
- `AvbChainPartitionDescriptor` 里公钥紧跟 `76 + name_len` 字节，**没有 8 字节对齐填充**
- Hashtree 的 verity 树：digest 槽必须 **32 字节**（sha1 只有 20 字节，后面补 12 个零）
- 树的层级从顶层往下，计算时是 **level N → level 0 逆序**

按这套规则复算一个 788 MB 的 `system_ext`：

```
level 尺寸 [6160384, 49152, 4096]  总和 6213632
声明的 tree_size 6213632           ← 精确相等
root 复算 6121ec72666d3c73b292630b27931b29aadee58c
声明的 root 6121ec72...             ← 完全一致
```

两套独立实现算出同一个 root，说明规则理解无误。

> 顺便：`avbtool` 的 `info_image` 里 `Original image size` **不等于文件大小**，
> 它只覆盖被哈希的数据区。例：`pvmfw.img` 文件 1,048,576 B，但 `Original image size: 761856`。
> 别把这两个数搞混。
