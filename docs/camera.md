# Warsaw (Redmi K100 / K90 Ultra) 相机适配与修复记录

本文记录 Redmi K100 / K90 Ultra（代号 `warsaw`，SM8750 / Snapdragon 8 Elite，`soc_id=618`）在 RisingOS Revived (Android 17 / SDK 37) 上的相机完整适配过程、根因分析、证伪死路以及持久化方案。

---

## 一、当前状态与实测指标

- **枚举与能力表**：`dumpsys media.camera` 正常枚举 7 个设备（2 个常规前后摄，5 个辅助/SAT 逻辑流设备）。
- **SELinux**：**`Enforcing`** 状态完全正常，无 AVC 拒绝。
- **拍照模式**：
  - 后摄主摄及物理超广角（`0.6x ~ 10.0x` 平滑变焦）预览及拍摄正常，生成标准全分辨率 JPEG。
  - 前摄预览、翻转、自拍正常。
  - 点击画幅及周边快捷控制栏无闪退。
- **录像模式**：
  - 后摄录像正常录制并保存 1080p MP4（保留 `HIS_NEW_Adapter` EIS 防抖，音频同步）。
  - 前摄冷启录像、**前置拍照切前置录像**、**后摄录像切前摄录像**均正常录制并保存 1080p MP4。
  - 录像切回拍照及前后摄连续翻转无死锁、无黑屏。
- **稳定性**：
  - `vendor.qti.camera.provider-service_64` 进程稳定运行，无崩溃、无 SIGABRT、无内存泄漏。
  - `cameraserver` 0 处 `request too much buffers`、0 处 `Wait for valid buffer timeout`、0 处 `Broken pipe`。

---

## 二、两大核心问题与根因分析

### 1. 核心根因一：AOSP 框架缺失厂商增强标记导致「0 相机」与 `ConfigureStreams` 崩溃

#### 现象
- 纯原厂 `/odm` 下启动相机，`dumpsys media.camera` 显示 `Number of camera devices: 0`。
- 如果强行反汇编修改 `com.qti.chi.override.so` 的 ID 表，虽然能枚举出 4 个设备，但一进入预览调用 `ConfigureStreams` 就会立即抛出未捕获异常：
  ```
  Abort: 'terminating due to uncaught exception of type St12out_of_range: unordered_map::at: key not found'
  CamX::HALDevice::ConfigureStreams(...)+9684
  ```

#### 根因链剖析
通过逆向 `/odm/lib64/hw/com.qti.chi.override.so` 与 `/vendor/lib64/libqti_vndfwk_detect.so` 发现：
1. `com.qti.chi.override.so` 在初始化选择配置表时调用 `GetHandle @0x359fa0`，其内部会调用 `libqti_vndfwk_detect.so` 的 `isRunningWithVendorEnhancedFramework()`。
2. 在官方 HyperOS 下，系统框架提供特定的属性标记；而在纯 AOSP / RisingOS 下，该检测返回 `0`（false）。
3. 当返回 `0` 时，CamX 代码走入兜底分支：写死 `GetSocName(true)`，将 `soc_id=618` 强制解析为 `"pakala"`，加载打包在 `.so` 内部的 `pakala_gsi.xml`，而非该机型的 `warsaw.xml`！
4. 在 `pakala_gsi.xml` 中，所有相机的 `publicVisibility` 被设为 `0`，且内部四元组映射与底层不同步；前序反汇编强行平移 ID 后，框架传下的 stream ID 在底层哈希表中找不到对应条目，直接在 `ConfigureStreams` 的 `std::unordered_map::at` 抛出 `St12out_of_range` 崩溃。

#### 解决方案
无需对 `com.qti.chi.override.so` 进行任何二进制修改！
只需在系统属性中补充：
```properties
ro.vendor.qti.va_aosp.support=1
```
补充该属性后，`isRunningWithVendorEnhancedFramework()` 返回 `1`，CamX 正常调用 `PickMatchingCameraXML()` 匹配到 `warsaw.xml`，`CameraIdXiaomi::buildCameraRoleIds()` 自动将主摄、超广角、前摄映射完毕，且在 SELinux `Enforcing` 下直接通过原厂权限检查。

---

