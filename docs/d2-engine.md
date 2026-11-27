# D2 独显引擎（Novatek NT72336）逆向笔记

`warsaw` 上有一颗 **Novatek NT72336**（内部叫 D2），通过 SPI 挂在
`/dev/vis_display_spidev` 上，做 MEMC 插帧 / AI 超分 / SDR2HDR。

## 硬件与软件栈

```
应用层    com.xiaomi.warsaw.d2control (D2 独显控制台，system_app)
            │ JNI: libwarsaw_d2_jni.so
            ▼
HAL 层    vendor.xiaomi.hardware.framemaster.IFrameMaster/default
          vendor.novatek.hardware.visdisplaysrv_v2.IVisdisplaysrv/default
            ▼
内核层    /dev/vis_display_spidev  (crw-rw-rw- 10,284)
          Nova_ASIC_Module / NVTICController (builtin，非 .ko)
          [VIS_INFO] 日志走 crtc_commit 上下文
```

相关进程：

| pid | 进程 | 域 |
|---|---|---|
| 1906 | `/odm/bin/hw/vendor.novatek.hardware.visdisplaysrv-service_v2` | root |
| 1877 | `vendor.xiaomi.hardware.displayfeature_aidl-service` | `vendor_hal_displayfeature_xiaomi_default` |
| 1615 | `vendor.xiaomi.hardware.mimd2-service` | root |
| 1191 | 内核工作队列（打 `[VIS_INFO]`） | - |

## 关键坑 1：`d2ctl status` 的 `Chip: none` / `Prop: false` 是**假阴性**

```
$ d2ctl status
DualDPU Chip       : none          ← 假！
FrameMaster Prop   : false         ← 假！
/dev/vis_display   : PRESENT
IFrameMaster HAL   : UP
IVisdisplaysrv HAL : UP
```

`d2ctl` 读的是这两个属性：

```
ro.vendor.display.dualDPU.support
ro.vendor.display.framemaster.enable
```

它们的 SELinux 上下文是 `u:object_r:vendor_displayfeature_prop`：

```
# /vendor/etc/selinux/vendor_property_contexts:294-297
ro.vendor.display.dualDPU.support       u:object_r:vendor_displayfeature_prop:s0
ro.vendor.display.dualDPU_EMVSize       u:object_r:vendor_displayfeature_prop:s0
ro.vendor.display.framemaster.enable    u:object_r:vendor_displayfeature_prop:s0
```

`d2ctl` 以 **shell** 身份跑 → 被拒绝：

```
W libc: Access denied finding property "ro.vendor.display.framemaster.enable"
type=1400 audit(0.0:12230): avc: denied { read }
  for name="u:object_r:vendor_displayfeature_prop:s0"
  scontext=u:r:shell:s0  tclass=file  permissive=0
```

**所以 `d2ctl` 永远读不到，显示 false/none 不代表属性没设。**
这两个属性由 displayfeature HAL 在运行时 `setprop`，四个 build.prop 里都没有。

想看真实值，用 App 自己的面板（它在 `u:r:system_app:s0` 域，有权限），
实测面板显示的是正确的 `Chip : nt72336`。

## 关键坑 2：`ret=-1` 不代表失败

日志里这两种会同时出现：

```
NVTICController_setParameters(137) ret is (-1)
Nova_ASIC_Module: [ASIC_HAL]handleSetParameters(397): MEMC (0x1), MEMCMode (0x2214),
                  InputFPS (0x3c), TargetFPS (0x78)
Nova_ASIC_Module: handleGetMEMCFrameRatio(730) MEMCFrameRatio = 2
```

`ret=-1` 是 `NVTICController` 层的返回值传递语义问题；
底层 `_aidl_return=0`、芯片 `replyJson=00000000`、寄存器读回 `MEMCFrameRatio=2`
都证明**命令确实生效了**。

**判断 D2 有没有工作，只能看这两个：**

```bash
adb logcat -b all -c                      # 必须先清，且必须用 -b all
# ... 点一下 App 的「应用当前 D2 设置」...
adb logcat -d -b all | grep -E 'handleSetParameters\(397\)|MEMCFrameRatio = ' | grep -v adbd
```

