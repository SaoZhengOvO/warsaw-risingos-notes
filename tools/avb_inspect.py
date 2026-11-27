#!/usr/bin/env python3
"""avb_inspect.py — 体检一个 AVB 镜像的结构，只读。

不做任何校验（那是 avbtool verify_image 的活），只把**结构**摊平了给你看，
用来发现那些「看起来正常但其实致命」的问题：

  * chained vbmeta 的 flags 非 0        → 致命，见 docs/avb-flags.md
  * Minimum libavb version > 1.0        → 致命，见 docs/avb-descriptors.md
  * 描述符数量不对 / chain 重复          → 见 docs/avb-descriptors.md

用法：
    python3 avb_inspect.py vbmeta.img
    python3 avb_inspect.py --json vbmeta.img    # 机器可读

依赖：/usr/bin/avbtool（Fedora: dnf install android-tools）
"""

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import sys

AVBTOOL_CANDIDATES = ["/usr/bin/avbtool", "/usr/local/bin/avbtool"]

# AOSP 源码树里的位置（构建环境常用）：external/avb/avbtool.py
AVBTOOL_ENV = "AVBTOOL"


def load_avbtool(path=None):
    """加载 avbtool 为模块。

    查找顺序：显式参数 → $AVBTOOL → 常见系统路径。
    AOSP 构建环境里可以直接 `AVBTOOL=$ANDROID_BUILD_TOP/external/avb/avbtool.py`。

    注意：importlib.util.spec_from_file_location 对无 .py 后缀的文件会返回 None，
    必须用 spec_from_loader + SourceFileLoader。
    """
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


DESC_KIND = {
    "AvbHashDescriptor": "HASH",
    "AvbHashtreeDescriptor": "TREE",
    "AvbChainPartitionDescriptor": "CHAIN",
    "AvbPropertyDescriptor": "PROP",
}

# 这些结果在解锁设备上只是告警；其余都是硬失败
CONTINUABLE = {
    "OK",
    "ERROR_VERIFICATION",
    "ERROR_ROLLBACK_INDEX",
    "ERROR_PUBLIC_KEY_REJECTED",
}
FATAL = {
    "ERROR_OOM",
    "ERROR_IO",
    "ERROR_INVALID_METADATA",
    "ERROR_UNSUPPORTED_VERSION",
    "ERROR_INVALID_ARGUMENT",
}


def describe(avb, path):
    footer, header, descs, image_size = avb.Avb()._parse_image(
        avb.ImageHandler(path, read_only=True)
    )

    # 公钥 sha1：偏移量相对 aux block，不是文件绝对偏移
    raw = open(path, "rb").read()
    aux_start = 256 + header.authentication_data_block_size
    pk = raw[aux_start + header.public_key_offset:
             aux_start + header.public_key_offset + header.public_key_size]
    pk_sha1 = hashlib.sha1(pk).hexdigest() if pk else "-"

    chunks = []
    for d in descs:
        kind = DESC_KIND.get(type(d).__name__, type(d).__name__)
        e = {"kind": kind}
        name = getattr(d, "partition_name", None)
        if name:
            e["name"] = name
        if kind == "CHAIN":
            e["rollback_index_location"] = d.rollback_index_location
            e["key_sha1"] = hashlib.sha1(d.public_key).hexdigest()
        elif kind in ("HASH", "TREE"):
            e["image_size"] = d.image_size
            # AvbHashtreeDescriptor 没有 .digest，只有 .root_digest
            dig = getattr(d, "digest", None) or getattr(d, "root_digest", None)
            if dig:
                e["digest"] = dig.hex()
            salt = getattr(d, "salt", None)
            if salt:
                e["salt_sha1"] = hashlib.sha1(salt).hexdigest()
            if kind == "TREE":
                e["tree_size"] = d.tree_size
        elif kind == "PROP":
            def _txt(v):
                if isinstance(v, bytes):
                    return v.decode("utf-8", "replace")
                return str(v)
            e["key"] = _txt(getattr(d, "key", ""))
            e["value"] = _txt(getattr(d, "value", ""))
        chunks.append(e)

    return {
        "path": path,
        "file_size": os.path.getsize(path),
        "blob_size": 256 + header.authentication_data_block_size
                     + header.auxiliary_data_block_size,
        "libavb": f"{header.required_libavb_version_major}."
                  f"{header.required_libavb_version_minor}",
        "algorithm": header.algorithm_type,
        "flags": header.flags,
        "rollback_index": header.rollback_index,
        "rollback_index_location": header.rollback_index_location,
        "public_key_sha1": pk_sha1,
        "auth_block": header.authentication_data_block_size,
        "aux_block": header.auxiliary_data_block_size,
        "descriptor_count": len(descs),
        "descriptors": chunks,
    }


