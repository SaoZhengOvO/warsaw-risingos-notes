#!/usr/bin/env python3
"""Patch Warsaw camera HAL libraries for RisingOS AOSP compatibility.

Applies two targeted instruction patches to stock Xiaomi camera libraries:
1. libmicamera_hal_core.so:
   - 0x201974: mov w12, #4 (limit max buffer request batch)
   - 0x201ad4: mov w9, w22 (prevent accumulation of pending buffer requests)
2. libmicamera_aidl_device.so:
   - 0x45acc: b 0x45dd8 (bypass client-side Wait for valid buffer timeout loop)
   - 0x45e58: mov w8, #1 (clamp AIDL buffer requests to 1 to guarantee at_HAL + req <= 8)
"""

import argparse
import hashlib
import struct
import sys

CORE_PATCHES = [
    (0x201974, 0xB94036AC, 0x5280008C, "mov w12, #4"),
    (0x201AD4, 0x0B160129, 0x2A1603E9, "mov w9, w22"),
]

AIDL_PATCHES = [
    (0x45ACC, 0x54001862, 0x140000C3, "b 0x45dd8"),
    (0x45E58, 0xB9400508, 0x52800028, "mov w8, #1"),
]

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def apply_patches(src: str, dst: str, patches):
    with open(src, "rb") as f:
        data = bytearray(f.read())
    
    print(f"[*] Patching {src} -> {dst}")
    print(f"    Source SHA256: {hashlib.sha256(data).hexdigest()}")
    
    for offset, expected, replacement, desc in patches:
        curr = struct.unpack_from("<I", data, offset)[0]
        if curr != expected:
            raise ValueError(
                f"Offset {hex(offset)} has unexpected instruction {hex(curr)} (expected {hex(expected)})"
            )
        struct.pack_into("<I", data, offset, replacement)
        print(f"    Applied {desc} @ {hex(offset)}: {hex(expected)} -> {hex(replacement)}")
    
    with open(dst, "wb") as f:
        f.write(data)
    
    dst_hash = hashlib.sha256(data).hexdigest()
    print(f"    Output SHA256: {dst_hash}")
    return dst_hash

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stock-core", help="Path to stock libmicamera_hal_core.so")
    parser.add_argument("--out-core", help="Destination path for patched libmicamera_hal_core.so")
    parser.add_argument("--stock-aidl", help="Path to stock libmicamera_aidl_device.so")
    parser.add_argument("--out-aidl", help="Destination path for patched libmicamera_aidl_device.so")
    args = parser.parse_args()

    if not ((args.stock_core and args.out_core) or (args.stock_aidl and args.out_aidl)):
        parser.print_help()
        sys.exit(1)

    if args.stock_core and args.out_core:
        apply_patches(args.stock_core, args.out_core, CORE_PATCHES)
    if args.stock_aidl and args.out_aidl:
        apply_patches(args.stock_aidl, args.out_aidl, AIDL_PATCHES)

if __name__ == "__main__":
    main()
