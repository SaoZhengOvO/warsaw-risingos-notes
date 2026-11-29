# KSU 模块的妥协清单 —— 技术债与「直接改系统」的正确做法

> 这份文档回答一个问题：**哪些修复是靠 KernelSU 模块「打补丁」实现的，
> 而不是真正的系统级修复？**
>
> 每一个妥协项都记了三件事：**现在怎么做的 / 为什么妥协 / 直接改系统该怎么做。**
> 后续改成直接修改镜像时，按这份清单逐项清理。

---

## 零、为什么会妥协

KernelSU 模块能做的事，本质只有三类：

1. **挂载**（overlayfs / bind）—— 让某个路径看到不同的内容
2. **注入**（`LD_PRELOAD` / 改属性）—— 影响运行期行为
3. **SELinux 补丁**（`ksud sepolicy apply`）—— 补运行期的权限缺口

它**做不到**的事：

- 改只读分区里的文件内容（`system` / `system_ext` / `product` / `odm` / `vendor` 全是 erofs）
- 改 APK 里编译进去的资源/代码
- 在 init 的 mount namespace 里做事（见 [`dead-ends.md`](dead-ends.md) §16）
- 提供正确的 SELinux 域（只能补 allow，不能改域转换）

所以凡是「需要改镜像内容」的修复，都被迫退化成了运行期叠加。**这些叠加是有效的，但不是干净的。**

---

## 一、妥协清单（按严重程度排序）

### 严重度 ★★★：影响正确性或安全模型

#### 1. `audioserver` 跑在错误的 SELinux 域

**现状**：`audio_keepalive.sh` 用 `setprop ctl.stop audioserver` 停掉 init 拉起的实例，
再用 `setsid env LD_PRELOAD=... /system/bin/audioserver &` 手工拉起。

**后果**：

```
ps -A -o PID,PPID,NAME,LABEL
  6892  6803  audioserver  u:r:ksu:s0        ← 我们的（root 域）
  21690     1  audiohalservice.qti  u:r:hal_audio_default:s0
```

- 进程域是 **`u:r:ksu:s0`（root）**，不是 `u:r:audioserver:s0`
- 功能正常、零 avc denial，但**违反了最小权限原则** —— 一个音频服务不该有 root 权限
- `init.svc.audioserver` 的状态与实际进程不一致（init 以为它 stopped）
- `audioserver.rc` 里 `on property:init.svc.audioserver=stopped` → 重启 5 个 HAL 的逻辑不生效
- `onrestart` 也不会触发

**为什么妥协**：RisingOS 的 `audioserver`（3,120,800 B）编译时就没有那段
`dlopen(libaudiohalvendorextn.so) + registerInterface()`。三条干净路都封死：

- `wrap.<service>` —— KernelSU 的 init 没这个 patch
- 独立进程注册 —— binder 服务跨域不可见
- bind wrapper 覆盖 `/system/bin/audioserver` —— init 在根 mount namespace 看不到 shell 挂的东西

**直接改系统该怎么做**：

A. **编译一份带加载器的 `audioserver`**（最干净）
   RisingOS 源码里 `frameworks/av/media/audioserver/main_audioserver.cpp`，
   把 AOSP 上游 `AudioHalVendorExtension` 的 `registerInterface` 加载块加回去（上游是有的，
   RisingOS 从某个版本起删了），编出来放进 `system.img`。这样进程域、init 生命周期、HAL 联动全部正确。

B. **给现有二进制打补丁**（不必重编）
   在 `audioserver` 的 `main` 早期插入一段 `dlopen`+`dlsym`+`call`。
   需要：找到合适的代码洞（cave）、写 arm64 桩、重算 ELF、保证不破坏 CFI。
   `libaudiohalvendorextn.so` 的两个依赖库同时放进 `system_ext.img`。

C. 至少把 shim 的加载做成 **`u:r:audioserver:s0` 域能做的事**：
   给 `audioserver` 加一条 `allow audioserver system_lib_file (file (read map execute))` +
   让 init 用 `LD_PRELOAD`（但 init 不支持 `wrap.`，所以还是要改 rc 或改二进制）。

---

#### 2. `/system_ext` 靠 overlayfs 叠加，启动变慢且占 /data

