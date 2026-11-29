# `android.telephony.TelephonyBaseUtilsStub` 桩类 —— 重建说明

## 为什么需要它

RisingOS 是从 AOSP 编的，**没有 MIUI 私有的 `android.telephony.TelephonyBaseUtilsStub` 类**。
而原厂 `qti-telephony-utils.jar` / `qti-telephony-common.jar` / `ims.apk` 都引用它。

直接移植 IMS → `java.lang.NoClassDefFoundError: android.telephony.TelephonyBaseUtilsStub`
→ `org.codeaurora.ims` 起不来 → `ImsService` 永远不注册 → IMS 不通。

## 桩在哪里（重要：不在 ims.apk 里）

| 文件 | 原厂大小 | 设备大小 | 差 |
|---|---|---|---|
| `/system_ext/framework/qti-telephony-utils.jar` | 49,490 | **49,879** | **+389 B** ← 桩在这里 |
| `/system_ext/framework/qti-telephony-common.jar` | 1,109,106 | 1,109,106 | 0 |
| `/system_ext/priv-app/ims/ims.apk` | 914,699 | 914,699 | **0，完全没改** |

备份：NAS `module/payload/qti-telephony-utils.patched.jar`（49,879 B，含桩）

## 桩的完整定义（`dexdump -d` 实测）

```
Class descriptor  : 'Landroid/telephony/TelephonyBaseUtilsStub;'
Access flags      : 0x0001 (PUBLIC)
Superclass        : 'Ljava/lang/Object;'
Interfaces        : (none)
Static fields     : (none)
Instance fields   : (none)

Direct methods:
  #0  name : 'isMiuiRom'
      type : '()Z'
      access: 0x0009 (PUBLIC STATIC)
      registers: 1, ins: 0, outs: 0, insns size: 2
002df8: android.telephony.TelephonyBaseUtilsStub.isMiuiRom:()Z
002e08: 1200  |0000: const/4 v0, #int 0     ← 返回 false
002e0a: 0f00  |0001: return v0

source_file_idx : -1 (unknown)
DEX version     : 039
class_defs_size : 540（与原厂 540 相同 → 桩是**新增 class_def 但复用了某个空位**，或计数含在内）
```

**只有 `isMiuiRom()Z` 一个方法，恒返回 `false`。**

## 为什么返回 false 是正确的

`qti-telephony-utils` 里 4 处调用 `TelephonyBaseUtilsStub.isMiuiRom()`，语义都是
「**只有 MIUI 才做某个 MIUI 专属动作**」（比如读 `persist.vendor.qti.*` 的 MIUI 定制键、
走 MIUI 的 IMS 注册分支）。RisingOS 不是 MIUI，返回 `false` = 走标准 Qualcomm 分支，
正是我们要的降级路径。

## 怎么重造（如果丢了）

### 方法一：直接从备份拿（推荐）

```bash
adb push module/payload/qti-telephony-utils.patched.jar /data/local/tmp/
adb shell su -c 'mount -o rw,remount /system_ext 2>/dev/null; cp /data/local/tmp/qti-telephony-utils.patched.jar /system_ext/framework/qti-telephony-utils.jar'
```

但 `/system_ext` 是只读 erofs，实际要走模块的 overlayfs（见 `module/post-fs-data.sh` 的
`framework` 段），或直接放进 `payload/` 重打 `system_ext.img`。

### 方法二：手写 .class 再合并进 dex

现在设备上已找不到当时的工具（原 `mkclass.py` 已随 tmpfs 丢失），按下面重建：

**1. 手写最小 `.class`（Java 8，major 52）**

```python
import struct

def u1(v): return struct.pack('>B', v)
def u2(v): return struct.pack('>H', v)
def u4(v): return struct.pack('>I', v)

cp = [
    ('android/telephony/TelephonyBaseUtilsStub', 'java/lang/Object'),
]
# ... stdout 见下方"最小可用版本"
```

关键点（血泪）：
- `major_version` 必须是 **52**（Java 8），高了 `d8` 会拒
- 方法描述符 `isMiuiRom()Z`，`access_flags = 0x0009`（PUBLIC | STATIC）
- 方法体只有 `iconst_0` + `ireturn` = 字节 `03 ac`
- **不需要** `<init>`（全是静态方法）
- `this_class` / `super_class` 常量池索引必须自洽

**2. 合并进现有 dex（不是新建 dex）**

```bash
# 用 tools/android-14/d8
d8 --min-api 37 --output merged/ \
   extracted_classes.dex \
   TelephonyBaseUtilsStub.class
```

`d8` 会输出 `merged/classes.dex`，`class_defs_size` 从 539 → 540。

**3. 替换进 jar**

```bash
cd merged && zip -j ../qti-telephony-utils.patched.jar classes.dex
```

⚠️ 注意：原 jar 的 `classes.dex` 可能带 `META-INF/` 签名，替换后要**删掉 `META-INF/`**
（系统 jar 不做签名校验，但留着会浪费空间）。

## 验证成功的判据

```bash
# 1. 类存在
adb shell 'dexdump -f /system_ext/framework/qti-telephony-utils.jar 2>/dev/null | grep TelephonyBaseUtilsStub'
# 或本地
unzip -p qti-telephony-utils.patched.jar classes.dex | strings | grep -c TelephonyBaseUtilsStub
# → 应 ≥ 1

# 2. IMS 起来了（这才是真判据）
adb shell 'dumpsys activity service com.android.phone | grep mImsMmTelRegistrationState'
# → mImsMmTelRegistrationState = 2

adb shell 'dumpsys activity service com.android.phone | grep mMmTelCapabilities'
# → [Voice: true Video: true UT: false SMS: true ...]

# 3. 通话有声
adb shell 'dumpsys audio | grep -A2 "Actual mode"'
# 通话中应 = MODE_IN_CALL
```

## 相关文件

- NAS `module/payload/mods.tgz` —— 完整模块（含 overlayfs upperdir 布局）
- NAS `module/payload/overlay-upperdirs.tgz` —— 4 个 overlay upperdir（framework/lib64/permissions/priv-app）
- NAS `module/payload/device-state.txt` —— 打桩成功后设备运行态快照
- `docs/ims.md` —— IMS 移植全过程（四个炸点）
