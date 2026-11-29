# Warsaw (Redmi K100 / K90 Ultra) 音频适配与修复记录

本文记录 Redmi K100 / K90 Ultra（`warsaw`，SM8750，RisingOS Revived Android 17）音频系统的适配状态、音量调节失灵根因与修复方案，以及通话无声的已定位根因。

---

## 一、当前状态

- [x] **媒体音量分级调节正常**（已修复「调 1% 即最大音量」问题，支持 15 级平滑衰减，实测可正常调节）
- [x] **10 条 `Output thread` 正常创建**（`audio_module_config_primary.xml` 回退至 `/odm/etc/audio/vts/audio_module_config_primary.xml`）
- [ ] **通话无声（未修复，已定位根因）**：通话可接通但无声音，见下文第三节。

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

## 三、通话无声（未修复，已定位根因）

### 1. 已验证正常的环节

- `AudioPolicyManager::setPhoneState(AUDIO_MODE_IN_CALL)` 可正常向 `audiohalservice.qti` 下发创建 `[telephony_rx -> earpiece]` 与 `[built_in_mic -> telephony_tx]` 音频通路。
- `QtiTelephony`（`com.qti.phone` / `QcRilAudioAidl`）能正常接收 `qcrilNrd` 的 `IQcRilAudio` 事件并调用 `AudioManager.setParameters("vsid=...;call_state=...")` 传入 `DeviceHalAidl`。

### 2. 卡点根因

- 原厂 HyperOS 通过 `audioserver` 加载 `/system_ext/lib64/libaudiohalvendorextn.so`（依赖 `qti-audio-types-aidl-V1-ndk.so`）注册 `android.media.audio.IHalAdapterVendorExtension/default` 服务，并配合 `ro.audio.ihaladaptervendorextension_enabled=true` 将 `vsid` / `call_state` 封装为 `qti.audio.core.VString` `VendorParameter` 透传给 `audiohalservice.qti`（`ModulePrimary::onSetTelephonyParameters`）。
- RisingOS 17 的 AOSP `audioserver` 未包含 `registerInterface` 加载逻辑，且未配置 `IHalAdapterVendorExtension/default` 与相关 `service_contexts`，导致 `DeviceHalAidl::parseAndSetVendorParameters()` 静默丢弃 `vsid` / `call_state` 参数，`AHAL_Telephony_QTI` 始终处于 `IN_ACTIVE` 状态，无法拉起 `PAL_STREAM_VOICE_CALL`。

### 3. 二进制级补证（2026-11-29 复核，修正上节的归因位置）

上节说「`audioserver` 未包含 `registerInterface` 加载逻辑」，实测更精确的结论是 **加载逻辑被切成了两半，RisingOS 只保留了「等待」，丢掉了「注册」**：

| 检查项 | 原厂 `system` | RisingOS `system` |
| --- | --- | --- |
| `audioserver` 内是否含字符串 `libaudiohalvendorextn.so` | **有**（`/tmp/stsys/system/bin/audioserver`，357,376 B） | **无**（`/system/bin/audioserver`，3,120,800 B） |
| `libaudiohal@aidl.so` 内是否含 `ro.audio.ihaladaptervendorextension_enabled` | 有（`@0x15e62`） | **有**（`@0x15cf5`） |
| 是否引用 `AServiceManager_waitForService` | — | **有**（`libaudiohal@aidl.so` 的 `dynsym` 第 152 项） |

原厂 `audioserver` 里那段加载器（`0x1a07c`，由 `0x1a1cc` 在 `main` 早期无条件调用）流程是：

```
adrp/add 取 "libaudiohalvendorextn.so"  → dlopen(RTLD_NOW|0x1000)
  → dlsym(handle, "registerInterface")   # 字符串 @0xaa60
    → blr 调用它（__cfi_slowpath 校验后间接调用）
```

