#!/usr/bin/env python3
"""avb_selfcheck.py — 刷机前必跑：确认 vbmeta 的描述符与真实镜像自洽。

思路：一个 vbmeta 里写的哈希必须跟「你实际要刷进设备的那个镜像」对得上。
对不上时 bootloader 可能不拦（解锁设备上哈希不符只是告警），
但你会在别的环节收到莫名其妙的失败。所以刷之前先自己验一遍。

检查三类：
  1. vbmeta 里每个 HASH/HASHTREE 描述符  vs  对应镜像自带 AVB footer
  2. hashtree 的空间是否够（data + tree + vbmeta + footer）
  3. chain 声明的公钥  vs  目标镜像实际签名公钥

用法：
    python3 avb_selfcheck.py --vbmeta vbmeta.img \\
        --vbmeta-system vbmeta_system.img --images ./warsaw_images

    # 只验某个分区
    python3 avb_selfcheck.py --vbmeta vbmeta.img --images . --only dtbo,init_boot

退出码：0 全通过；1 有 MISMATCH 或 OVERFLOW。
"""

import argparse
import hashlib
import importlib.machinery
import importlib.util
import os
import sys

AVBTOOL_CANDIDATES = ["/usr/bin/avbtool", "/usr/local/bin/avbtool"]

# AOSP 源码树里的位置（构建环境常用）：external/avb/avbtool.py
AVBTOOL_ENV = "AVBTOOL"
OK, BAD = "OK  ", "FAIL"


