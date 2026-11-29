# warsaw — Redmi K100 / K90 Ultra 的自编译 ROM 适配笔记

Redmi K100 / K90 Ultra（代号 **`warsaw`**，型号 M786BC，SM8750）上跑自编译
**RisingOS Revived Android 17** 的完整实录：踩过的坑、验证过的结论、可复用的工具。

本仓库**不放镜像**（动辄 GB 级，且不适合用 git 分发）。这里放的是：
- 用血换来的 **AVB / 引导链结论**（有 AOSP 源码出处）
- 能**自证**的校验脚本（对镜像做结构体检，刷前先验）
- 完整的**失败实验记录**（哪些路走不通，为什么）

镜像与构建产物在 NAS 上，见 [`docs/artifacts.md`](docs/artifacts.md)。

---

## 快速索引

| 想知道什么 | 看哪里 |
|---|---|
| 为什么 `fastboot reboot fastboot` 一直失败 | [`docs/fastbootd.md`](docs/fastbootd.md) |
| 为什么 `vbmeta_system` 千万不能 `--flags 3` | [`docs/avb-flags.md`](docs/avb-flags.md) |
| 为什么顶层 vbmeta 必须保留原厂 34 个描述符 | [`docs/avb-descriptors.md`](docs/avb-descriptors.md) |
| D2（Novatek NT72336）到底怎么控 | [`docs/d2-engine.md`](docs/d2-engine.md) |
| 相机适配、0设备根因与录像死锁修复 | [`docs/camera.md`](docs/camera.md) |
| 音量分级 + 通话无声（含 `LD_PRELOAD` 注册 shim） | [`docs/audio.md`](docs/audio.md) |
| SIM 通话/短信（Qualcomm IMS 上层栈移植） | [`docs/ims.md`](docs/ims.md) |
| MIUI 私有类 `TelephonyBaseUtilsStub` 桩（★桩在 `qti-telephony-utils.jar`） | [`docs/stub-class-rebuild.md`](docs/stub-class-rebuild.md) |
| 挖孔屏 / AOD / 指纹图标 / 锁图标 | [`docs/display.md`](docs/display.md) |
| KernelSU 模块 `warsaw_ims` 全貌与回滚 | [`docs/module.md`](docs/module.md) |
| **KSU 妥协清单 / 技术债（改系统前必读）** | [`docs/ksu-compromises.md`](docs/ksu-compromises.md) |
| **待办全表 / 备份缺口 / 功能盲区（★先读这个）** | [`docs/open-issues.md`](docs/open-issues.md) |
| 刷机全流程与红线 | [`docs/flashing.md`](docs/flashing.md) |
| 构建流程：哪些镜像必须用原厂、哪些自己重签 | [`docs/build.md`](docs/build.md) |
| 走过的死路 + 方法论陷阱（含 `wrap.` / bind wrapper / 独立进程注册服务） | [`docs/dead-ends.md`](docs/dead-ends.md) |
| 自己验一遍镜像 | [`tools/`](tools/) |

---

## 当前状态

**已跑通。** 设备稳定运行 RisingOS Revived，D2 独显引擎的插帧 / 超分通路实测可用。

```
ro.rising.build.version  9-261126-1053-CORE-COMMUNITY-warsaw
ro.build.version.release 17          (SDK 37)
ro.build.type            user
ro.product.device        warsaw
ro.boot.slot_suffix      _a
sys.boot_completed       1
```

已验证：