而 `libaudiohalvendorextn.so` 的 `registerInterface`（`@0x92d8`，8 字节跳板 → 实体 `@0x84a8`）内部会构造 `HalAdapterVendorExtension` 并调用 `AServiceManager_addService`，完成 `android.media.audio.IHalAdapterVendorExtension/default` 注册。

RisingOS 侧的 `libaudiohal@aidl.so` 在 `HalAdapterVendorExtension::getInstance(bool forceRefresh)`（`@0x149930` 附近）里做的是**反向操作**：

```
0x149958: adrp/add 取 "ro.audio.ihaladaptervendorextension_enabled"
0x149964: bl property_get_bool(..., 0)        # 默认 false
0x14996c: b.eq 1499ac                          # 为 false 就直接跳过，不等待
0x149a30: 拼出服务名后缀（@0x13aaa）
0x149a88: bl AServiceManager_waitForService    # 只等别人注册好
0x149a98: bl IHalAdapterVendorExtension::fromBinder
```

**⇒ 结论修正：不是「audioserver 没有实现」，而是 RisingOS 的 `libaudiohal` 改成了「假定服务已存在，惰性 `waitForService`」，而 RisingOS 的 `audioserver` 又删掉了原厂那段「自己 `dlopen` + `registerInterface` 主动注册」的代码。两边都不做，服务就永远不存在。**

补充事实：
- `/system_ext/lib64/libaudiohalvendorextn.so` 在设备上**确实存在**（69,568 B），8 个 `NEEDED` 全部可解析（`av-audio-types-aidl-ndk.so` / `libbinder_ndk.so` / `libbase.so` / `qti-audio-types-aidl-V1-ndk.so` / `libc++.so` / `libc.so` / `libm.so` / `libdl.so`）。
- 该库的 `.init_array` 三个构造器只做 `ro.arch` / `exynos9810` 判断，**不会自注册**，必须靠外部调用 `registerInterface`。
- `ro.audio.ihaladaptervendorextension_enabled` 与 `ro.audio.ihaladaptervendorextension_libname` 在设备上**均为空**，且原厂五个分区的 `build.prop` 里也搜不到赋值 —— 说明原厂不靠属性开关，靠 `audioserver` 无条件加载。
- `service list | grep -i haladapter` 当前为空，`service_contexts` 里也没有 `IHalAdapterVendorExtension` 条目（`plat_service_contexts` 与设备 `/system/etc/selinux/` 均零命中）。

### 4. 下一步（未执行）

任选其一即可让服务出现，且都不需要改动 `audioserver` 二进制本体：

1. **`LD_PRELOAD` 注入 `audioserver`**：写一个只在 `.init_array` 里做 `dlopen("/system_ext/lib64/libaudiohalvendorextn.so") + dlsym("registerInterface") + 调用` 的极小 `.so`，以 `stop audioserver` 后在 root shell 里带 `LD_PRELOAD` 重新拉起（init 不会重启已被 `stop` 的服务）。`audioserver` 自身已 `startThreadPool`，注册进去的 binder 对象可直接被服务；再把 `ro.audio.ihaladaptervendorextension_enabled` 置 `1` 并重启 audioserver，客户端即可通过 `waitForService` 拿到。
2. **补全 `service_contexts`**：若走独立进程方案，必须同时补 `android.media.audio.IHalAdapterVendorExtension` 的 service_contexts 条目，否则 `addService` 被 SELinux 拒。
3. **换用原厂 `audioserver`**：原厂 `audioserver` 自带加载器，但它与 RisingOS 的 `libaudiohal`/`libaudioclient` 版本组合未验证，风险最高。

> 注：本机宿主只有 `aarch64-linux-gnu-as` / `-ld` / `-objcopy`，没有 `gcc` / `clang` / NDK，因此独立可执行文件方案（需要 bionic `__libc_init`）代价极高；共享库 + `LD_PRELOAD` 路线只需汇编与链接，不依赖 bionic 启动代码。
