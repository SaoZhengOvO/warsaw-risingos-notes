# 待办全表 —— 备份缺口、功能盲区、结构风险

> 上一份 [`ksu-compromises.md`](ksu-compromises.md) 讲的是「补丁不干净」。
> 这份讲的是**更致命的一类：补丁会整个消失**，以及**根本没验证过的功能**。

---

## A. 备份 / 可复现性缺口（★最致命）

### A1. 模块 payload 全部只存在于设备上

**现状**：`/data/adb/modules/warsaw_ims/files/` 里有约 **10 MB** 的 IMS 移植件：

```
files/lib64/       22 个 native .so（约 3.7 MB）
files/framework/   46 个 jar（约 6.4 MB）
files/permissions/ 15 个 xml
files/priv-app/    4 个 APK（ims / QtiTelephony / qcrilmsgtunnel / ImsDataChannelService，约 2.2 MB）
files/audio/       audio_module_config_primary.xml（27,964 B）  ← 只有这个备份了
files/product_overlay/ WarsawAodOverlay.apk
files/{libdshreg2.so, libaudiohalvendorextn.so, qti-audio-types-aidl-V1-ndk.so}
```

**宿主机上的实际备份**：

```
imsmod/files/                     → 1 个文件（只有 audio xml）
imsmod/device_snapshot/           → 7 个脚本，无任何 payload
```

**⇒ 除 audio xml 外，全部 payload 零备份。**

**后果**：手机丢了 / `/data` 被 `fastboot -w` / 模块被误删 → **IMS（通话/短信/VolTE）全没了**，
得从头再走一遍「四个炸点」（shared library → `RegistrantList` → `TelephonyBaseUtilsStub` 桩 dex →
`libbinder.so not found in namespace`），那是好几天的工作量。

**要做**：
```bash
adb pull /data/adb/modules/warsaw_ims/files/ ./ims_payload_backup/
# 连同文件的 SELinux 标签一起记录
adb shell 'ls -ZR /data/adb/modules/warsaw_ims/files/' > ims_payload_labels.txt
```
存到 workspace，并在仓库里放 **SHA256SUMS**（payload 不进 git，但校验和要进）。

---

### A2. `warsaw-camera-fix` 模块在宿主机完全没有备份

**现状**：设备上有 `/data/adb/modules/warsaw-camera-fix/`，含：

```
files/camxoverridesettings.txt        18,752 B   ← 调好的 camx 参数
files/libmicamera_hal_core*.so        4,606,456 B ← 录像缓冲补丁
files/libmicamera_aidl_device*.so     518,448 B
system.prop
```

**宿主机搜索结果**：`find . -iname "*camfix*" -o -iname "*camxoverridesettings*" -o -iname "libmicamera*"`
→ **零命中**。

**后果**：相机现在虽然只有「`va_aosp.support` 内存态」这一个缺陷，但
**一旦模块丢失，相机立刻回到 0 设备**（连 7 个设备的枚举都没有）。

**要做**：同样 `adb pull` + 记录标签 + 校验和。

---

### A3. 重打 `product.img` 必需的 `file_contexts` 规则文件已丢失

**现状**：`/tmp/fc_prod2.txt`（16 条 SELinux 规则）**随 tmpfs 重启清空**，工作区也没有副本。

**后果**：下次重打 `product.img` 时，如果拿不到这份规则，就会重演**两次 bootloop**
（把 1,861 个文件的标签抹成 `unlabeled_t` → init `exit_group(127)` → kernel panic）。

**要做**：
1. 从设备 `/system/etc/selinux/plat_file_contexts` 第 442–456 / 488 行重新提取（`docs/display.md` 有行号）
2. 把规则文件**放进仓库**（它是纯文本，几十行，没理由不进 git）
3. 把「14 次 / 13 种标签」的校验脚本也放进去

**这是必须做的**，因为 `product.img` 是后续所有 RRO 的落点。

---

### A4. 手写桩类工具 `mkclass.py` 已丢失

**现状**：修 IMS 时为了造 `android.telephony.TelephonyBaseUtilsStub`（RisingOS 删掉的 MIUI 私有类），
用 `struct.pack` 手写 `.class` 文件（major 52，`isMiuiRom()Z` = `03 ac`），
再 `d8 --min-api 37 --output merged <orig_classes.dex> Stub.class` 合并进现有 dex。

