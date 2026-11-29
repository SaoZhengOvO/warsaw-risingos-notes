# Warsaw (Redmi K100 / K90 Ultra) 音频适配与修复记录

本文记录 Redmi K100 / K90 Ultra（`warsaw`，SM8750，RisingOS Revived Android 17）音频系统的适配状态、两个核心 bug 的根因与修复方案，以及最终固化成 KernelSU 模块的完整实现。

**两项均已在真机上修复并通过重启验证。**

---

## 一、当前状态

- [x] **媒体音量分级调节正常**（已修复「调 1% 即最大音量」问题，支持 15 级平滑衰减，实测可正常调节）
- [x] **10 条 `Output thread` 正常创建**（`audio_module_config_primary.xml` 回退至 `/odm/etc/audio/vts/audio_module_config_primary.xml`）
- [x] **通话有声**（`IHalAdapterVendorExtension/default` 已注册，`vsid` / `call_state` 透传至 AHAL，`PAL_STREAM_VOICE_UI` 正常起流；用户实机确认「有声音了」）
- [x] 上述两项已固化进 KernelSU 模块 `warsaw_ims`，**重启后自动生效**

真机重启后的验收判据（全部通过）：

```
service list                              → 89 android.media.audio.IHalAdapterVendorExtension/default
getprop ro.audio.ihaladaptervendorextension_enabled  → 1
dumpsys media.audio_policy | grep -A1 "Can be muted" | grep -c .  → 38   (19 组 × 2 行)
dumpsys media.audio_policy | grep -c DEVICE_CATEGORY              → 55
logcat -b crash | grep -c com.android.systemui                    → 0
getenforce                                                        → Enforcing
```

---

## 二、媒体音量「1% 即最大」根因与修复

### 1. 现象

音量为 `0` 时静音，但只要调到 `1%` 及以上，扬声器即按最大音量（`0 dB`）播放。

### 2. 根因链

1. **MIUI 引擎 XML 含 AOSP 未定义枚举**：
   - `/odm/etc/audio_policy_engine_product_strategies_mi.xml` 含有 4 个 AOSP 中不存在的 `AUDIO_USAGE_*` 枚举（`AUDIO_USAGE_BLUETOOTH_SCO`、`AUDIO_USAGE_NOTIFICATION_COMMUNICATION_{REQUEST,INSTANT,DELAYED}`）。
   - `/odm/etc/audio_policy_engine_stream_volumes_mi.xml` 含有 18 个 AOSP 中不存在的 `DEVICE_CATEGORY_USB*` / `DEVICE_CATEGORY_HEADSET_CE` 等分类（AOSP 仅支持 `HEADSET` / `SPEAKER` / `EARPIECE` / `EXT_MEDIA` / `HEARING_AID`）。
   - `audioserver` 加载时在 `aidl2legacy_AudioAttributes_audio_attributes_t` 整份报错退出，丢弃所有 `<volumeGroup>`，导致 `music` 组 `IndexMax=0`，音量归一化后任何非零 index 均映射到 `0 dB`。
2. **「挂载 AOSP 曲线后 `music` 仍 `00/00`」的假象根因**：
   - 仅执行 `setprop ctl.restart audioserver` 而不重启 `system_server`（`AudioService`）时，`AudioService` 仍缓存着旧的 `VolumeGroup` ID（fallback 模式下 `music` 为 `id: 8`，而加载 AOSP `stream_volumes.xml` 后 `music` 为 `id: 4`，`id: 8` 变成了 `enforced_audible`）。
   - 结果 `AudioService` 把 `00/150` 初始化到了 `enforced_audible (id: 8)`，而真正的 `music (id: 4)` 仍停在 `00/00` 并触发 `setVolumeIndexForGroup failed (-22)`。

### 3. 解决方案

1. 将 `/vendor/etc/audio_policy_engine_{product_strategies,stream_volumes,default_stream_volumes}.xml` bind-mount 覆盖 `/odm/etc/audio_policy_engine_*_mi.xml`。
2. 将 `ro.config.media_vol_steps` 从原厂 `150` 调整为 `15`（与 AOSP `stream_volumes.xml` 中 `music` / `accessibility` 的 `indexMax=15` 对齐）。
3. 重启 Android 框架（`stop && start` 或整机重启），使 `AudioService` 与 `audioserver` 同步重建 `VolumeGroup` 映射。

### 4. 实测验证

- `Output thread`：`10`
- `aidl2legacy_AudioAttributes` 错误数：`0`
- `No configuration of` 警告数：`0`
- `setVolumeIndexForGroup failed` 错误数：`0`
- `DEVICE_CATEGORY` 曲线点数：`55`（`music` 组 `00/15`）
- `cmd media_session volume --stream 3 --set {0,1,3,7,15}` 实测 `speaker` 跟随 `0 / 1 / 3 / 7 / 15`，真机听感可正常分级调节。

---

## 三、通话无声（已修复）