- [x] 系统正常启动（连续稳定运行 6+ 小时）
- [x] 7 个动态分区全部挂载（`system` / `system_ext` / `product` / `vendor` / `vendor_dlkm` / `system_dlkm` / `odm`）
- [x] 165 Hz 刷新率与 HDR（`supportedRefreshRates [165, 144, 120, 60]`，`mMaxLuminance=3200`）
- [x] Play Store / Play services / LMO 悬浮窗 / LMO 侧边栏
- [x] D2 芯片识别为 `nt72336`，两个 HAL 均 UP
- [x] D2 插帧：60→120（ratio 2）、30→120（ratio 4）、视频 30→120、视频 24→60
- [x] D2 AI 超分（LDSR）
- [x] 息屏双击亮屏（dt2w）
- [x] 顶层 `vbmeta` 34 描述符 / `vbmeta_system` flags 0 / libavb 1.0，链式签名自洽（`avb_inspect` + `avb_selfcheck` 全过）
- [x] D2 游戏专属 GEX 超分下发 `GEX(0x1)` `GEXMode(0x2)`
- [x] D2 游戏 HDR 下发 `SDR2HDR(0x1)` `SDR2HDRMode(0x1)`
- [x] `FrameMaster` 面板显示 `UP (回调已接管)`，`registerCallback failed` 计数为 0
- [x] 挖孔屏适配（`product.img` + `vbmeta_system.img`）
- [x] 相机全功能可用（7 设备枚举全能力、主摄超广角平滑变焦、前摄自拍、前后摄录像及拍照↔录像无缝切换无死锁、修复 `effectButton` 闪退，详见 [`docs/camera.md`](docs/camera.md)）
- [x] 媒体音量调节正常（AOSP 音量曲线与 `ro.config.media_vol_steps=15` 对齐，修复 1% 即最大音量问题，详见 [`docs/audio.md`](docs/audio.md)）
- [x] 通话有声 —— 根因是「加载逻辑被切成两半」：原厂 `audioserver` 会 `dlopen` + 调用
      `registerInterface()` 注册 `IHalAdapterVendorExtension/default`，RisingOS 的 `audioserver`
      删了这段，而 `libaudiohal` 又只做惰性 `waitForService`，两边都不做 → `vsid` / `call_state`
      被静默丢弃。修复：手写 67 KB aarch64 shim（`libdshreg2.so`）在 `.init_array` 里做
      `dlopen`+`dlsym`+调用+置属性，用 `LD_PRELOAD` 注入 `audioserver`，配 watchdog 保活。
      详见 [`docs/audio.md`](docs/audio.md)

**v1/v2 时期的三个缺陷 —— v3 已修，v5 真机实测确认生效：**

| 缺陷（v1/v2 现象） | 根因 | 修复版本 |
|---|---|---|
| GEX 游戏超分不下发（`GEX(0x0)`） | HAL 认的是 `Category:1,MEMC:0,LDSR:0,GEX:1,GEXMode:<1..10>`（内部 `GEXMode << 25` 映射到 `ASICScene.xml` 的 `0x02000000..0x14000000`）；v1/v2 传的 `SceneID:` 被 HAL 忽略 | v3 |
| 游戏 HDR 不下发（`SDR2HDR(0x0)`） | 纯 AOSP 没有 HyperOS DisplayFeature 推 `notifyNitsBrightnessArray`，`libframemaster.so` 内部 `gamehdr not ready` 门控会拦截 `IFrameMaster` 路径 | v3（改直走 `IVisdisplaysrv` 双路：`InvokeID:36` + `InvokeID:45`） |
| `FrameMaster` 面板「等待回调」/ `-38` | JNI 注册 `IFrameMasterCallback` 时未做 `AIBinder_associateClass` | v3 |

二进制证据（本仓库静态验证）：v3/v4/v5 三代 `libwarsaw_d2_jni.so` 的 sha256 完全相同（`0d11bc29…`），且都含 `AIBinder_associateClass`、`AIBinder_Class_define`、`registerCallback failed: %d`；`d2ctl` 从 v3（`621810b2…`）起也含 `AIBinder_associateClass`，并用 `InvokeID:36, Category:0,…` 而非早期猜测的 `InvokeID:49/48/53`；三代 `classes.dex` 都含 `Category:1,MEMC:0,LDSR:0,GEX:1,GEXMode:` 与 `LightPlus:1,LightPlusMode:1,SDR2HDR:1,SDR2HDRMode:1`。