**现状**：IMS 那套（4 APK + 22 native .so + 46 framework jar + 15 xml，约 10 MB）
全部放在 `/data/adb/modules/warsaw_ims/files/`，`post-fs-data.sh` 每次开机：

```
cp -a files/{lib64,framework,permissions,priv-app}/.  →  /data/system/warsaw_ims_ovl/*/up/
chcon -R ...
mount -t overlay ...
mount --bind ...
```

**后果**：

- 每次开机都要在 `/data` 上重新拷 10 MB、重新打 SELinux 标签（`chcon -R` 很慢）
- overlayfs 的 upperdir 在 `/data`（f2fs），比 erofs 慢
- PMS 每次开机重新扫描 `/system_ext/priv-app` 下 4 个 APK（`coreApp` + `persistent`，扫描不便宜）
- `/data/system/warsaw_ims_ovl` 常驻占约 10 MB
- **只能「新增」不能「替换」** —— overlayfs 覆盖 lower 已存在的同名文件会产生坏 inode
  （`-?????????` + `stat: No such file`，见 [`dead-ends.md`](dead-ends.md) §17）

**为什么妥协**：`system_ext` 是 erofs 只读，且**设备上 752 MB 100% 已用**，一个字节都塞不下。

**直接改系统该怎么做**：

A. **扩容 `system_ext.img`**（推荐）
   重打 `system_ext.img` 时给它多留空间（AVB `--partition_size` 放大），
   把 IMS 那套直接放进去。这样：
   - SELinux 标签是分区原生标签（`plat_file_contexts` 已经声明好了）
   - PMS 扫描快
   - 不占 `/data`
   - 不需要 overlayfs

   注意：`system_ext` 属于「9 个允许刷的分区」之一，不破红线。

B. **清掉 system_ext 里的无用文件腾空间**
   当前 752 MB 打满，可以查哪些是 RisingOS 带但用不到的（如别的机型 overlay、无用 APK）。

C. 折中：把 IMS 那套放进 **`product.img`**（我们已经在重打它了，且有 1.13 GB），
   用 `PRODUCT_PACKAGES` 或直接往 `/product/priv-app/` 放，再在 `sepolicy` 里声明。
   比 overlayfs 干净得多，但要注意 `product` 的命名空间与 `system_ext` 不同（`product-clns-*`），
   IMS 的 native 库可能又会撞 `libbinder.so not found`（这正是当初放弃 `/product/lib64` 的原因，
   解决办法是放进 APK 的 `lib/arm64/` —— 但那样就得改 APK，不是改分区）。

---

#### 3. `verified boot` 链是半残的

**现状**：

| 分区 | 签名 |
|---|---|
| `vbmeta_system` | **自建密钥** `avbkey_new.pem`（公钥 sha1 `c6425aee…`）—— 原厂 chain 公钥 `2597c218…` 的私钥拿不到 |
| 顶层 `vbmeta.img` | **没刷**，保持原厂，靠 `allow_verification_error` 容忍 `ERROR_PUBLIC_KEY_REJECTED` |

**后果**：

- `vbmeta_system` 的 chain 校验在解锁机上是「告警可通过」，理论上不是可信链
- 一旦哪天需要回锁，这套 vbmeta 会直接让设备起不来
- `verifiedbootstate=green` 是 RisingOS 的 Play Integrity **伪装**（`ro.appcompat_override.ro.boot.verifiedbootstate`），
  不是真的验证通过

**为什么妥协**：AOSP `target/product/security/` 下 9 把私钥（platform / shared / media /
networkstack / testkey / sdk_sandbox / bluetooth / nfc / cts_uicc_2021）**无一匹配**原厂 chain 公钥。
NAS 全盘也无 `.pk8` / `.jks` / `.keystore`。**原厂私钥物理上不可得。**

**直接改系统该怎么做**：

这不完全是「妥协」，是**解锁机刷自编译 ROM 的固有代价**。可选方向：

A. 自己掌控整条链：既然 `vbmeta_system` 已经换了自己的 key，
   那干脆**顶层 `vbmeta.img` 也一起换**（用自己的 key 重签，chain 指向自己的公钥）。
   这样整条链内部自洽（虽然信任根不是 Google），`allow_verification_error` 也不需要了。
   —— 这是「用自建 key 建一条完整可信链」，比现在「半残 + 容忍」干净。

