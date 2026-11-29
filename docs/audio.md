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