> ⚠️ 上面三条**不是当前缺陷**。早前把它们列成待办，是拿 v1/v2 时期的 logcat 证据误判。
> v5 真机复测（2026-11-26）已确认全部生效，实测方法与原始 log 见 [`docs/d2-engine.md`](docs/d2-engine.md)。

后续补齐（已修复项见上）：

- [x] SIM 卡 / RIL / VoLTE —— 原厂 Qualcomm IMS 上层栈（`org.codeaurora.ims` 三件套 + native 库 + 46 个 framework jar）
      已移植并以 KernelSU 模块固化；Enforcing 下 `mImsMmTelRegistrationState=2`、
      `mMmTelCapabilities=[Voice:true Video:true SMS:true]`、VoLTE 实测 ACTIVE + HD
- [x] 短信收发 —— 7 组实测通过；唯一失败是「联通 → 移动 10086」被对端 3GPP `networkErrorCode=21`
      拒绝（联通不向移动特服号转发），非设备问题
- [x] FOD（屏下指纹）—— 两个闸门是 `locksettings get-disabled=true` 与
      `Touch_Fod_Enable`（ITouchFeature mode 10）未打开；修好后 `dumpsys fingerprint`
      为 `accept:5 / reject:1 / acquire:18 / lockout:0`，指纹已录入并可用
- [x] AOD（息屏显示）—— `framework-res` 的 `config_dozeComponent` 被上游清空、
      `config_dozeAlwaysOnDisplayAvailable=false`，导致 `getDozeComponent()` 返回 null。
      动态 RRO 修不了（`system_server` 提前缓存 framework 资源），必须用**静态** RRO 并在
      `post-fs-data` 阶段叠一层 overlayfs 到 `/product/overlay`。见 [`docs/display.md`](docs/display.md)
- [x] 居中挖孔屏 —— 资源值与 erofs 重打包三条铁律见 [`docs/display.md`](docs/display.md)
- [x] UDFPS 指纹图标尺寸 —— `udfps_icon_size` 的值是 **float 6000**（不是 6000dp），
      代码用 `Resources.getFloat()` 读它，6000 px 的图标塞进 158 px 的圆 → 只露左上角形成楔形。
      RRO 必须写成 `type="dimen" format="float"`，写成 `40dp` 会让 SystemUI 无限崩溃
- [ ] 快充未实测
- [ ] **待查**：锁屏 device entry 图标方向异常（「锁」看起来上下颠倒，指纹图标亦然）。
      已排除图标包、SystemUI/framework 的 `ic_lock*`（RRO 换成纯色块后锁定态零标记色）、
      Compose `Icons.Filled.Lock`（`getLock` 零调用点）、自定义 Drawable、显示旋转。
      代码与 RRO 互相矛盾，推断它在运行期拿了另一份 `Resources`。全部取证见
      [`docs/display.md`](docs/display.md)
- [ ] **待查**：在控制台这个静态界面上开 GEX/HDR 会出现花屏（关掉总开关即恢复）。
      机制未验证过，现有描述只是推测，见 [`docs/d2-engine.md`](docs/d2-engine.md)
- [ ] 已知显示偏差：`TouchFeature: UP (双击亮屏=关)` 但双击实际可用 —— 面板状态不可信，
      原因与实测见 [`docs/d2-engine.md`](docs/d2-engine.md)

### 待改造：从「KSU 打补丁」转向「直接改系统」

> 完整分析（每一项的现状 / 为什么妥协 / 正确做法 / 风险）见
> [`docs/ksu-compromises.md`](docs/ksu-compromises.md)。

以下每条都是**当前靠运行期补丁工作、而不是系统级修复**的项，改造时逐项清理：