- `-b all` 不加抓不到 `Nova_ASIC_Module` 的日志
- `grep -v adbd` 不加会被 adb 命令回显淹没

## 实测矩阵

| 模式 | `handleSetParameters(397)` | `MEMCFrameRatio` | 结论 |
|---|---|---|---|
| 直通关闭 (AnalogBypass) | `MEMC(0x0)` 全 0 | 0 | ✅ |
| 游戏插帧 60→120 | `MEMC(0x1)` `MEMCMode(0x2214)` `InputFPS(0x3c=60)` `TargetFPS(0x78=120)` | **2** | ✅ |
| 游戏插帧 30→120 | `MEMC(0x1)` `InputFPS(0x1e=30)` `TargetFPS(0x78=120)` | **4** | ✅ |
| 视频插帧 30→120 | `MEMC(0x1)` | 4 | ✅ |
| 视频插帧 24→60 | `MEMC(0x1)` | 2 | ✅ |
| 通用 AI 超分 (LDSR) | `handleSetLightPlus(663)` 里 `LDSR(0x2)` | 0 | ✅ |
| 游戏专属 GEX 超分 | **v5**：`Category(0x1)` `GEX(0x1)` `GEXMode(0x2)` | 0 | ✅（v5 实测） |
| 叠加游戏 HDR | **v5**：`Category(0x1)` `SDR2HDR(0x1)` `SDR2HDRMode(0x1)` | - | ✅（v5 实测） |

> 上面 GEX 与 SDR2HDR 两行是 **v5 真机实测值**（2026-11-26，`9-261126-1053-CORE-COMMUNITY-warsaw`）。
> v1/v2 时期这两项观测到的都是 `0x0`，根因与修复见下一节。

`showUsecaseInfo` 也随之从 v2 时期的 `GEXSize: 0x0` / `GEXOption: 0x0`
变成 v5 的 `GEXSize: 0x05000AD4` / `GEXOption: 0x00C01191`，
并出现 `vis_ops_setSceneMode(768)F/W support GEX table extension.` —— GEX 表扩展真正加载了。

### v5 复测方法（可复现）

```bash
# 1. 唤醒 + 解锁 + 拉起控制台
adb shell input keyevent KEYCODE_WAKEUP
adb shell input swipe 640 2200 640 800 200
adb shell am start -n com.xiaomi.warsaw.d2control/.D2ControlActivity

# 2. 取当前坐标（v5 是 MD3 界面，坐标与 v1/v2 完全不同）
adb shell uiautomator dump /sdcard/u.xml && adb pull /sdcard/u.xml

# 3. 清日志 → 点某个引擎 → 抓参数
adb logcat -b all -c
adb shell input tap <x> <y>
adb logcat -d -b all | grep 'handleSetParameters(397)' | grep -v adbd | tail -1
```

实测要点：

- **总开关是前提**：顶部「启用独显增强」`Switch` 关着时，下面所有引擎开关都是灰的，
  点了也不会下发任何参数（芯片一路 `Category(0x0)`）。
- **HDR 可独立开启**：不需要先开 MEMC 或超分，`SDR2HDR(0x1)` 单独下发即可。
- **GEX 模型会影响 `GEXMode`**：选「绝区零」时下发 `GEXMode(0x2)`，选「原神」时 `GEXMode(0x1)`，
  与 `D2Preset.GEX_SCENES` 里 `id` 字段一一对应。
- **`MEMCFrameRatio` 只反映 MEMC**：开 GEX/HDR 而没开插帧时，它仍然是 `0`，
  这是正常的，**不要**据此判断 GEX 没生效。判断 GEX 要看 `handleSetParameters(397)` 里的 `GEX(0x1)`。

### 一个待查现象：静态界面上开 GEX/HDR 会出现显示异常

在控制台这个**静态界面**上开 GEX 超分（叠着 HDR）时，屏幕出现了花屏；
关掉总开关后立刻恢复。当时的静帧下 GEX 拿不到有效输入是**推测**，尚未验证：
既没有对照实验，也没有读 HAL 侧的分辨率/用例日志。写在这里当线索，不要当结论。