**宿主机搜索结果**：`find . -name "mkclass.py" -o -name "*Stub.class"` → **零命中**。

**后果**：将来若要重打 `system_ext.img` 把 IMS 放进去（见 `ksu-compromises.md` 第 2 项），
**必须重新打这个桩**，而工具没了。

**要做**：把 `mkclass.py` 重写出来放进仓库（它只有几十行），连同「4 处调用语义都是
『只有 MIUI 才做某动作』，返回 false 是正确降级」的说明。

---

### A5. 修补后的 **`qti-telephony-utils.jar`** 无备份（★订正：不是 `ims.apk`）

**2026-11-29 实测订正**：以前这里写「修补后的 `ims.apk`（`class_defs` 14→15）无备份」，**判断是错的**。

三份 `ims.apk` 逐字节对比：

```
/tmp/stsysext/priv-app/ims/ims.apk                              914,699  14b9fa06…
/data/adb/modules/warsaw_ims/files/priv-app/ims/ims.apk         914,699  14b9fa06…
设备 /system_ext/priv-app/ims/ims.apk                            914,699  14b9fa06…
→ 完全相同，class_defs 都是 540
```

真正的差异在 framework jar：

```
/system_ext/framework/qti-telephony-utils.jar     原厂 49,490  →  设备 49,879  (+389 B)  ← 桩在这里
/system_ext/framework/qti-telephony-common.jar    原厂 1,109,106 → 设备 1,109,106 (无变化)
/system_ext/priv-app/ims/ims.apk                  原厂 914,699  →  设备 914,699  (无变化)
```

**桩的完整定义**（`dexdump -d` 实测，`classes.dex` 49,504 B）：

```
Class descriptor : 'Landroid/telephony/TelephonyBaseUtilsStub;'
Access flags     : 0x0001 (PUBLIC)
Superclass       : 'Ljava/lang/Object;'
Direct methods:
  #0  isMiuiRom  ()Z  PUBLIC STATIC
      002df8: 1200  |0000: const/4 v0, #int 0
      002e0a: 0f00  |0001: return v0
```

只有一个静态方法，恒返回 `false`。4 处调用都是「只有 MIUI 才做某动作」，返回 `false` = 走标准
Qualcomm 分支。

**已备份**（2026-11-29 19:21）：
- `module/payload/qti-telephony-utils.patched.jar`（49,879 B，`c148e220f1a64a79…`）
- `module/payload/STUB-CLASS-REBUILD.md`（反汇编 + 重建方法，`mkclass.py` 丢了也能重造）

---

### A6. 宿主机 `imsmod/` 的脚本是旧版，与设备不一致

| 文件 | 宿主机 | 设备 |
|---|---|---|
| `post-fs-data.sh` | **5,344 B**（缺 AOD overlayfs 段） | **7,032 B** |
| `service.sh` | **1,667 B**（缺 `MODDIR` 等） | **2,346 B** |
| `uninstall.sh` | **950 B** | **989 B** |
| `audio_keepalive.sh` / `fod_keepalive.sh` / `sepolicy.rule` / `module.prop` | 一致 | 一致 |

**后果**：`device_snapshot/` 里有正确版本，但**两份并存**，将来照 `imsmod/` 那份改就会漏掉 AOD 段 ——
而 AOD 段缺失 = AOD 修复失效。

**要做**：把 `device_snapshot/` 提为唯一权威，删掉 `imsmod/` 里的旧副本，或明确标注
「`imsmod/*.sh` 已作废，见 `device_snapshot/`」。

---

## B. 功能盲区（从没验证过）

### B1. 通信类

| 项 | 状态 | 为什么要验 |
|---|---|---|
| **紧急呼叫（110/120/119）** | **从未测** | 这是唯一「测不了但必须能工作」的功能。IMS 移植后 eCall 路径是否可用完全未知 |
| VoWiFi（WiFi 通话） | 未测 | 只验了 VoLTE |
| 双卡双 VoLTE 同时注册 | 未测 | 只验了「有一路 VoLTE ACTIVE」 |
| 卡 2 的 IMS | 未测 | `set-ims-service` 三条都返回 true，但没实际用卡 2 通话 |
| 5G SA ↔ NSA 切换 | 未测 | 只观察到 `NR_SA` |
| 彩信 / 长短信（>70 字自动分段）/ RCS | 未测 | 只测了 7 组短消息 |
| SIM 卡热插拔 | 未测 | 拔插后 IMS 是否自动恢复 |
| 双卡数据切换 | 未测 | |
| 来电时切卡 / 通话中插拔耳机 | 未测 | |
| 飞行模式开关后 IMS 恢复 | 未测 | `set-ims-service` 不持久，飞行模式会不会丢 |