- [ ] **`audioserver` 跑在 `u:r:ksu:s0`（root 域）**，不是 `u:r:audioserver:s0`。
      违反最小权限；`init.svc.audioserver` 状态与实际进程不一致；`audioserver.rc` 的
      `on property:init.svc.audioserver=stopped/running` 联动失效。
      正解：编译带 `registerInterface` 加载块的 `audioserver` 进 `system.img`
- [ ] **`system_ext` 靠 overlayfs 叠 10 MB IMS 文件**（4 APK + 22 so + 46 jar），
      每次开机 `cp -a` + `chcon -R`，占 `/data` 且比 erofs 慢；且只能新增不能替换。
      正解：扩容 `system_ext.img` 后直接放进去
- [ ] **音量修复是「降级换可用」**：bind AOSP 版 XML 覆盖 MIUI 版，
      丢了 4 个私有 `AUDIO_USAGE_*`（蓝牙 SCO、通信类通知）与 18 个私有
      `DEVICE_CATEGORY_*`（USB ×12、USB_CE ×2、HEADSET_CE ×2、两个 SPATIALIZER_CE）的专属音量曲线。
      正解：只删非法项、保留 MIUI 其余策略，做成修好版 XML 再 bind（或重打 `odm.img`，**需重新授权**）
- [ ] **AOD 靠三层 overlayfs**（mi_ext → 我们的 → bind 回 `/product/overlay`），排查困难。
      正解：RRO 直接打进 `product.img` 的 `/product/overlay/`（与挖孔屏统一）
- [ ] **相机 `ro.vendor.qti.va_aosp.support=1` 是纯内存态**，重启即失效；`camfix` 脚本未验证。
      正解：写进 `product/build.prop`（需验证 property context），但这仍只是骗 HAL 走 AOSP 路径
- [ ] **锁图标方向异常未解决且 KSU 层无解**（RRO 改装 8 候选全无效，预装 plumpy 却生效）。
      正解：直接改 `SystemUIGoogle.apk` 内资源（重打 `system_ext.img`），或先做 `LD_PRELOAD` 注入 SystemUI 诊断
- [ ] **调试属性残留**：`persist.vendor.camera.logstate` / `persist.vendor.camlog.*` = 2147483647，
      camx 每次开机开满日志。正解：`resetprop --delete`（无需改镜像）
- [ ] **两个常驻轮询守护**：`audio_keepalive.sh` 15 s、`fod_keepalive.sh` 3 s。
      正解：FOD 默认值写进 touch 驱动初始化；音频见第一项
- [ ] **模块与 KernelSU 强绑定**（`ksud sepolicy apply` 的 magiskpolicy 语法、`/data/adb/ksu/bin/resetprop`）。
      正解：sepolicy 改 `*.cil` 进分区 `etc/selinux/`，属性进 `build.prop`，shim 编进 `audioserver`
- [ ] **`vbmeta` 链半残**：`vbmeta_system` 换自建 key（`c6425aee…`），顶层保持原厂靠
      `allow_verification_error` 容忍。正解：顶层也换自建 key 让链内部自洽（或全线禁 AVB）

### ★ 立刻做：备份缺口（不做会丢东西）

> 完整清单（含命令、后果、优先级）见 [`docs/open-issues.md`](docs/open-issues.md) A 节。

- [ ] **A1 模块 payload 零备份** —— `/data/adb/modules/warsaw_ims/files/` 约 10 MB
      （22 个 .so + 46 个 jar + 15 个 xml + 4 个 APK），宿主机 `imsmod/files/` **只有 1 个 audio xml**。
      丢 = IMS（通话/短信/VoLTE）全没，要重走四个炸点
- [ ] **A2 `warsaw-camera-fix` 模块宿主机零备份** —— `find . -iname "*camxoverridesettings*"` 零命中。
      丢 = 相机回 0 设备
- [ ] **A3 重打 `product.img` 的 `fc_prod2.txt` 已随 tmpfs 丢失** —— 拿不到会重演两次 bootloop
      （标签抹成 `unlabeled_t` → init exit 127 → kernel panic）。**必须进仓库**