已知的确定部分：关掉总开关后 `Category / GEX / GEXMode / SDR2HDR / MEMC` 全部回 `0x0`、
`MEMCFrameRatio = 0`、`renderFrameRate` 保持 165、画面恢复正常。

## GEX / SDR2HDR 为什么不下发（v1/v2 根因，v3 已修）

**GEX 游戏超分**：反汇编 `odm/bin/hw/vendor.novatek.hardware.visdisplaysrv-service_v2`
的 `handleSetParameters`（`InvokeID:36`）确认，HAL 认的键是：

```
Category:1,MEMC:0,LDSR:0,GEX:1,GEXMode:<1..10>
```

HAL 内部按 `GEXMode << 25` 映射成 `ASICScene.xml` 里的 `0x02000000..0x14000000`。
v1/v2 传的是 `SceneID:` —— 这个键 HAL 根本不看，所以 GEX 永远是 `0x0`。

**游戏 HDR（SDR2HDR）**：纯 AOSP 下没有 HyperOS 的 DisplayFeature 服务去推
`notifyNitsBrightnessArray`，`libframemaster.so` 内部有个 `gamehdr not ready`
门控会把 `IFrameMaster` 这条路径直接拦掉。v3 改为**直走 `IVisdisplaysrv` 双路下发**：

```
InvokeID:36   Category:1,SDR2HDR:1,SDR2HDRMode:1,LightPlus:1,LightPlusMode:1
InvokeID:45   setLightPlus（同上串）
```

并且支持不依赖 MEMC / SR 单独开启 HDR。

**核对方法**（v5 上复测时用）：

```bash
adb logcat -b all -c
# 在 App 里选 GEX 超分 / 打开游戏 HDR
adb logcat -d -b all | grep -E 'handleSetParameters\(397\)' | grep -v adbd
# 期望看到 GEX (0x1)、GEXMode (0xN)（N 对应所选游戏 1..10）
# 期望看到 SDR2HDR (0x1)、SDR2HDRMode (0x1)
```

## 关键坑 3：`FrameMaster` 显示「等待回调」（v1/v2 现象，v3 已修）

```
E arsaw.d2control: AIBinder_prepareTransaction: Class must be defined
                   for a remote binder transaction. See AIBinder_associateClass.
W WarsawD2JNI: registerCallback failed: -38
```

根因：JNI 注册 `IFrameMasterCallback` 时没做 `AIBinder_associateClass`，
回调注册不上 → 面板停在 `FrameMaster : UP (等待回调)`。
**只影响面板的实时状态显示，不影响任何功能**（插帧/超分都在正常工作）。

**v3 起已修**：`warsaw_d2_jni.cpp` 与 `d2ctl.cpp` 都补上了 `AIBinder_associateClass()`，
`-38` 清零。本仓库静态验证：v3 / v4 / v5 三代 `libwarsaw_d2_jni.so` 的 sha256
完全相同（`0d11bc29…`），且都含这些符号：

```
AIBinder_associateClass
AIBinder_Class_define
AIBinder_markVintfStability
AIBinder_associateClass failed for %s
registerCallback failed: %d
Connected to %s and registered VINTF callback
```

`d2ctl` 也是从 v3（`621810b2…`，18,440 B）起就含 `AIBinder_associateClass`（2 处），
v4/v5（`6d27971c…`，20,176 B）保持。

对比 binder 描述符也能看出问题：

```
350 vendor.novatek.hardware.visdisplaysrv_v2.IVisdisplaysrv/default:
      [vendor.novatek.hardware.visdisplaysrv_v2.IVisdisplaysrv]     ← 正常
447 vendor.xiaomi.hardware.framemaster.IFrameMaster/default: []     ← 描述符为空
```

## AIDL 事务码（v4 之后已对齐）

早期版本的自编译 `d2ctl` 靠猜事务码，全部 `-38`（`UNKNOWN_TRANSACTION`）：

```
ERROR: invoke_str("InvokeID:49") transact failed: -38
ERROR: invoke_str("InvokeID:48") transact failed: -38
ERROR: invoke_str("InvokeID:53") transact failed: -38
```