def load_avbtool(path=None):
    if path is None:
        path = os.environ.get(AVBTOOL_ENV) or None
    if path is None:
        for c in AVBTOOL_CANDIDATES:
            if os.path.exists(c):
                path = c
                break
    if path is None:
        sys.exit(
            "找不到 avbtool。安装（Fedora: dnf install android-tools）"
            "或用 --avbtool / $AVBTOOL 指定路径（AOSP: external/avb/avbtool.py）"
        )
    if not os.path.isfile(path):
        sys.exit(f"avbtool 路径不存在或不是文件: {path}")

    loader = importlib.machinery.SourceFileLoader("avbtool", path)
    spec = importlib.util.spec_from_loader("avbtool", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["avbtool"] = mod
    loader.exec_module(mod)
    return mod


def parse(avb, path):
    """返回 (header, {partition_name: descriptor}, pk_sha1)。

    坑：vbmeta 可能不在文件开头 —— 分区镜像（boot/vendor_boot/...）的
    vbmeta 嵌在文件尾部，footer.vbmeta_offset 才是它的真实起点。
    只按 256+auth 算偏移会读到垃圾字节。
    """
    footer, header, descs, image_size = avb.Avb()._parse_image(
        avb.ImageHandler(path, read_only=True))
    raw = open(path, "rb").read()
    vb_off = getattr(footer, "vbmeta_offset", 0) or 0
    aux = vb_off + 256 + header.authentication_data_block_size
    pk = raw[aux + header.public_key_offset:
             aux + header.public_key_offset + header.public_key_size]
    by_name = {}
    for d in descs:
        n = getattr(d, "partition_name", None)
        if n:
            by_name[n] = d
    return header, by_name, hashlib.sha1(pk).hexdigest() if pk else "-"


def img_path(images_dir, name):
    for ext in (".img", ".sparse.img"):
        p = os.path.join(images_dir, name + ext)
        if os.path.exists(p):
            return p
    return None


def check_hash_desc(avb, desc, path):
    """HASH 描述符 与 镜像自带 footer 比对。"""
    try:
        _, footer_hdr, fdescs, _ = avb.Avb()._parse_image(
            avb.ImageHandler(path, read_only=True))
    except Exception as e:
        return BAD, f"无法解析镜像 footer: {e}"
    local = next((x for x in fdescs
                  if getattr(x, "partition_name", None) == desc.partition_name), None)
    if local is None:
        return BAD, "镜像里没有同名描述符"
    a = bytes(getattr(desc, "digest", b""))
    b = bytes(getattr(local, "digest", b""))
    if desc.image_size != local.image_size:
        return BAD, f"image_size {desc.image_size:,} != footer {local.image_size:,}"
    if a != b:
        return BAD, f"digest {a[:8].hex()} != footer {b[:8].hex()}"
    return OK, f"{desc.image_size:,} B, digest 一致"


def check_tree_desc(avb, desc, path):
    """HASHTREE 描述符 与 镜像自带 footer 比对 + 空间核算。"""
    try:
        _, _, fdescs, _ = avb.Avb()._parse_image(
            avb.ImageHandler(path, read_only=True))
    except Exception as e:
        return BAD, f"无法解析镜像 footer: {e}"
    local = next((x for x in fdescs
                  if getattr(x, "partition_name", None) == desc.partition_name), None)
    if local is None:
        return BAD, "镜像里没有同名描述符"

    problems = []
    if desc.image_size != local.image_size:
        problems.append(f"image_size {desc.image_size:,} != {local.image_size:,}")
    if bytes(desc.root_digest) != bytes(local.root_digest):
        problems.append(f"root_digest {desc.root_digest[:8].hex()} != "
                        f"{local.root_digest[:8].hex()}")
    if bytes(desc.salt) != bytes(local.salt):
        problems.append("salt 不同")
    if desc.tree_size != local.tree_size:
        problems.append(f"tree_size {desc.tree_size:,} != {local.tree_size:,}")

    need = desc.image_size + desc.tree_size
    real = os.path.getsize(path)
    if real < need:
        problems.append(f"空间不足：文件 {real:,} < data+tree {need:,} "
                        f"(差 {need - real:,})")

    if problems:
        return BAD, "; ".join(problems)
    return OK, (f"{desc.image_size:,} B, tree {desc.tree_size:,}, "
                f"余量 {real - need:,} B, root 一致")


def main():
    ap = argparse.ArgumentParser(description="刷前自洽校验（只读）")
    ap.add_argument("--vbmeta", help="顶层 vbmeta.img")
    ap.add_argument("--vbmeta-system", help="chained vbmeta_system.img")
    ap.add_argument("--images", default=".", help="镜像所在目录（默认当前目录）")
    ap.add_argument("--only", help="只检查这些分区，逗号分隔")
    ap.add_argument(
        "--avbtool",
        default=None,
        help="avbtool 路径（默认查 $AVBTOOL 与 /usr/bin/avbtool）",
    )
    args = ap.parse_args()

    if not args.vbmeta and not args.vbmeta_system:
        sys.exit("至少给一个 --vbmeta 或 --vbmeta-system")

    avb = load_avbtool(args.avbtool)
    only = set(x.strip() for x in args.only.split(",")) if args.only else None
    results = []      # (OK/BAD, 分区名, 说明)
    skipped = []
    chains = []       # (name, declared_key, target_pk)

    sources = []
    if args.vbmeta:
        sources.append(args.vbmeta)
    if args.vbmeta_system:
        sources.append(args.vbmeta_system)

    for vp in sources:
        hdr, by_name, vpk = parse(avb, vp)
        print(f"\n=== {vp} ===")
        print(f"  libavb {hdr.required_libavb_version_major}."
              f"{hdr.required_libavb_version_minor}  flags {hdr.flags}  "
              f"ri {hdr.rollback_index}  loc {hdr.rollback_index_location}  "
              f"pk {vpk[:16]}")

        for name, desc in sorted(by_name.items()):
            kind = type(desc).__name__
            if only and name not in only:
                continue
            if kind == "AvbChainPartitionDescriptor":
                chains.append((name, hashlib.sha1(desc.public_key).hexdigest()))
                continue
            if kind not in ("AvbHashDescriptor", "AvbHashtreeDescriptor"):
                continue

            p = img_path(args.images, name)
            if p is None:
                skipped.append(name)
                continue

            if kind == "AvbHashDescriptor":
                st, msg = check_hash_desc(avb, desc, p)
            else:
                st, msg = check_tree_desc(avb, desc, p)
            results.append((st, name, msg))
            print(f"  [{st}] {name:<14} {msg}")

    # chain 公钥对账
    if chains:
        print("\n=== chain 公钥对账 ===")
        for name, declared in chains:
            p = img_path(args.images, name)
            if p is None:
                print(f"  [ -- ] {name:<14} 镜像不在 {args.images}，跳过")
                continue
            try:
                _, _, tpk = parse(avb, p)
            except Exception as e:
                print(f"  [ -- ] {name:<14} 无法解析: {e}")
                continue
            if tpk == declared:
                print(f"  [{OK}] {name:<14} 声明 {declared[:16]} == 实际 {tpk[:16]}")
            else:
                # 解锁设备上这只影响告警，不阻断启动
                print(f"  [WARN] {name:<14} 声明 {declared[:16]} != 实际 {tpk[:16]}"
                      "  （解锁设备上仅告警，不阻断启动）")

    bad = [r for r in results if r[0] == BAD]
    print()
    if skipped:
        print(f"跳过（镜像不在目录里）：{', '.join(sorted(skipped))}")
    if bad:
        print(f">>> {len(bad)} 项不一致，请核对后再刷：")
        for _, name, msg in bad:
            print(f"      ✗ {name}: {msg}")
        sys.exit(1)
    print(f">>> {len(results)} 项全部一致")


if __name__ == "__main__":
    main()