- [ ] **A4 桩类工具 `mkclass.py` 已丢失** —— 重打 `system_ext.img` 放 IMS 时必须重造桩 dex，工具没了
- [x] **A5 修补后的 `qti-telephony-utils.jar`**（★订正：桩不在 `ims.apk` 里）—— 已备份到 NAS `module/payload/`
- [ ] **A6 `imsmod/` 与 `device_snapshot/` 双份脚本不一致** —— `post-fs-data.sh` 5,344 vs 7,032、
      `service.sh` 1,667 vs 2,346、`uninstall.sh` 950 vs 989；照旧的那份改会漏掉 AOD 段

### 待办：紧急呼叫能力（安全底线）

- [ ] **从未验证紧急呼叫（110/120/119）** —— IMS 移植后 eCall 路径是否可用完全未知。
      下一轮先做「不真拨」的能力检查：`TelephonyManager` 的 emergency 号码列表 +
      `mMmTelCapabilities` 的 EMERGENCY 位

### 待办：功能盲区（完整表见 open-issues.md B 节）

- [ ] 通信：VoWiFi、双卡双 VoLTE 同时注册、卡 2 IMS 实际通话、5G SA↔NSA 切换、
      彩信/长短信/RCS、SIM 热插拔、飞行模式后 IMS 恢复、通话中切卡
- [ ] 相机：**录像**（补丁上了但没测）、三颗摄像头逐一、前置/超广角/长焦切换、
      第三方 App 调用（微信扫一扫）、相机+D2 同开
- [ ] 硬件：**快充**、电池基线、温控、自动亮度曲线、振动、触控采样率、
      **蓝牙耳机/车载/LDAC 通话音频**（音频 XML 改过，SCO 曲线可能受影响）、
      **USB 外接声卡**（USB 曲线被换掉了）、NFC、GPS/北斗、WiFi 6E、OTG、双扬声器
- [ ] 指纹支付场景（微信/支付宝）、人脸解锁
- [ ] **DT2W 双击唤醒无判据**（用户说「都可以」，指纹修复后是否仍可用未知）
- [ ] **`camfix` 脚本重启后是否生效从未验证**

### 待办：结构风险（open-issues.md D 节）

- [ ] **D2 模块无 ROM 版本门控** —— RisingOS 出 OTA 后模块照跑可能挂。
      应在 `post-fs-data.sh` 开头校验 `ro.rising.build.version`，不符则跳过
- [ ] **D3 回滚演练从未做过** —— `uninstall.sh` 从未真机执行；「删模块后系统能否正常启动」未知
- [ ] **D4 只对 user 0 验证过** —— 多用户/工作资料/访客模式下 RRO 范围、IMS `-u`、指纹、AOD 全未知
- [ ] **D5 `mi_product` / `mi_ext` 挂载自检** —— 原厂 `super` 里的这两个被 overlay 使用，
      应有开机自检确认其正常挂载
- [ ] **D6 设备 RTC 每次开机从 2026-11-26 附近重来** —— 所有「按时间 grep logcat」的判据都不可靠。
      要么查清原因，要么在文档里明确「必须 `logcat -c` 后顺序读」

### 待办：自适应刷新率下限

- [ ] **自适应刷新率最低只有 60fps** —— `supportedRefreshRates = [165, 144, 120, 60]` 四个离散档。
      AOSP `RefreshRateSelector` 只能选面板上报的 `DisplayMode`，选不到列表外的档位。
      **第一步（零成本）**：查 VRR range 是否已上报 ——
      `dumpsys SurfaceFlinger | grep -iE "vrr|vsyncPeriod|minFrameRate|maxFrameRate|frameRateRange"`、
      `cat /vendor/etc/displayconfig/display_id_0.xml`。
      若无上报，则 60Hz 是 AOSP 框架下这块面板的物理下限。
      另两条路：往 `dtbo.img` 的 DSI panel 节点加低刷新率 mode（中等风险，仍只是多一个离散档）；
      移植小米 `displayfeature` HAL + 编译改过的 `SurfaceFlinger`（ROM 级，模块做不到）