### 2. 核心根因二：录像模式缓冲区批处理累加死锁（`requestStreamBuffers` & `Wait for valid buffer`）

#### 现象
拍照正常，但点开「视频」模式或开始录像时，取景框卡顿死锁，严重时画面定格，日志中疯狂刷屏：
```
E AidlCamera3-OutputUtils: requestStreamBuffers: request too much buffers for stream 2: at HAL: 3 + requesting: 6 > max: 8
W MiCamHAL: AidlCameraDeviceCallback.cpp:232 requestStreamBuffers()Wait for valid buffer timeout, StmId=2, ValBufSize=7, NumBufReq=8
W MiCamHAL: MiHal3BufferMgr.cpp:653 set streamId:2 status as BROKEN since micam::BufferRequest is FATAL
```

#### 根因链剖析
1. **AOSP `cameraserver` 的上限限制**：
   在 `frameworks/av/services/camera/libcameraservice/device3/aidl/AidlCamera3OutputUtils.cpp` 中：
   ```cpp
   if (atHal + reqBuffers > maxBuffers) {
       ALOGE("%s: request too much buffers for stream %d: at HAL: %zu + requesting: %d > max: %d",
             __FUNCTION__, streamId, atHal, reqBuffers, maxBuffers);
       return BAD_VALUE;
   }
   ```
   流的最大缓冲数 `maxBuffers` 通常为 `8`。若 HAL 请求数加上已在 HAL 中的缓冲数超过 8，`cameraserver` 立即拒绝整个请求并返回致命错误 `BAD_VALUE`。
2. **小米 HAL 的累积请求 Bug**：
   在 `/odm/lib64/libmicamera_hal_core.so`（`MiHal3BufferMgr::signalToRequestBufferLocked` @ `0x201800`）：
   ```asm
   201ad0: ldr w9, [x8, #4]       ; 读取当前流挂起的请求数
   201ad4: add w9, w9, w22        ; 累加本次需要请求的缓冲数！
   201ad8: str w9, [x8, #4]       ; 写回 mPendingRequests
   ```
   当 `bufferRequestLoop` 稍有微秒级延迟或多个帧请求同时到达时，`mPendingRequests` 会被连续累加：`2 -> 4 -> 6 -> 8`！
3. **客户端死锁检测机制**：
   在 `/odm/lib64/libmicamera_aidl_device.so`（`AidlCameraDeviceCallback::requestStreamBuffers` @ `0x45ac0`）：
   ```asm
   45ac0: ldr w8, [x11, #20]     ; ValBufSize (当前可用空闲缓冲数)
   45ac4: ldr w9, [x25, #4]      ; NumBufReq (本次请求缓冲数，比如 8)
   45ac8: cmp w8, w9
   45acc: b.cs 45dd8             ; 只有 ValBufSize >= NumBufReq 才能向下执行！
   ```
   当 `NumBufReq` 累加到 8 时，因为当前屏幕取景框至少占用 1 个 buffer，整个 BufferQueue 最多只能腾出 7 个可用 buffer（`ValBufSize = 7`）。
   `ValBufSize (7) < NumBufReq (8)`，HAL 代码陷入带锁休眠重试循环（`Wait for valid buffer timeout`）。休眠超时后强行发送，又因 `at HAL (1) + requesting (8) = 9 > max (8)` 被框架打回，HAL 判定为 `FATAL` 并将流标为 `BROKEN`，导致录像死锁。

#### 解决方案（双端精准修整）
1. **防止请求累积超限**（修改 `libmicamera_hal_core.so`）：
   - `0x201974`：将单次最大请求检查从读取 `[x21, #52]`（8）修改为直接赋值 `mov w12, #4`（`5280008c`）。
   - `0x201ad4`：将累加指令 `add w9, w9, w22` 修改为 `mov w9, w22`（`2a1603e9`），避免多帧并发时请求数滚雪球式累积。
2. **跳过无意义等待 & 强制单步请求**（修改 `libmicamera_aidl_device.so`）：
   - `0x45acc`：将条件跳转 `b.cs 0x45dd8` 修改为无条件跳转 `b 0x45dd8`（`140000c3`），跳过无意义的客户端 100ms 休眠超时死锁。
   - `0x45e58`：在将请求填充至 AIDL 结构体发往 `cameraserver` 时，将 `ldr w8, [x8, #4]` 修改为 `mov w8, #1`（`52800028`）。单次向框架请求 1 个缓冲，从根本上保证 `at HAL + requesting <= 8` 恒成立。