从原厂 `odm` 二进制反汇编对齐后的协议：

`IFrameMaster/default`（`@VintfStability` V1，hash `be57c68fe4876b8f5de9d3bcf662d0d35e71fa60`）

| tx | 方法 | 参数 |
|---|---|---|
| 1 | `setParameter` | `featureId, status, targetFps, cmd, pkg` |
| 2 | `notifyBacklight` | `float` |
| 5 | ... | |

`featureId`：`0`=GAMEHDR、`2`=VIDEOMEMC、`3`=GAMEMEMC
`targetFps`：`60 / 90 / 120 / 144 / 165`

## App 界面坐标（1280×2772）— ⚠️ 仅适用 v1/v2 旧界面

> **v5 已换成纯原生 Material Design 3 界面，下表的按钮一个都不存在了。**
> 静态校验：v3/v4 的 `classes.dex` 里 `应用当前 D2 设置` / `一键直通关闭` / `刷新芯片状态`
> 各命中 1 次，v5 里**全部 0 命中**；v5 新增 `启用独显增强`、`m3_bg` / `m3_card` / `m3_card_inactive`。
>
> v5 结构（`D2ControlActivity`）：顶部 `Switch mMainSwitch` 总开关卡片
> 「启用独显增强」 → 卡片式分组（动态插帧 / AI 超分含 GEX 子项 / 游戏 HDR）
> → **点选即时生效，没有「应用」按钮** → 已安装应用选择器 → 硬件状态摘要卡片。
>
> 在 v5 上操作前请重新 `uiautomator dump` 取当前坐标。

**必须用 `uiautomator dump` 拿，别手估**——手估的坐标在锁屏/布局变化后全失效：

```bash
adb shell uiautomator dump /sdcard/u.xml && adb pull /sdcard/u.xml
```

| 控件 | 坐标 |
|---|---|
| 刷新芯片状态 | (210, 666) |
| 一键直通关闭 | (534, 666) |
| 直通关闭 (AnalogBypass) | (348, 932) |
| 游戏插帧 60→120fps | (310, 1046) |
| 游戏插帧 30→120fps | (309, 1160) |
| 视频插帧 30→120fps | (309, 1274) |
| 视频插帧 24→60fps | (300, 1388) |
| 通用 AI 超分 (LDSR) | (293, 1502) |
| 游戏专属 GEX 超分 | (285, 1616) |
| GEX 模型下拉 | (568, 1882) |
| 游戏 HDR 开关 | (640, 2023) |
| 应用当前 D2 设置 | (640, 2164) |
| 按应用自动切换 | (640, 2430) |

GEX 模型清单：

| 游戏 | 常量 | 值 |
|---|---|---|
| 原神 | `GEX_GENSHIN` | `0x02000000` |
| 绝区零 | `GEX_ZERO` | `0x04000000` |
| 崩坏星穹铁道 | `GEX_STAR` | `0x06000000` |
| 王者荣耀 | `GEX_HONOR` | `0x08000000` |
| 和平精英 / PUBG | `GEX_PUBG` | `0x0A000000` |
| 动漫视频超分 | `GEX_ANIME` | `0x0C000000` |
| 穿越火线 | `GEX_FIRE` | `0x0E000000` |
| 三角洲行动 | `GEX_DELTAFORCE` | `0x10000000` |
| 决胜巅峰 | `GEX_BANGBANG` | `0x12000000` |
| 使命召唤手游 | `GEX_CODM` | `0x14000000` |

## App 入口

**没有桌面图标**（故意的）。两个入口：

1. 设置 → 显示 → **独显与显示增强**
2. 下拉控制中心 → 长按 **D2 独显** 磁贴

Activity：`com.xiaomi.warsaw.d2control/.D2ControlActivity`
IntentFilter 只注册了：

```
android.service.quicksettings.action.QS_TILE_PREFERENCES
com.android.settings.action.IA_SETTINGS
```

## 测试 D2 时的两个操作陷阱