### 1. 现象与已验证正常的环节

通话可接通、振铃、UI 正常（`InCallActivity` 显示，`mCallState=2`），但双方都听不到声音。

排除了以下环节，它们全部正常：

- `AudioPolicyManager::setPhoneState(AUDIO_MODE_IN_CALL)` 能向 `audiohalservice.qti` 创建 `[telephony_rx -> earpiece]` 与 `[built_in_mic -> telephony_tx]` 通路（`dumpsys media.audio_policy` 里 `Port ID 2 earpiece` / `16 telephony_tx` / `23 built_in_mic@bottom` / `24 telephony_rx` 全在）。
- `QtiTelephony`（`com.qti.phone` / `QcRilAudioAidl`）能正常接收 `qcrilNrd` 的 `IQcRilAudio` 事件，并调用 `AudioManager.setParameters("vsid=...;call_state=...")` 传入 `DeviceHalAidl`。
- 射频侧完全正常：`mVoiceRegState=0(IN_SERVICE)`、`getRilVoiceRadioTechnology=20(NR_SA)`、`availableServices=[VOICE,SMS,VIDEO]`、`mVopsSupport=1`。

### 2. 根因：加载逻辑被切成两半，RisingOS 只留了「等待」丢了「注册」

原厂 HyperOS 的 `audioserver` 会主动加载 `/system_ext/lib64/libaudiohalvendorextn.so` 并调用它的 `registerInterface()`，注册 `android.media.audio.IHalAdapterVendorExtension/default` 服务；该服务负责把 `vsid` / `call_state` 封装成 `qti.audio.core.VString` 形式的 `VendorParameter`，透传给 `audiohalservice.qti` 的 `ModulePrimary::onSetTelephonyParameters`。

RisingOS 把这段逻辑拆成了两半，并且只保留了后半：

| 检查项 | 原厂 `system` | RisingOS |
| --- | --- | --- |
| `audioserver` 内是否含字符串 `libaudiohalvendorextn.so` | **有**（357,376 B） | **无**（3,120,800 B） |
| `libaudiohal@aidl.so` 内是否含 `ro.audio.ihaladaptervendorextension_enabled` | 有（`@0x15e62`） | **有**（`@0x15cf5`） |
| 是否引用 `AServiceManager_waitForService` | — | **有**（`dynsym` 第 152 项） |

原厂 `audioserver` 的加载器在 `0x1a07c`，由 `0x1a1cc`（`main` 早期）无条件调用：

```
1a090: adrp/add 取 "libaudiohalvendorextn.so"   → dlopen(RTLD_NOW|0x1000)
1a0b8: adrp/add 取 "registerInterface"          → dlsym()
1a0e0: bl __cfi_slowpath                        → blr 间接调用
```

而 `libaudiohalvendorextn.so` 的 `registerInterface`（`@0x92d8`，8 字节跳板 → 实体 `@0x84a8`）内部构造 `HalAdapterVendorExtension` 后调用 `AServiceManager_addService`，完成服务注册。

RisingOS 侧 `libaudiohal@aidl.so` 的 `HalAdapterVendorExtension::getInstance(bool forceRefresh)`（`@0x149930` 附近）做的是**反向操作**：

```
149958: adrp/add 取 "ro.audio.ihaladaptervendorextension_enabled"
149964: bl property_get_bool(..., 0)     # 默认 false
14996c: b.eq 1499ac                       # false 就直接跳过，连等都不等
149a30: 拼出服务名后缀 "/default"（@0x13aaa）
149a88: bl AServiceManager_waitForService # 只等别人注册好
149a98: bl IHalAdapterVendorExtension::fromBinder
```

**⇒ 结论：RisingOS 的 `libaudiohal` 改成了「假定服务已存在、惰性 `waitForService`」，`audioserver` 又删掉了原厂那段主动注册。两边都不做，服务就永远不存在 → `parseAndSetVendorParameters()` 静默丢弃 `vsid` / `call_state` → AHAL 永远停在 `IN_ACTIVE` → 通话无声。**

### 3. 修复方案：`LD_PRELOAD` shim，在 audioserver 进程内注册

不需要改 `audioserver` 二进制本体，也不需要移植 `libaudiohalvendorextn.so` 的调用方。

**shim 本体**（`files/libdshreg2.so`，67,712 B，纯 aarch64 汇编，源码 `vxwrap/reg2.S`）。`.init_array` 的执行顺序刻意设计成「先注册、后置属性」：

```
dsh_reg_init:
  h = dlopen("libaudiohalvendorextn.so", RTLD_NOW)
  if (!h) { dlerror() 打印到 fd 2; return }
  fn = dlsym(h, "registerInterface")
  if (!fn) { 打印; return }
  fn()                                          # ← 注册服务
  __system_property_set("ro.audio.ihaladaptervendorextension_enabled", "1")   # ← 注册之后才置 1
```

