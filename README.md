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
| 刷机全流程与红线 | [`docs/flashing.md`](docs/flashing.md) |
| 构建流程：哪些镜像必须用原厂、哪些自己重签 | [`docs/build.md`](docs/build.md) |
| 走过的 11 条死路 | [`docs/dead-ends.md`](docs/dead-ends.md) |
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

待办 / 已知问题：

- [ ] D2 的 GEX 游戏超分：App 选中模式后 `GEX(0x0)` / `GEXMode(0x0)` 未下发（App 侧缺陷）
- [ ] 游戏 HDR（SDR2HDR）：开关 `checked=true` 但 `SDR2HDR(0x0)` 未下发（App 侧缺陷）
- [ ] `FrameMaster` 面板显示「等待回调」而非「回调已接管」，因 JNI 未做 `AIBinder_associateClass`
- [ ] SIM 卡 / RIL / VoLTE 未实测
- [ ] FOD（屏下指纹）、快充未实测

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

---

## 推送到 GitHub

仓库已在本地提交好，但**推送需要你自己的 GitHub 凭据**（我这边没有任何 token / SSH key）。
四种推送方式和检查清单见 [`PUSH.md`](PUSH.md)。

---

## 免责

这是一台真实设备上的实验记录，不是通用刷机教程。相同步骤在别的机器 / 别的底包上
可能变砖。所有红线（不回锁、不刷 `super_empty.img`、不动 `xbl`/`abl`/`modem`/`persist`/`efs`）
在 [`docs/flashing.md`](docs/flashing.md) 里，请先读完再动手。

---

## 协议

文档 CC BY-SA 4.0，脚本 MIT。