B. 放弃 AVB：`--flags 2`（`AVB_VBMETA_IMAGE_FLAGS_HASHTREE_DISABLED`）全线禁用。
   最省事，但完全没有完整性保护。

C. 保持现状（推荐，除非要回锁）。解锁机 + 「9 分区白名单」的约束下，现状风险可控。

---

### 严重度 ★★：功能正确性有损

#### 4. 音量修复是「功能换功能」，丢了 MIUI 的私有 audio 策略

**现状**：`post-fs-data.sh` 把 `/vendor` 的 AOSP 版本 bind 覆盖到 `/odm` 的 `_mi` 槽：

```sh
mount --bind /vendor/etc/audio_policy_engine_product_strategies.xml \
             /odm/etc/audio_policy_engine_product_strategies_mi.xml
mount --bind /vendor/etc/audio_policy_engine_stream_volumes.xml \
             /odm/etc/audio_policy_engine_stream_volumes_mi.xml
mount --bind /vendor/etc/audio_policy_engine_default_stream_volumes.xml \
             /odm/etc/audio_policy_engine_default_stream_volumes_mi.xml
```

**后果**：整体换成 AOSP 版本，等于**放弃了 MIUI 额外定义的内容**：

| 丢失项 | 影响 |
|---|---|
| 4 个私有 `AUDIO_USAGE_*`（`BLUETOOTH_SCO`、`NOTIFICATION_COMMUNICATION_{REQUEST,INSTANT,DELAYED}`） | 蓝牙 SCO 与「通信类通知」的策略归属从 MIUI 专用组退回 AOSP 默认组 |
| 18 个私有 `DEVICE_CATEGORY_*`（`USB` ×12、`USB_CE` ×2、`HEADSET_CE` ×2、`USB_SPATIALIZER_CE`、`HEADSET_SPATIALIZER_CE`） | USB 音频设备、CE 认证设备的**专属音量曲线丢失**，退回通用曲线 |

**为什么妥协**：这三个 XML 在 `/odm`（erofs 只读），且是**红线分区**（用户明确不许动 `odm`）。
而且 `aidl2legacy_AudioAttributes_audio_attributes_t` 一旦遇到非法枚举就**整份容器失败**，
没法「只删那 4 行」—— 实测删了 4 行的版本与 AOSP 版**字节级相同**，行为却不同（inode/标签差异），
没法稳定复现。

**直接改系统该怎么做**：

A. **重打 `odm.img`，把 XML 修对**（但 `odm` 是红线分区，需要用户重新授权）
   正确做法不是「换成 AOSP 版」，而是**删掉那 4 个 AOSP 不认的 usage 行 + 18 个非法 deviceCategory 块**，
   保留其余 MIUI 私有策略。这样：
   - `aidl2legacy` 转换能通过（不再有非法枚举）
   - MIUI 的其余策略全部保留
   - 曲线点也是 MIUI 的（不是 AOSP 的）

B. 若不动 `odm`：至少**用「修好的 MIUI 版」而不是「AOSP 版」**做 bind 源。
   把修好的 XML 放进 `product.img` 或模块 `files/`，bind 上去。
   这样保留 MIUI 策略，只去掉非法项。

> ⚠️ 这是当前**最该修的一项**：现在是「用降级换可用」，不是「修好」。

---

#### 5. AOD 靠三层 overlayfs 叠 `/product/overlay`

**现状**：

```
mi_ext 叠加（系统自带，只读）
  ↓
我们的 overlayfs（lowerdir=/product/overlay, upperdir=/data/system/warsaw_ims_ovl/po/up）
  ↓
bind 回 /product/overlay
```

**后果**：`/product/overlay` 实际是**三层叠加**，出问题时：

- `ls /product/overlay` 看到的是合并结果，排查困难
- 每次开机多一次 `mount -t overlay` + `mount --bind`
- 该路径的 SELinux 标签来自我们的 `chcon -R system_file`，不是分区原生

**为什么妥协**：`framework-res.apk` 在 `system.img` 里（erofs 只读），
改它的资源需要重打 `system.img`。而 KernelSU 的 magic mount 对 `/product` **完全无效**
（`/product` 是独立 erofs 挂载，不走 magic mount），只能自己叠 overlayfs。

**直接改系统该怎么做**：