> **紧急呼叫列为最高优先级**：它是安全底线。下一轮应该至少在「不真的拨出去」的前提下，
> 检查 `TelephonyManager` 报告的 emergency 号码列表与 IMS emergency capability
> （`mMmTelCapabilities` 的 EMERGENCY 位）是否正确。

### B2. 相机

| 项 | 状态 |
|---|---|
| **录像** | 未验证（`MiHal3BufferMgr` 补丁上了但没测过录一段） |
| 三颗摄像头逐一 | 未逐一验证（只看了「7 个设备」） |
| 前置 / 超广角 / 长焦切换 | 未验证 |
| Aperture「画幅右侧按钮」闪退 | 已知（`PhotoJpegUltraHdr` 不支持），未修 |
| 第三方 App 调用相机（微信扫一扫、扫码） | 未测 |
| 相机 + D2 引擎同时开 | 未测 |

### B3. 硬件 / 系统

| 项 | 状态 |
|---|---|
| **快充** | 未实测（充电功率、是否走 67W/120W） |
| 电池续航基线 | 未测（作为后续对比基准） |
| 温控 / 长时间游戏降频 | 未测 |
| 自动亮度 | 未验（`mMaxLuminance=3200` 已确认，但曲线未验） |
| 振动马达（强度/波形） | 未验 |
| 触控采样率 | 未验 |
| 蓝牙（耳机 / LDAC / 车载 / 通话音频路由） | 未验 —— **音频改了 XML，蓝牙 SCO 曲线可能受影响** |
| NFC | 未验 |
| GPS / 北斗定位 | 未验 |
| WiFi 6E / 热点 | 未验 |
| USB OTG / 外接声卡 | 未验 —— **音量 XML 里 USB 曲线被换掉了** |
| 双扬声器 / 立体声 | 未验 |
| 指纹在支付场景（微信/支付宝） | 未验 |
| 人脸解锁 | 未验（`dumpsys biometric` 有 `ID(1008), modality 8`） |

### B4. 已经「修好」但只有单点证据的

| 项 | 证据强度 |
|---|---|
| 音量分级 | 强（0/1/5/30/75/150 逐级验过，speaker 全跟随） |
| 通话有声 | 中（用户说「有声音了」，PAL 日志有 voice 流；但只打了 1 通） |
| 短信 | 中（7 组） |
| FOD | 中（`accept:5 / reject:1`，但只用了一根手指、一个角度） |
| AOD | 中（截图像素统计 + logcat 有 `Entering dreamland`） |
| 挖孔屏 | 强（像素级 `OVERLAP: []`） |
| UDFPS 图标 | 强（像素级 bbox 居中、无楔形） |
| **DT2W 双击唤醒** | **弱**（用户说「都可以」，无判据；且指纹修复后是否仍可用未知） |
| **`camfix` 脚本重启后是否生效** | **无**（从未真机重启验证过） |

---

## C. 已知但未修的问题

| # | 问题 | 现状 |
|---|---|---|
| C1 | **锁屏 device entry 图标方向异常** | 完全回滚。KSU/RRO 层无解，需改 APK 或注入 SystemUI（见 `ksu-compromises.md` 第 7 项） |
| C2 | **GEX/HDR 同时开导致花屏** | 只知「关总开关可恢复」，机制未验证。可能是 D2 引擎的 GEX 与 SDR2HDR 在同一个 pipe 上冲突 |
| C3 | **Aperture 画幅右侧按钮闪退** | `PhotoJpegUltraHdr`（`OUTPUT_FORMAT_JPEG_ULTRA_HDR=1`）不受支持 |
| C4 | **相机 `va_aosp.support` 内存态** | 重启失效（`camfix` 未验证） |
| C5 | **`persist.vendor.camera.logstate` 等调试属性** | = 2147483647，每次开机开满日志 |
| C6 | **自适应刷新率最低 60fps** | 见 README 待办；第一步是查 VRR range 是否上报 |
| C7 | **设备 RTC 每次开机从 2026-11-26 附近重来** | 未查（可能是 `persist` 里的时间没写，或 RTC 电池/`time_daemon` 问题）。**这会导致按宿主时间戳 grep 设备日志完全错位** |
| C8 | **`TouchFeature: UP (双击亮屏=关)` 但双击实际可用** | 面板状态不可信（`getModeCurValue` 读驱动缓存初值） |
| C9 | **D2 引擎的 `d2ctl status` 部分行不可信** | `DualDPU Chip: none` 是 shell 被 SELinux 拒读 |