---

### 3. 核心根因三：前置拍照切前置录像死锁（`is3rdEISV2Enabled=TRUE`）

#### 现象
单点前置拍照或部分冷启前置录像正常，但在 Aperture 中从**前置拍照切换到前置录像**时画面卡死且无帧输出（`Surface` 日志显示 `Frames produced` 持续递增但 `last timestamp: 0 ns`）。

#### 根因链剖析
通过针对 `/odm/etc/camera/camxoverridesettings.txt`（325 条有效配置项）在保持 `u:object_r:vendor_configs_file:s0` SELinux 上下文与 `0644` 权限的前提下做完整二分定位，最终锁定唯一触发行：
```ini
is3rdEISV2Enabled=TRUE
```
1. 同会话内从前置拍照（`AlgoSession` / `RTPreview_ThirdJpegRFront`）切向前置录像（`NonAlgoSession`，带 `videoStabilizationMode=2`）时，CamX CHI 中的 `ExtensionModule::UpdateEISMode` / `UsecaseSelector::IsVideoEISV2Enabled` 读取 `is3rdEISV2Enabled=TRUE` 后触发 `[HIS_Preview]`（`1280x960 -> 1280x720`）重配置。
2. 该重配置路径在返回给框架的 `HalStream` 中保留了未具体化的 `format=IMPLEMENTATION_DEFINED`、`dataspace=UNKNOWN`，导致每一帧回调均出现 `bufferId: 0, status: ERROR`（帧时间戳为 `0 ns`）。
3. **方法论陷阱**：若早期 bind-mount `camxoverridesettings.txt` 时漏掉 `chcon u:object_r:vendor_configs_file:s0`，`MiAlgoEngine_utils` 打开配置会直接触发 `EACCES (errno=13)` 退回默认关闭状态，误造成“无配置即修复”的假象；必须保证正确 SELinux 标签后做对照。

#### 解决方案
将 `/odm/etc/camera/camxoverridesettings.txt` 中唯一一行 `is3rdEISV2Enabled=TRUE` 修改为：
```ini
is3rdEISV2Enabled=FALSE
```
实测验证：
- 前置拍照 -> 前置录像、后摄录像 -> 前置录像、前置录像 -> 前置拍照均恢复正常出流与保存 1080p MP4。
- 后摄录像仍保留 `HIS_NEW_Adapter`（`1920x1440 -> 1920x1080` + `HIS_GME`）EIS 防抖功能。

---

## 三、其他兼容性问题与调优

### 1. 消除高负载调试日志（解决相机卡顿）
前序排查过程中，系统属性残留了全开级别的 CamX / CHI 调试开关：
```properties
persist.vendor.camera.logentry=2147483647
persist.vendor.camera.logstate=0xFFFFFFFF
persist.vendor.camlog.camxinfologlevels=0xFFFFFFFF
persist.vendor.camlog.camxverboseloglevels=0xFFFFFFFF
persist.vendor.camlog.chiLogInfoMask=0xFFFFFFFF
persist.vendor.camlog.logmask=0xFFFFFFFF
```
该配置导致 HAL 每秒写入数百兆文本日志，造成取景预览微卡。
**处理**：将其全部置空，相机取景与操作瞬间恢复 60fps/120fps 丝滑状态。

### 2. Aperture 点击「画幅右侧按钮」（`effectButton`）闪退与循环报错
- **根因**：`/vendor/build.prop` 默认设置 `ro.camerax.extensions.enabled=true`，Aperture 据此在画幅按钮（`aspectRatioButton`）右侧显示效果按钮 `effectButton`（无 -> `bokeh` 等 CameraX 厂商扩展）。点击后 Aperture 写入 `photo_effect=bokeh`，同时 `ImageCapture` 仍保留了 `OUTPUT_FORMAT_JPEG_ULTRA_HDR`（格式 `1`，`isUltraHdrOn=true`），而 CameraX Extension 配置仅支持标准 JPEG（`Supported output formats: [0]`），在 `ImageCapture.createPipeline` 直接抛出未捕获异常并持久化配置，导致每次打开相机立即崩溃退出（需清除应用数据才恢复）：
  ```text
  java.lang.IllegalArgumentException: The specified output format (1) is not supported by current configuration. Supported output formats: [0]
  ```