1. **锁屏时点击无效**。必须先：

   ```bash
   adb shell input keyevent KEYCODE_WAKEUP
   adb shell input swipe 640 2200 640 800 200     # 上滑解锁
   adb shell dumpsys window | grep mDreamingLockscreen   # 要看到 false
   ```

2. **自动熄屏 30 秒会截出黑图**。测试期间临时改：

   ```bash
   adb shell settings put system screen_off_timeout 1800000
   # 测完恢复
   adb shell settings put system screen_off_timeout 30000
   ```

## 「回调已接管」— v5 已实测通过

做法是在注册 callback 前对 Binder 对象做
`AIBinder_associateClass(binder, <IFrameMasterCallback.Stub.TransactionCode>)`。

**静态验证**：

```bash
unzip -o -q WarsawD2Control.apk lib/arm64-v8a/libwarsaw_d2_jni.so -d /tmp/x
strings -a /tmp/x/lib/arm64-v8a/libwarsaw_d2_jni.so | grep AIBinder_associateClass
```

**v5 真机实测（2026-11-26）**——诊断弹窗原文：

```
独显芯片      : nt72336
FrameMaster   : UP (回调已接管)      ← 不再是「等待回调」
VisdisplayV2  : UP
TouchFeature  : UP (双击亮屏=关)
锁定刷新率    : 未锁定
SceneMode     : 0x00000000
MEMC 倍率     : 0x
面板实时刷新  : 165 Hz
```

logcat 侧同时满足：

```bash
adb logcat -d -b all | grep -c 'registerCallback failed'      # → 0
adb logcat -d -b all | grep -c 'WarsawD2JNI: FrameMaster callback'   # → 16 条实时回调
```

回调确实在跑，样例：

```
WarsawD2JNI: FrameMaster callback: caseId=0  status=1 value=60
WarsawD2JNI: FrameMaster callback: caseId=10 status=1 value=3
WarsawD2JNI: FrameMaster callback: caseId=10 status=0 value=2
```

---

## 息屏双击亮屏（DT2W）

走的是小米的触摸 HAL，跟 D2 无关：

| 项 | 值 |
|---|---|
| 服务 | `vendor.xiaomi.hw.touchfeature.ITouchFeature/default` |
| 事务码 | `tx=9` → `setModeValue(touchId, mode, value)`；`tx=1` → `getModeCurValue` |
| 本功能参数 | `setModeValue(0, 14, 1)`（`mode 14 = Touch_Doubletap_Mode`，`touchId 0 = TOUCH_ID_DEFAULT`） |
| 驱动侧 | `goodix_core.ko` 上报 `KEY_WAKEUP=143` |
| SELinux | `system_app` 域原厂策略已放行，无需额外规则 |

### ⚠️ 已知的显示偏差：面板写「关」，功能其实是开的

**真机实测确认（2026-11-27）**：打开「熄屏双击亮屏」之后，
D2 控制台的诊断弹窗里 `TouchFeature` 那行**仍然显示「双击亮屏=关」**，
但实际熄屏双击**能正常点亮**。

即：诊断面板的这行状态**不可信**，判据只能是自己双击试一下。

原因：`getDoubleTap()` 走 `getModeCurValue(0, 14)`（`tx=1`），
读到的是驱动侧缓存的初值，而不是 `setModeValue(0, 14, 1)`（`tx=9`）写入后的当前值。
`setModeValue` 本身返回成功且有 logcat 记录：

```
I WarsawD2JNI: setModeValue(touch=0, mode=14, val=1) -> true
```

属于纯显示问题，不影响功能。**别因为面板写「关」就以为没开。**

App 侧实现（`TouchFeatureClient`，v5 dex 反编译）：

```java
private static final int TX_SET_MODE_VALUE = 9;
public  static final int MODE_DOUBLETAP = 14;
public  static final int TOUCH_ID_DEFAULT = 0;

public static boolean setDoubleTap(boolean z) {
    return setModeValue(0, 14, z ? 1 : 0);
}
public static boolean getDoubleTap() {
    return getModeCurValue(0, 14);
}
```

在 `D2ControlActivity` 里作为「屏幕唤醒手势」卡片暴露给用户。
