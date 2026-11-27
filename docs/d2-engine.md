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
| 游戏专属 GEX 超分 | `GEX(0x0)` `GEXMode(0x0)` ← **未下发** | 0 | ⚠️ App 缺陷 |
| 叠加游戏 HDR | `SDR2HDR(0x0)` `SDR2HDRMode(0x0)` ← **未下发** | - | ⚠️ App 缺陷 |

`GEXSize: 0x00000000` / `GEXOption: 0x00000000` 与「GEX 未下发」一致。

## 关键坑 3：`FrameMaster` 显示「等待回调」

```
E arsaw.d2control: AIBinder_prepareTransaction: Class must be defined
                   for a remote binder transaction. See AIBinder_associateClass.
W WarsawD2JNI: registerCallback failed: -38
```

JNI 注册 `IFrameMasterCallback` 时没做 `AIBinder_associateClass`，
回调注册不上 → 面板停在 `FrameMaster : UP (等待回调)`。

**只影响面板的实时状态显示，不影响任何功能**（插帧/超分都在正常工作）。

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

## App 界面坐标（1280×2772）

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

## 想要「回调已接管」怎么办

需要改 `libwarsaw_d2_jni.so`：在注册 callback 前对 Binder 对象做
`AIBinder_associateClass(binder, <IFrameMasterCallback.Stub.TransactionCode>)`。
这是 App 侧的实现缺陷，与 HAL / 硬件无关。