A. **直接把 RRO 放进 `product.img` 的 `/product/overlay/`**
   我们已经在重打 `product.img` 了（挖孔屏就用了这个通道）。
   把 `WarsawAodOverlay.apk` 和 `WarsawCutoutOverlay.apk` 一起打进去，就不需要任何 overlayfs。
   —— 这也是挖孔屏的静态 RRO 本来该走的路，现在挖孔屏那次是打进 product.img 的（干净），
   但 AOD 那次是走 overlayfs 的（不干净）。**统一成前者。**

B. 更彻底：直接改 `framework-res.apk` 的 `config_dozeComponent`。
   但 `framework-res.apk` 用 AOSP `platform` key 签，重签会破坏链，且要重打 `system.img`（1 GB+）。
   —— 代价大于收益，**RRO 是正确选择**，只是要放进 product.img 而不是 overlayfs。

---

#### 6. 相机 `va_aosp.support` 是纯内存态，重启失效

**现状**：`residualprop ro.vendor.qti.va_aosp.support 1` 只是改内存里的 property，
`/data/property/persistent_properties` 里没有它（`grep va_aosp` 零命中）。
`camfix` 脚本负责每次开机重设，但**未经真机重启验证**。

**后果**：重启后如果 `camfix` 没跑起来，相机立刻回到 0 设备。
而 `ro.` 属性物理上无法持久化（Android 的 `ro.` 在 property service 初始化时从 `build.prop` 读，之后只读）。

**为什么妥协**：`build.prop` 在 `system.img` / `vendor.img` 里（只读），改不了。

**直接改系统该怎么做**：

A. **改 `vendor/build.prop` 或 `system_ext/build.prop`** —— 但 `vendor` 是红线分区
B. **改 `product/build.prop`** —— 我们在重打 `product.img`，可以往 `/product/etc/build.prop` 加
   （需要确认 `ro.vendor.qti.va_aosp.support` 的 property context 允许从 product 设置）
C. **改 `system.img` 的 `/system/build.prop`** —— 要重打 1 GB+ 的 system.img

> 但即使做了 A/B/C，这也只是把「重启失效」变成「重启保持」，
> 本质仍是「靠一个属性骗 HAL 走 AOSP 路径」，不是真正修好相机的 `warsaw.xml` 逻辑表缺失。
> 见 [`camera.md`](camera.md)。

---

#### 7. 锁屏 device entry 图标方向 —— 未解决，且 KSU 层无解

**现状**：完全回滚，图标仍是原样（「锁」看起来上下颠倒，指纹亦然）。

**为什么妥协**：反汇编证明 `DeviceEntryIconView.setupIconStates()` 在 LOCK 态读 `ic_lock`，
但把 `ic_lock` 换成纯绿三角后**锁定态绿色像素 = 0**。8 个候选资源 + 13 条 IDMAP 全中 + priority 9999
+ reboot，全部无效。而预装在 `/product/overlay` 的 plumpy 图标包**确实能改变这个图标**（描边→实心）。

⇒ 推断它在运行期拿了**另一份 `Resources` 实例**。要确认必须**注入 SystemUI 进程**
dump 实际 `Drawable` 类名 —— shell 层做不到，`LD_PRELOAD` 注入 SystemUI 又涉及 zygote fork。

**直接改系统该怎么做**：

A. **改 `SystemUIGoogle.apk` 里的资源**（重打 `system_ext.img`）
   直接替换 `res/drawable/ic_lock.xml` 为正确方向，不依赖 RRO。
   —— 如果真因是「另一份 Resources」，改 APK 内资源一定生效（因为是同一个 Resources）。

B. **改 SystemUI 源码**（需要编译）
   如果方向问题在代码里（比如某个 `graphicsLayer` 的 `scaleY`），改源码重编 SystemUI。

C. 先做诊断：`LD_PRELOAD` 一个 hook 到 SystemUI，在 `Resources.getDrawable` 里打印
   `resourceId → Drawable 类名`。这需要 zygote 注入，比 shim 复杂，但能一次性定位。

---

### 严重度 ★：遗留垃圾 / 未验证项

#### 8. `persist.vendor.camera.logstate` 等调试属性没清

调试 camx 日志时设的，留在 `persistent_properties` 里：

```
persist.vendor.camera.logstate = 2147483647
persist.vendor.camlog.logswitch / logmask / ... = 2147483647
```