---

## 硬件基线

| 项 | 值 |
|---|---|
| 代号 | `warsaw` |
| 型号 | M786BC（`iProduct`） |
| SoC | SM8750 |
| 屏幕 | 1280×2772，165 Hz，HDR10 |
| 独显芯片 | Novatek **NT72336**（D2），SPI 挂载 |
| 存储 | UFS，`soc/1d84000.ufshc` |
| 底包 | 官方 `OS4.0.8.0.XHPCNXM`（Android 17 / `CP2A.260605.016`） |
| 内核 | `6.6.118-android15-8-g0908354dac1b-ab16143355-4k` |
| Boot Header | v4，4K page |
| 动态分区 | `super` 13,421,772,800 B，group `qti_dynamic_partitions` |

---

## 三条最重要的一句话结论

1. **`vbmeta_system` 的 AVB flags 必须是 0。** 任何 chained vbmeta 只要 `flags != 0`，
   libavb 直接判 `INVALID_METADATA` 并**不可恢复地**中止——这个错误在解锁状态下也不放行。
   出处：[`docs/avb-flags.md`](docs/avb-flags.md)。

2. **fastbootd 住在 `recovery` 分区里，不在 `system` / `system_ext` / `vendor_boot`。**
   ROM 不打包 `recovery.img` 时，那个槽位永远进不了 fastbootd；想刷动态分区得借另一个槽的 fastbootd。
   出处：[`docs/fastbootd.md`](docs/fastbootd.md)。

3. **别用 ADB 属性判断 bootloader 是不是锁了。** `ro.boot.flash.locked` / `verifiedbootstate`
   在 RisingOS 上是 Play Integrity 过检的**伪装值**。唯一权威是 `fastboot getvar unlocked`。
   出处：[`docs/flashing.md`](docs/flashing.md)。

---

## 工具

```bash
# 体检一个 vbmeta 的结构（描述符分类、flags、libavb 版本、chain 声明）
python3 tools/avb_inspect.py vbmeta.img

# 校验 vbmeta 的描述符与真实镜像是否自洽（刷前必跑）
python3 tools/avb_selfcheck.py --vbmeta vbmeta.img \
    --vbmeta-system vbmeta_system.img --images ./warsaw_images

# 从 boot.img 里扒内核版本与 IKCONFIG
python3 tools/bootimg_info.py boot.img
```

三个脚本都**只读**，不改文件，不依赖第三方库（只用 `avbtool` + 标准库）。

`avb_inspect.py` / `avb_selfcheck.py` 支持 `--avbtool <path>` 或 `$AVBTOOL` 指定 avbtool，
方便在 AOSP 构建环境里直接指向 `external/avb/avbtool.py`（默认查 `/usr/bin/avbtool`）。

```bash
# AOSP 构建环境
AVBTOOL=$ANDROID_BUILD_TOP/external/avb/avbtool.py python3 tools/avb_inspect.py dist/vbmeta.img
python3 tools/avb_selfcheck.py --avbtool $ANDROID_BUILD_TOP/external/avb/avbtool.py \
    --vbmeta dist/vbmeta.img --vbmeta-system dist/vbmeta_system.img --images dist
```

---

## 仓库地址

<https://github.com/SaoZhengOvO/warsaw-risingos-notes>

更新与自检流程见 [`PUSH.md`](PUSH.md)。

---

## 免责

这是一台真实设备上的实验记录，不是通用刷机教程。相同步骤在别的机器 / 别的底包上
可能变砖。所有红线（不回锁、不刷 `super_empty.img`、不动 `xbl`/`abl`/`modem`/`persist`/`efs`）
在 [`docs/flashing.md`](docs/flashing.md) 里，请先读完再动手。

---

## 协议

文档 CC BY-SA 4.0，脚本 MIT。