---

## D. 结构 / 长期风险

### D1. 模块与 KernelSU 强绑定

`ksud sepolicy apply`（magiskpolicy 语法）、`/data/adb/ksu/bin/resetprop`、
`/data/adb/modules/` 布局 —— 换 Magisk 或 KSU 换大版本都可能失效。

### D2. 升级路径完全没考虑

**如果 RisingOS 出 OTA**：

- 模块的 overlayfs 会与新 `system_ext` 冲突（`cp -a` 覆盖 + 重新挂载）
- `libdshreg2.so` 依赖的 `libaudiohalvendorextension` ABI 可能变
- IMS 的 46 个 jar 与新的 framework 可能版本不匹配
- **模块没有版本门控** —— 装上新 ROM 后模块照跑，可能挂

**要做**：模块 `post-fs-data.sh` 开头加 ROM 指纹校验（`ro.rising.build.version`），
版本不符就跳过并记日志。

### D3. 回滚演练从未做过

- `uninstall.sh` 从未在真机上执行过
- `fastboot -w` + 重刷 9 镜像的完整恢复流程从未演练
- **不知道「模块删除后系统能否正常启动」** —— overlayfs / sepolicy / 属性全在，
  删模块如果不清理干净可能残留

**要做**：找一次机会做完整回滚演练（先备份 `/data`）。

### D4. 只对 user 0 做过

所有验证都在主用户（`user 0`）下。多用户 / 工作资料 / 访客模式下：

- RRO 的 `--user 0` 启用范围
- IMS 的 `set-ims-service -u 0`（有 `-u` 参数但只设了 0）
- 指纹 / AOD

全部未知。

### D5. `super` 分区从未碰过，但也没验过

目前只刷 9 个分区，`super` 保持原厂。但 `super` 里的原厂 `system`/`product`/`system_ext`
（`mi_product_a` / `mi_ext_a`）仍然挂载并被 overlay 使用 ——
**如果某次 `fastboot -w` 或 `super_empty.img` 被误操作，这些就没了**（红线里已经禁止，但要有检测）。

**要做**：写个开机自检，检查 `mi_product` / `mi_ext` 是否正常挂载。

### D6. 时间戳偏移会让所有日志排查失效

设备每次开机 RTC 从 `2026-11-26 11:00` 附近重来。
**现在所有「按时间 grep logcat」的判据都不可靠**，只能靠 `logcat -c` 清空后按顺序读。

**要做**：查清 RTC 为什么不同步（`time_daemon` / `persist.time` / NTP），或在文档里明确
「所有设备日志时间戳不可信，必须 `logcat -c` 后顺序读」。

---

## E. 优先级建议

### 立刻做（不做会丢东西）

1. **A1 / A2**：`adb pull` 两个模块的全部 payload + 记录标签 + 生成校验和
2. **A3**：重建 `fc_prod2.txt` 并**进仓库**
3. **A4**：重写 `mkclass.py` 进仓库
4. **A5**：备份修补后的 `qti-telephony-utils.jar`（★不是 `ims.apk`）
5. **A6**：消除 `imsmod/` 与 `device_snapshot/` 的双份歧义

### 下一轮设备连接时做

6. **B1 紧急呼叫能力检查**（不真拨，只查 capability）
7. **B2 录像**验证
8. **B3 快充 / 蓝牙通话**验证（音频 XML 改过，蓝牙 SCO 值得特意测）
9. **C6 刷新率 VRR range 那两条命令**
10. **D6 RTC 排查**

### 改镜像时做

11. `ksu-compromises.md` 里那 9 项改造（顺序表在那边）
12. **D2** 模块版本门控
13. **D3** 回滚演练
14. **D5** `mi_product` / `mi_ext` 挂载自检

---

## F. 一句话

**技术债里最贵的不是「补丁不干净」，是「补丁只有一份，在手机上」。**
`A1`–`A6` 六项备份缺口，任何一次误操作都能让几天的工作归零。
**这六项应该在做任何新功能之前先做完。**
