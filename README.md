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
| 音频音量调节修复与通话无声根因 | [`docs/audio.md`](docs/audio.md) |
| 刷机全流程与红线 | [`docs/flashing.md`](docs/flashing.md) |
| 构建流程：哪些镜像必须用原厂、哪些自己重签 | [`docs/build.md`](docs/build.md) |
| 走过的 13 条死路 + 2 个方法论陷阱 | [`docs/dead-ends.md`](docs/dead-ends.md) |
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
- [x] 通话音频通路（`telephony_rx -> earpiece` / `built_in_mic -> telephony_tx`）已建立；**通话无声待修**：
      原厂 `audioserver` 会 `dlopen` + `registerInterface` 注册 `IHalAdapterVendorExtension/default`，
      RisingOS 两端都缺（`audioserver` 删了加载器，`libaudiohal` 只做惰性 `waitForService`），
      导致 `vsid` / `call_state` 被静默丢弃。根因与修复路径见 [`docs/audio.md`](docs/audio.md)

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
- [ ] 快充未实测
- [ ] **待查**：在控制台这个静态界面上开 GEX/HDR 会出现花屏（关掉总开关即恢复）。
      机制未验证过，现有描述只是推测，见 [`docs/d2-engine.md`](docs/d2-engine.md)
- [ ] 已知显示偏差：`TouchFeature: UP (双击亮屏=关)` 但双击实际可用 —— 面板状态不可信，
      原因与实测见 [`docs/d2-engine.md`](docs/d2-engine.md)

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
