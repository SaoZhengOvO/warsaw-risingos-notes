#!/usr/bin/env python3
"""bootimg_info.py — 从 Android boot 镜像里扒信息，只读。

支持 Boot Image Header v0 / v1 / v2 / v3 / v4。
主要用途是回答刷机时反复出现的三个问题：

  1. 这个 boot.img 的内核版本到底是什么？（和 vendor_dlkm 的 vermagic 对不对得上）
  2. 它的 AVB 元数据是什么？（rollback index、签名公钥）
  3. 它带不带 ramdisk？（v4 里 ramdisk 可能为 0，init 在 init_boot 里）

用法：
    python3 bootimg_info.py boot.img
    python3 bootimg_info.py boot.img --ikconfig     # 顺带扒内核 CONFIG
    python3 bootimg_info.py --json boot.img

依赖：只用标准库。
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import struct
import sys

MAGIC = b"ANDROID!"
BOOT_MAGIC_SIZE = 8


def parse_header(data):
    """返回 dict。字段布局随 header_version 变化。

    v0/v1/v2: page_size@0x24, header_version@0x28, os_version@0x2c, cmdline@0x40[512]
    v3/v4:    os_version@0x10, header_size@0x14, header_version@0x28,
              cmdline@0x2c[1536], v4 另有 kernel_addr@0x62c / ramdisk_addr@0x630 /
              vendor_ramdisk_size@0x634 / dtb_size@0x638 / dtb_addr@0x63c(u64)
            页面大小固定 4096。
    """
    if data[:8] != MAGIC:
        raise ValueError("不是 Android boot 镜像（magic 不是 ANDROID!）")

    hs = struct.unpack_from("<I", data, 0x14)[0]
    is_v3plus = hs in (1584, 2128) or (1024 <= hs <= 4096 and hs % 16 == 0)

    h = {}
    if is_v3plus:
        kernel_size = struct.unpack_from("<I", data, 0x08)[0]
        ramdisk_size = struct.unpack_from("<I", data, 0x0c)[0]
        os_version = struct.unpack_from("<I", data, 0x10)[0]
        header_version = struct.unpack_from("<I", data, 0x28)[0]
        if header_version not in (3, 4):
            raise ValueError(f"offset 0x28 处 header_version={header_version} 不合法")
        h.update({
            "kernel_size": kernel_size,
            "ramdisk_size": ramdisk_size,
            "os_version_raw": f"0x{os_version:08x}",
            "os_version_parsed": decode_os_version(os_version),
            "header_version": header_version,
            "header_size": hs,
            "page_size": 4096,
            "cmdline": data[0x2c:0x2c + 1536].split(b"\x00")[0].decode("utf-8", "replace"),
            "kernel_addr": f"0x{struct.unpack_from('<I', data, 0x62c)[0]:08x}"
                           if header_version == 4 else "-",
            "ramdisk_addr": f"0x{struct.unpack_from('<I', data, 0x630)[0]:08x}"
                            if header_version == 4 else "-",
        })
        if header_version == 4:
            h["vendor_ramdisk_size"] = struct.unpack_from("<I", data, 0x634)[0]
            h["dtb_size"] = struct.unpack_from("<I", data, 0x638)[0]
            h["dtb_addr"] = f"0x{struct.unpack_from('<Q', data, 0x63c)[0]:x}"
        return h

    # v0 / v1 / v2
    kernel_size, kernel_addr, ramdisk_size, ramdisk_addr = \
        struct.unpack_from("<4I", data, 0x08)
    second_size = struct.unpack_from("<I", data, 0x18)[0]
    page_size = struct.unpack_from("<I", data, 0x24)[0] or 2048
    header_version = struct.unpack_from("<I", data, 0x28)[0]
    os_version = struct.unpack_from("<I", data, 0x2c)[0] if header_version >= 2 else 0
    h.update({
        "kernel_size": kernel_size,
        "kernel_addr": f"0x{kernel_addr:08x}",
        "ramdisk_size": ramdisk_size,
        "ramdisk_addr": f"0x{ramdisk_addr:08x}",
        "second_size": second_size,
        "page_size": page_size,
        "header_version": header_version,
        "header_size": None,
        "os_version_raw": f"0x{os_version:08x}",
        "os_version_parsed": decode_os_version(os_version),
        "cmdline": data[0x40:0x40 + 512].split(b"\x00")[0].decode("utf-8", "replace"),
    })
    return h


def parse_vendor_header(data):
    """vendor_boot 用 VNDRBOOT magic，布局与 boot 完全不同。

    struct vendor_boot_img_hdr_v3 {
        uint8_t  magic[8];              // 0x000
        uint32_t header_version;        // 0x008
        uint32_t page_size;             // 0x00c
        uint32_t kernel_addr;           // 0x010
        uint32_t ramdisk_addr;          // 0x014
        uint32_t vendor_ramdisk_size;   // 0x018
        uint8_t  cmdline[2048];         // 0x01c
        uint32_t tags_addr;             // 0x81c
        uint8_t  name[16];              // 0x820
        uint32_t header_size;           // 0x830
        uint32_t dtb_size;              // 0x834
        uint64_t dtb_addr;              // 0x838
    };  // 2128 bytes
    """
    fn = lambda off, fmt: struct.unpack_from(fmt, data, off)[0]
    return {
        "header_version": fn(0x08, "<I"),
        "page_size": fn(0x0c, "<I"),
        "kernel_addr": f"0x{fn(0x10, '<I'):08x}",
        "ramdisk_addr": f"0x{fn(0x14, '<I'):08x}",
        "vendor_ramdisk_size": fn(0x18, "<I"),
        "cmdline": data[0x1c:0x1c + 2048].split(b"\x00")[0].decode("utf-8", "replace"),
        "tags_addr": f"0x{fn(0x81c, '<I'):08x}",
        "header_size": fn(0x830, "<I"),
        "dtb_size": fn(0x834, "<I"),
        "dtb_addr": f"0x{fn(0x838, '<Q'):x}",
        "kernel_size": 0,
        "ramdisk_size": 0,
        "os_version_raw": "n/a",
        "os_version_parsed": None,
    }


def decode_os_version(v):
    """os_version 是 32 位：<A.B.C>/<year-month>，如 0x220001ab。"""
    if v == 0:
        return None
    a = (v >> 25) & 0x7F
    b = (v >> 18) & 0x7F
    c = (v >> 11) & 0x7F
    year = ((v >> 4) & 0x7F) + 2000
    month = v & 0xF
    return f"{a}.{b}.{c} / {year}-{month:02d}"


def parse_avb_footer(data, size):
    """从文件尾部找 AVB0 footer。返回 dict 或 None。"""
    if size < 64:
        return None
    tail = data[-64:]
    if tail[:4] != b"AVBf":
        return None
    # AvbFooter 是 BIG-ENDIAN
    _ver_major, _ver_minor = struct.unpack_from(">II", tail, 4)
    orig_size, vbmeta_off, vbmeta_size = struct.unpack_from(">QQQ", tail, 12)
    return {
        "original_image_size": orig_size,
        "vbmeta_offset": vbmeta_off,
        "vbmeta_size": vbmeta_size,
    }


def find_ikconfig(data):
    """在 kernel 段里找 IKCFG_ST ... IKCFG_ED 包裹的 gzip 配置块。"""
    start = data.find(b"IKCFG_ST")
    if start < 0:
        return None
    end = data.find(b"IKCFG_ED", start)
    if end < 0:
        return None
    blob = data[start + 8:end]
    try:
        raw = gzip.decompress(blob)
    except Exception:
        return None
    return raw.decode("utf-8", "replace")


def parse_kernel_version(data):
    """kernel 段头部的版本字符串（自解压器里那句 Linux version ...）。"""
    idx = data.find(b"Linux version ")
    if idx < 0:
        return None
    end = data.find(b"\x00", idx)
    return data[idx:end].decode("utf-8", "replace")


def sha256_range(data, start, length):
    return hashlib.sha256(data[start:start + length]).hexdigest()


def inspect(path, want_ikconfig=False):
    data = open(path, "rb").read()
    size = len(data)
    is_vendor = data[:8] == b"VNDRBOOT"
    h = parse_vendor_header(data) if is_vendor else parse_header(data)
    hv = h.get("header_version", 0)
    page = h["page_size"] or 2048

    def align(n):
        return (n + page - 1) // page * page

    out = {
        "path": path,
        "file_size": size,
        "header_version": hv,
        "page_size": page,
        "os_version": h["os_version_parsed"],
        "os_version_raw": h["os_version_raw"],
        "cmdline": h.get("cmdline", ""),
    }

    out["kind"] = "vendor_boot" if is_vendor else "boot"
    if is_vendor:
        out["kernel_size"] = 0
        out["ramdisk_size"] = 0
        out["vendor_ramdisk_size"] = h["vendor_ramdisk_size"]
        out["dtb_size"] = h["dtb_size"]
        out["dtb_addr"] = h["dtb_addr"]
        out["tags_addr"] = h["tags_addr"]
    elif hv >= 3:
        out["kernel_size"] = h["kernel_size"]
        out["ramdisk_size"] = h["ramdisk_size"]
        if hv == 4:
            out["vendor_ramdisk_size"] = h.get("vendor_ramdisk_size")
            out["dtb_size"] = h.get("dtb_size")
            out["dtb_addr"] = h.get("dtb_addr")
    else:
        out["kernel_size"] = h["kernel_size"]
        out["ramdisk_size"] = h["ramdisk_size"]
        out["second_size"] = h["second_size"]

    if is_vendor:
        # vendor type-0 段的起点固定在 page 对齐之后的 header 大小处
        vend_off = align(max(h["header_size"] or 2128, page))
        rd = data[vend_off:vend_off + h["vendor_ramdisk_size"]]
        out["vendor_ramdisk_offset"] = vend_off
        out["vendor_ramdisk_sha256"] = hashlib.sha256(rd).hexdigest()
        out["vendor_ramdisk_magic"] = rd[:4].hex() if rd else ""
        dtb_off = align(vend_off + h["vendor_ramdisk_size"])
        dtb = data[dtb_off:dtb_off + h["dtb_size"]]
        out["dtb_offset"] = dtb_off
        out["dtb_sha256"] = hashlib.sha256(dtb).hexdigest()
        out["dtb_fdt_magic"] = (
            f"0x{struct.unpack_from('>I', dtb, 0)[0]:08x}" if len(dtb) >= 4 else "-")
        footer = parse_avb_footer(data, size)
        out["avb_footer"] = footer
        if want_ikconfig:
            out["ikconfig"] = None
        return out

    ramdisk_off = align(page + h["kernel_size"])
    vendor_ok = hv == 4 and h.get("vendor_ramdisk_size")
    if vendor_ok:
        vend_off = align(ramdisk_off + h["ramdisk_size"])

    if h["kernel_size"]:
        out["kernel_sha256"] = sha256_range(data, page, h["kernel_size"])
        kv = parse_kernel_version(data[page:page + h["kernel_size"]])
        if kv:
            out["kernel_version"] = kv

    if h["ramdisk_size"]:
        rd = data[ramdisk_off:ramdisk_off + h["ramdisk_size"]]
        out["ramdisk_sha256"] = hashlib.sha256(rd).hexdigest()
        out["ramdisk_magic"] = rd[:4].hex() if rd else ""

    if hv == 4 and h.get("dtb_size"):
        dtb_off = align(vend_off + h["vendor_ramdisk_size"])
        dtb = data[dtb_off:dtb_off + h["dtb_size"]]
        out["dtb_offset"] = dtb_off
        out["dtb_sha256"] = hashlib.sha256(dtb).hexdigest()
        out["dtb_fdt_magic"] = f"0x{struct.unpack_from('>I', dtb, 0)[0]:08x}" if len(dtb) >= 4 else "-"

    footer = parse_avb_footer(data, size)
    out["avb_footer"] = footer

    if want_ikconfig:
        cfg = find_ikconfig(data)
        if cfg:
            out["ikconfig"] = cfg
        else:
            out["ikconfig"] = None

    return out


def main():
    ap = argparse.ArgumentParser(description="Android boot 镜像信息（只读）")
    ap.add_argument("image")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--ikconfig", action="store_true", help="顺带扒内核 CONFIG")
    ap.add_argument("--grep", help="配合 --ikconfig，只打印含该串的行")
    args = ap.parse_args()

    info = inspect(args.image, args.ikconfig)

    if args.json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return

    print(f"\n=== {info['path']} ===")
    print(f"  文件大小            {info['file_size']:,} B")
    print(f"  类型                {info.get('kind', 'boot')}")
    print(f"  Header version      v{info['header_version']}")
    print(f"  page size           {info['page_size']:,}")
    print(f"  os_version          {info['os_version'] or '未设置'}  "
          f"({info['os_version_raw']})")
    if info.get("cmdline"):
        print(f"  cmdline             {info['cmdline'][:100]}")
    print(f"  kernel size         {info['kernel_size']:,} B")
    print(f"  ramdisk size        {info['ramdisk_size']:,} B"
          + ("   ← 为 0，说明 init 在 init_boot 里" if info['ramdisk_size'] == 0 else ""))
    if info.get("vendor_ramdisk_size") is not None:
        print(f"  vendor_ramdisk      {info['vendor_ramdisk_size']:,} B")
    if info.get("dtb_size") is not None:
        print(f"  dtb size            {info['dtb_size']:,} B "
              f"@ 0x{info.get('dtb_offset', 0):x}"
              + (f"  addr {info['dtb_addr']}" if info.get("dtb_addr") else ""))
    if info.get("vendor_ramdisk_sha256"):
        print(f"  vendor_ramdisk sha  {info['vendor_ramdisk_sha256']}  "
              f"(magic {info.get('vendor_ramdisk_magic')}, "
              f"@ 0x{info.get('vendor_ramdisk_offset', 0):x})")

    if info.get("kernel_version"):
        print(f"\n  内核版本            {info['kernel_version']}")
    if info.get("kernel_sha256"):
        print(f"  kernel sha256       {info['kernel_sha256']}")
    if info.get("ramdisk_sha256"):
        print(f"  ramdisk sha256      {info['ramdisk_sha256']}  "
              f"(magic {info.get('ramdisk_magic')})")
    if info.get("dtb_sha256"):
        print(f"  dtb sha256          {info['dtb_sha256']}  "
              f"(fdt {info.get('dtb_fdt_magic')})")

    f = info.get("avb_footer")
    if f:
        print(f"\n  -- AVB footer --")
        print(f"  Original image size {f['original_image_size']:,} B")
        print(f"  VBMeta offset       {f['vbmeta_offset']:,} B")
        print(f"  VBMeta size         {f['vbmeta_size']:,} B")
        if f["original_image_size"] != info["file_size"]:
            print(f"  ⓘ 注意：Original image size ≠ 文件大小，"
                  f"AVB 只覆盖前 {f['original_image_size']:,} B")
    else:
        print("\n  ⓘ 没有 AVB footer（未签名镜像，靠上层 vbmeta 的 hash 描述符校验）")

    if args.ikconfig and info.get("ikconfig"):
        lines = info["ikconfig"].splitlines()
        print(f"\n  -- IKCONFIG ({len(lines)} 行) --")
        hits = [l for l in lines if not args.grep or args.grep.lower() in l.lower()]
        for l in hits[:60]:
            print(f"     {l}")
        if len(hits) > 60:
            print(f"     ... 另有 {len(hits) - 60} 行匹配")

    print()


if __name__ == "__main__":
    main()