def warnings(info):
    """把文档里踩过的坑变成自动检查。"""
    out = []

    chains = [d for d in info["descriptors"] if d["kind"] == "CHAIN"]
    names = [d["name"] for d in chains]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        out.append(
            f"重复的 chain 描述符: {', '.join(dupes)} "
            f"(共 {len(chains)} 条 chain，期望去重后 {len(set(names))} 条)。"
            " 见 docs/avb-descriptors.md"
        )

    if info["libavb"] != "1.0":
        out.append(
            f"Minimum libavb version = {info['libavb']}，而原厂与官方产物都是 1.0。"
            " 若设备内置 libavb 较老会触发致命的 UNSUPPORTED_VERSION。"
            " 重建时加 --required_libavb_version_minor 0。见 docs/avb-descriptors.md"
        )

    if info["descriptor_count"] == 34 and len(chains) == 3 and not dupes:
        out.append("描述符集合符合原厂基线（34 条 = 3 CHAIN + 21 PROP + 4 HASH + 6 TREE）")

    return out


def fatal_checks(info):
    """能一票否决启动的项。"""
    out = []
    is_likely_toplevel = info["rollback_index_location"] == 0 and \
                         any(d["kind"] == "CHAIN" for d in info["descriptors"])

    if not is_likely_toplevel and info["flags"] != 0:
        out.append(
            f"flags = {info['flags']} 而这是 chained vbmeta —— "
            "libavb 会判 INVALID_METADATA 并不可恢复地中止。"
            " 必须 --flags 0。见 docs/avb-flags.md"
        )
    if is_likely_toplevel and (info["flags"] & 0b10):
        out.append(
            f"flags = {info['flags']} 且 bit1 (VERIFICATION_DISABLED) 已置位 —— "
            "整条链会被短路，所有描述符都不处理。见 docs/avb-flags.md"
        )
    return out


def print_human(info):
    print(f"\n=== {info['path']} ===")
    print(f"  文件大小              {info['file_size']:,} B")
    print(f"  vbmeta blob           {info['blob_size']:,} B "
          f"(auth {info['auth_block']:,} + aux {info['aux_block']:,})")
    print(f"  Minimum libavb         {info['libavb']}")
    print(f"  Algorithm              {info['algorithm']} (2 = SHA256_RSA4096)")
    print(f"  Flags                  {info['flags']}")
    print(f"  Rollback Index         {info['rollback_index']}")
    print(f"  Rollback Index Loc     {info['rollback_index_location']}")
    print(f"  Public key (sha1)      {info['public_key_sha1']}")
    print(f"  描述符数量              {info['descriptor_count']}")

    by_kind = {}
    for d in info["descriptors"]:
        by_kind.setdefault(d["kind"], []).append(d)
    for kind in ("CHAIN", "HASH", "TREE", "PROP"):
        items = by_kind.get(kind, [])
        if not items:
            continue
        print(f"\n  -- {kind} ({len(items)}) --")
        for d in items:
            if kind == "CHAIN":
                print(f"     {d['name']:<16} loc={d['rollback_index_location']} "
                      f"key={d['key_sha1'][:16]}")
            elif kind in ("HASH", "TREE"):
                extra = f" tree={d['tree_size']:,}" if kind == "TREE" else ""
                print(f"     {d['name']:<16} size={d['image_size']:>14,}"
                      f"{extra}  digest={d.get('digest','-')[:16]}")
            elif kind == "PROP":
                print(f"     {d['key']} = {d['value'][:64]}")

    warns = warnings(info)
    if warns:
        print("\n  -- 检查项 --")
        for w in warns:
            print(f"     • {w}")

    fatals = fatal_checks(info)
    if fatals:
        print("\n  !! 致命问题 !!")
        for f in fatals:
            print(f"     ✗ {f}")
    else:
        print("\n  ✓ 未发现已知的致命结构问题")

    print()


def main():
    ap = argparse.ArgumentParser(description="AVB 镜像结构体检（只读）")
    ap.add_argument("images", nargs="+", help="要检查的镜像路径")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument(
        "--avbtool",
        default=None,
        help="avbtool 路径（默认查 $AVBTOOL 与 /usr/bin/avbtool）",
    )
    args = ap.parse_args()

    avb = load_avbtool(args.avbtool)
    results = [describe(avb, p) for p in args.images]

    if args.json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
        return

    for info in results:
        print_human(info)

    bad = sum(len(fatal_checks(i)) for i in results)
    if bad:
        print(f">>> 共发现 {bad} 个致命问题")
        sys.exit(1)
    print(">>> 全部通过结构检查")


if __name__ == "__main__":
    main()