**后果**：camx 每次开机开满日志，额外开销（日志量 47 → 99 条，`CORE_CFG` 0 → 60 条）。

**直接改系统该怎么做**：`resetprop --delete` 清掉即可（不需要改镜像）。

#### 9. 电量开销：两个 3~15 秒轮询的守护脚本

| 脚本 | 周期 | 动作 |
|---|---|---|
| `audio_keepalive.sh` | 15 s | `service list \| grep IHalAdapterVendorExtension` |
| `fod_keepalive.sh` | 3 s | `service call ...ITouchFeature 1 i32 0 i32 10`（getMode） |

**后果**：常驻两个 shell 进程 + 定期 binder 调用。`fod_keepalive` 3 s 一次偏频繁。

**为什么妥协**：没有更省的方式在「用户态」保证这两件事。
真正干净的做法都在镜像层（改 `audioserver` / 改 touch HAL 默认值）。

**直接改系统该怎么做**：

- FOD：把 `Touch_Fod_Enable` 的默认值写进 `vendor` 的 touch 驱动初始化，或改 `vendor.xiaomi.hw.touchfeature` 的默认 mode
- 音频：见第 1 项

#### 10. 未验证 / 未测试的功能

| 项 | 状态 |
|---|---|
| 快充 | 未实测 |
| VoWiFi | 未测（只测了 VoLTE） |
| 长短信 / 彩信 / RCS | 未测（只测了 7 组普通短信） |
| DT2W 双击唤醒 | 用户说「都可以」，未做回归判据 |
| `camfix` 脚本重启后是否生效 | **未验证** |
| GEX/HDR 花屏机制 | 未验证（只知关总开关可恢复） |

#### 11. 模块与 KernelSU 强绑定

`ksud sepolicy apply` 用的是 magiskpolicy 语法，`/data/adb/ksu/bin/resetprop` 是 KSU 路径。
换成 Magisk 或完全 rootless 就跑不了。

**直接改系统该怎么做**：把 sepolicy 改 `*.cil` 放进分区的 `etc/selinux/`，
把属性写进 `build.prop`，把 shim 编进 `audioserver` —— 全部镜像化后就不需要 root 框架了。

---

## 二、改造顺序建议

按「**收益 / 风险**」排序，先做低风险高收益的：

| 顺序 | 项目 | 收益 | 风险 | 涉及分区 |
|---|---|---|---|---|
| 1 | 修好的 MIUI audio XML 替代 AOSP 版（第 4 项 B） | 恢复蓝牙 SCO / USB 曲线 | 低（只换 bind 源） | 无（模块 files/） |
| 2 | RRO 全部搬进 `product.img`（第 5 项 A） | 去掉三层 overlayfs | 低（已在重打 product） | `product` |
| 3 | `va_aosp.support` 写进 `product/build.prop`（第 6 项 B） | 相机重启保持 | 中（需验证 property context） | `product` |
| 4 | 清掉调试属性（第 8 项） | 去日志开销 | 无 | 无 |
| 5 | IMS 移植进 `system_ext.img` 扩容（第 2 项 A） | 去 overlayfs、启动变快 | 中（要扩容 + 重签） | `system_ext` |
| 6 | 编译带加载器的 `audioserver`（第 1 项 A） | 正确的 SELinux 域 | 高（要编 AOSP 组件） | `system` |
| 7 | 修 `odm` 的 audio XML（第 4 项 A） | 真正修好而非降级 | 高（**红线分区，需重新授权**） | `odm` |
| 8 | 顶层 `vbmeta` 也换自建 key（第 3 项 A） | 链内部自洽 | 中 | `vbmeta` |
| 9 | 锁图标诊断注入（第 7 项 C） | 定位真因 | 中（需注入 SystemUI） | 无 |

> **第 7 项涉及 `odm`，属于用户明确划的红线分区。动手前必须重新拿授权。**

---

## 三、一句话总结

**当前所有修复都能工作，但有四项是「运行期补丁」而非「系统级修复」：
`audioserver` 域不对、`system_ext` 靠 overlayfs、音量丢了 MIUI 私有策略、AOD 三层叠加。**

其中音量的「丢策略」是**功能正确性**问题（不是性能问题），优先级最高；
`audioserver` 的域问题是**安全模型**问题，代价最高（要编 AOSP 组件）。

其余是遗留垃圾或未验证项，按需清理。