- **处理**：通过模块 `system.prop` 与 `post-fs-data.sh`（`resetprop -n`）设置 `ro.camerax.extensions.enabled=false`，关闭损坏的 CameraX 扩展暴露并安全隐藏 `effectButton`，彻底消除误触崩溃风险（若已误触过需执行一次 `pm clear org.lineageos.aperture` 清理已保存的 `photo_effect`）。

---

## 四、走过的证伪死路（切勿重走）

| 序号 | 方案尝试 | 结果与淘汰原因 |
|---|---|---|
| 1 | 反汇编 `com.qti.chi.override.so` 整体平移 60 处 `frameworkId` | **失败**。破坏了 CHI 内部对真实传感器和 SAT 逻辑流的四元组哈希索引，导致 `Number of camera devices = 0`。 |
| 2 | 修改 `GetCameraIdIndex`（打头 `bti c; mov w0, w1; ret`）强行跳过检查 | **局限**。虽能枚举 4 设备，但进入预览在 `CamX::HALDevice::ConfigureStreams` 抛出 `St12out_of_range` 崩溃，属于治标不治本。 |
| 3 | 在 `camxoverridesettings.txt` 中配置 `halBufferMgrMode=0` | **部分失败**。虽然关闭了后摄的部分 HBM 逻辑，但前摄通路在 MIVI 中仍依赖 `requestStreamBuffers`，导致前摄录像彻底黑屏。 |
| 4 | 修改 `/system/bin/cameraserver` 二进制并通过 `mount --bind` 替换 | **失败**。Android 14+ 下 `/data` 分区挂载带有 `nosuid`，init 在 `execv` 跨域执行位于 `/data` 上的二进制时被 SELinux 强制阻断（`nosuid_transition denied`）。必须修改加载在进程内部的动态库（`.so`）而非可执行文件。 |
| 5 | 直接从 `/data/local/tmp/` bind-mount `camxoverridesettings.txt` 且不设 `chcon` | **假阴性陷阱**。`adb_data_file` 上下文被 SELinux 拒绝读取（`errno=13`），会导致 HAL 跳过整份配置而非真正生效；挂载必须赋 `chmod 644` + `u:object_r:vendor_configs_file:s0`，且先检查 `/proc/mounts` 避免重复堆叠挂载。 |

---

## 五、持久化部署方案（SukiSU / KernelSU 模块）

所有改动严格遵守系统红线：
- **不刷写、不修改物理 `/odm` 与 `/vendor` 分区**；
- 采用 SukiSU / KernelSU 模块化挂载与属性注入，重启即生效，移除模块即可无痕还原原厂。

### 模块结构
```
/data/adb/modules/warsaw-camera-fix/
├── module.prop
├── system.prop                  # 写入 ro.vendor.qti.va_aosp.support=1 与 ro.camerax.extensions.enabled=false
├── libmicamera_hal_core.so      # 缓冲管理修复库（u:object_r:vendor_file:s0）
├── libmicamera_aidl_device.so   # AIDL 回调防等待/单步请求库（u:object_r:vendor_file:s0）
├── camxoverridesettings.txt     # 关闭 is3rdEISV2Enabled=FALSE（u:object_r:vendor_configs_file:s0）
├── post-fs-data.sh              # 属性覆盖、权限/SELinux 标签修正与相机服务启动前防堆叠 bind-mount
└── service.sh                   # 开机后防堆叠挂载兜底校验
```

### 校验工具
在仓库的 `tools/` 目录下提供了可复现的补丁制作脚本：
- `tools/patch_camera_libs.py`：对原厂 `libmicamera_hal_core.so`、`libmicamera_aidl_device.so` 进行字节比对、精准指令替换与 SHA-256 校验，并支持通过 `--stock-camx` / `--out-camx` 生成 `is3rdEISV2Enabled=FALSE` 的 `camxoverridesettings.txt`。