顺序至关重要：若属性先为 1 而服务还不存在，`audioserver` 启动时会立刻崩（`servicemanager: ... could not be found trying to start it as a lazy AIDL service`），随后 `AudioService.onAudioServerDied` 每 500 ms 一条，`media.audio_policy` 完全消失。

构建只需要 binutils（宿主无 gcc/clang/NDK）：

```bash
aarch64-linux-gnu-as -o reg2.o reg2.S
aarch64-linux-gnu-ld -shared -o libdshreg2.so reg2.o
```

dynsym 只有 3 个 UND（`dlopen` / `dlsym` / `__system_property_set`），无 NEEDED —— 依赖进程已加载的 libdl 解析。

### 4. 三个必须补的库 / 一个必须注意的坑

**(a) `/system_ext/lib64` 里缺两个库。** `dlopen("libaudiohalvendorextn.so")` 最初一直失败，用调试版 shim 调 `dlerror()` 拿到确切原因：

```
dlopen failed: library "qti-audio-types-aidl-V1-ndk.so" not found:
needed by /system_ext/lib64/libaudiohalvendorextn.so in namespace (default)
```

`libaudiohalvendorextn.so`（69,568 B）与它的 NEEDED `qti-audio-types-aidl-V1-ndk.so`（51,744 B）都要放进 `/system_ext/lib64`（走 overlayfs，标签 `system_lib_file`）。后者原本只在 `/vendor/lib64`，而 `audioserver` 的 default namespace 搜不到 vendor 路径。

**(b) overlayfs 的坏 inode 坑。** 直接往 upperdir 写文件，`ls` 能列出名字但 `stat` 报 `No such file or directory`、`ls -la` 显示 `-?????????`。**必须通过已挂载的 overlay 路径创建**：

```bash
rm -f <upperdir>/f; cp <src> /system_ext/lib64/f
```

模块 `post-fs-data.sh` 是先 `cp -a` 到 upperdir 再 `mount -t overlay`，顺序正确，不受此坑影响。

**(c) `wrap.<service>` 与 bind wrapper 两条路都走不通**（详见 [`dead-ends.md`](dead-ends.md)）。

### 5. 固化：`audio_keepalive.sh` + watchdog

`files/libdshreg2.so` 通过 `LD_PRELOAD` 生效，所以必须由模块自己把 `audioserver` 换成带 preload 的实例。`service.sh` 拉起 `audio_keepalive.sh`：

```bash
# 等原生 audioserver 起来，保证 stop/start 时序确定
while [ $i -lt 90 ]; do service list | grep -q 'media.audio_policy' && break; sleep 2; done

relaunch() {
  setprop ctl.stop audioserver; sleep 3
  /data/adb/ksu/bin/resetprop ro.audio.ihaladaptervendorextension_enabled 1
  setsid env LD_PRELOAD="$SHIM" /system/bin/audioserver < /dev/null >> /data/local/tmp/as_module.log 2>&1 &
  sleep 8
}
relaunch

# watchdog：服务消失就重拉，15 s 一次
while true; do sleep 15; have_service || relaunch; done
```

`service.sh` 里必须有 `MODDIR=${0%/*}` —— 缺这一行会让所有 `[ -f "$MODDIR/..." ]` 静默跳过，这是第一次固化失败的真正原因（同一条 bug 也让 `fod_keepalive.sh` 静默没跑，表现为「指纹重启后失效」）。

### 6. 真机验证

```
service list                                    → 89 android.media.audio.IHalAdapterVendorExtension/default
getprop ro.audio.ihaladaptervendorextension_enabled → 1
ps                                              → u:r:ksu:s0 audioserver (keepalive 拉起的实例)
/data/local/tmp/audio_keepalive.log             → start → relaunch pid=6892 → "OK: 89 .../default"
logcat -c 后 12 s 窗口 AudioService.onAudioServerDied → 0
logcat | grep "foundPos"                        → 104 行（parseVendorParameterIds 被真实调用）
getenforce                                      → Enforcing，零 avc denial
```

通话实测：`AccountSelectorDialogActivity` 选 SIM1 → `InCallActivity`、`Requested/Actual mode = MODE_IN_CALL`、`curActiveCount: 1`、**`PAL: handleConcurrentStreamSwitch: 6317: load/start stream type 17 (PAL_STREAM_VOICE_UI)`** → 双方均可听到声音。

> ⚠️ 手动拉起的 `audioserver` 跑在 `u:r:ksu:s0` 域（root），不是 `u:r:audioserver:s0`。功能正常、零 avc，但权限模型与正式 audioserver 不同，这是 `LD_PRELOAD` 路线无法避免的副作用。

### 7. 回滚

```bash
sh /data/adb/modules/warsaw_ims/uninstall.sh
```

它会杀掉两个 keepalive、卸载全部 bind、`resetprop` 属性归零、重启 audioserver 并删除 `/data/system/warsaw_ims_ovl`。

