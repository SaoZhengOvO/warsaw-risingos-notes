# 显示相关：挖孔屏 / AOD / 指纹图标 / 锁图标

本文记录 `warsaw` 上 RisingOS 的四项显示问题：居中挖孔屏适配、AOD（息屏显示）缺失、
UDFPS 指纹图标尺寸错乱，以及**仍未解决**的锁屏「锁」图标方向问题。

---

## 一、居中挖孔屏（已修复）

### 1. 权威数据来源

不要去猜 `config_mainBuiltInDisplayCutout` 的值 —— 原厂 ROM 里就有：
`/product/overlay/DevicesAndroidOverlay.apk`
（`package=com.miui.systemui.overlay.devices.android`、`priority=1000`、`targetPackage=android`、`isStatic=true`）：

```xml
config_mainBuiltInDisplayCutout = "M 0,0 H -35 V 152 H 35 V 0 H 0 Z"
status_bar_height_default   = 152.000000px
status_bar_height_portrait  = 152.000000px
rounded_corner_radius*      = 158px
config_mainDisplayShape     = "M20 0h1040s20 0 20 20v2360s0 20 -20 20h-1040s-20 0 -20 -20v-2360s0 -20 20 -20"
```

**注意该 path 没有 `@dp` 后缀** —— 坐标相对顶部中央，单位是物理像素，孔宽 70 px、深 152 px。

AOSP 源码规则（`DisplayCutout.pathAndDisplayCutoutFromSpec`）：
`String spec = rectSpec != null ? rectSpec : pathSpec;` —— **优先用 RectApproximation**。
`parse()` 里 `int dpIndex = originalSpec.lastIndexOf(DP_MARKER); mInDp = (dpIndex != -1);` —— **`@dp` 可选**。

### 2. 三条必要资源

```xml
config_mainBuiltInDisplayCutout            = "M 0,0 H -35 V 152 H 35 V 0 H 0 Z"
config_mainBuiltInDisplayCutoutRectApproximation = 同上（引用同一字符串）
config_fillMainBuiltInDisplayCutout        = false    ← 不要 mask/hide，否则出现黑刘海
```

`status_bar_height_portrait` 由 cutout 的 boundingRect 决定（152 px）。

### 3. 为什么用静态 RRO 打进 `product.img`

`framework-res.apk` 用 **AOSP `platform` 密钥**签（signer SHA-256 `c8a2e9bc…`，DN `EMAILADDRESS=android@android.com, CN=Android…`），
所以自签 RRO 会报 `Overlay ... and target android signed with different certificates`。

用 AOSP 官方 `platform.pk8` 签（`https://android.googlesource.com/platform/build/+/refs/heads/main/target/product/security/platform.pk8?format=TEXT`，
1,216 B，`openssl pkcs8 -inform DER -nocrypt` 转 PEM，公钥 sha256 `316fe4fa…` 与证书匹配）就能通过 PMS 校验。

两条路都验证过：

- **非静态 RRO**（`android:isStatic="false"`）：`adb install` → `Success` → `cmd overlay enable` → 立即生效，重启保持，可随时 `disable` 撤销。
- **静态 RRO**（`isStatic="true"`, `priority=1000`）打进 `/product/overlay/`：厂商静态 overlay 用 MIUI 证书、`framework-res` 用 platform 证书，说明静态由 PMS 扫描 `/product/overlay` 特权处理，**不校验同证书**。

### 4. erofs 重打包三条铁律（血泪）

1. **绝不能同时用 `--mount-point=/product` 和 `--file-contexts`。**
   两者共存会让 `file-contexts` 整体失效（只剩兜底那条），且 `root_nid` 从 41 变 38。
2. **绝不能把 `--file-contexts` 写成 `'/.* system_u:object_r:unlabeled_t:s0'`。**
   原镜像存的是 13 种/14 次真实标签。抹成 `unlabeled_t` → init `exit_group(127)` →
   `Kernel panic - not syncing: Attempted to kill init! exitcode=0x00007f00`（1.78 s，早于任何用户态）
   → watchdog bite → bootloop。
3. **绝不能加 `--all-root`。** 它会把 `./bin` 及其 6 个成员（`scp`/`sftp`/`ssh`/`ssh-keygen`/`sshd`/`start-ssh`）
   的 gid 从 **2000 压成 0**。正确做法：`chown -R 0:0` 然后单独把这 7 个改回 `0:2000`。

最终可用的命令（**没有 `--mount-point`**）：

```bash
sudo mkfs.erofs -zlz4hc,level=9 -b4096 -C16384 \
  --file-contexts=/tmp/fc_prod2.txt -T 1764180000 --mkfs-time \
  -U 74519a27-367d-400b-bcf4-c48e82255880 \
  work_product/product_final.img work_product/root
```

`/tmp/fc_prod2.txt` = 16 条规则，来源是设备 `/system/etc/selinux/plat_file_contexts` 第 442–456 / 488 行。

### 5. 判断 erofs 里的 SELinux 标签只能用原始字节

宿主 Fedora 上 `getfattr` / `os.getxattr` 读挂载点**永远返回 `unlabeled_t`**（SELinux LSM 按宿主策略重算），
permissive 下也一样。`fsck.erofs --extract` 同样丢 xattr；`dump.erofs` 没有 `--xattrs`。

必须用 python 逐块正则 `u:object_r:[a-z0-9_]+:s0` 扫镜像字节。共享 xattr 区在 **offset 1152**
（`xattr_blkaddr=0`），表头 `0e 00 ff ff | 40 00 00 00`（后 4 字节是共享区长度，不是条目数）。

### 6. AVB 打包

```bash
--do_not_generate_fec            # 宿主无 fec 二进制，否则 FileNotFoundError
--salt c2b6ee714f230a024b6396d75af2d725df08b4edcd2441cf12c20cf5ec7ff417
--hash_algorithm sha1 --algorithm NONE --key_size 4096
--padding_size 4096              # vbmeta_system 必须，否则 3,584 B（原版 4,096 B）
```

### 7. 换 chain 公钥本身绝对无害（重要）

`vbmeta_system` 的 chain 公钥原为 `2597c218aae470a130f61162feaae70afd97f011`（RSA-4096），
**拿不到对应私钥**（AOSP `target/product/security/` 下 9 把私钥无一匹配）。

改用自建 `avbkey_new.pem`（公钥 sha1 `c6425aee233f8ec588b30eaa6f74a6c6a904f309`）后：
单刷 `vbmeta_system` → **35 s 正常启动**。顶层 `vbmeta.img` **完全不必刷** ——
`allow_verification_error` 容忍 `ERROR_PUBLIC_KEY_REJECTED`（`libavb/avb_slot_verify.c:858-872` 证实属「可继续」）。

### 8. 交付物与验收

| 文件 | 大小 | sha256 |
|---|---|---|
| `product.img` | 1,133,105,152 | `f3ff89eb1c747902ba4ed5d3f4786afa563f2938ea3a17724cebb88a276e245c` |
| `vbmeta_system.img` | 4,096 | `993381a3c72f6f8dffd60c3c0c06a4ecb00022b855a06d4d46a2a76d0f38fc0b` |

六条验收全部达成：

```
cmd overlay lookup → cutout 串正确、status_bar_height_portrait = 152.0px、config_fillMainBuiltInDisplayCutout = false
dumpsys display    → cutoutSpec 正确、insets=Rect(0,152-0,0)、boundingRect Rect(605,0-675,152)
dumpsys window     → statusBars frame=[0,0][1280,152]、横屏 [152,0][0,72]
像素级             → OVERLAP: []，挖孔区纯黑比例 0%
目视               → 无黑色刘海
verifiedbootstate  → green，veritymode=enforcing
```

---

## 二、AOD（息屏显示）缺失（已修复）

### 1. 根因：`framework-res` 被上游改坏

| 资源 | RisingOS | 原厂 stock |
|---|---|---|
| `string/config_dozeComponent` | **`""` 空** | `com.miui.aod/com.miui.aod.doze.DozeService` |
| `bool/config_dozeAlwaysOnDisplayAvailable` | **false** | true |
| `bool/config_dozeAfterScreenOffByDefault` | **false** | true |
| `bool/config_dozeEnabled` | true | true |
| `bool/config_dozeSupportsAodWallpaper` | true | false |

`DreamManagerService.getDozeComponent()` 返回 `null` → `DozeService` 永不启动 → 熄屏纯黑。

**不需要移植 `com.miui.aod`** —— SystemUI 自带可用实现：
`com.android.systemui.doze.DozeService`（`SystemUIGoogle.apk` manifest line 1114，
`exported=true`、`permission=BIND_DREAM_SERVICE`、`singleUser=true`）。

### 2. 为什么动态 RRO 修不了

`cmd overlay enable` 后 `cmd overlay lookup android android:string/config_dozeComponent` 已返回新值，
但 `dumpsys dreams` 依然 `getDozeComponent()=null`，**重启后仍是 null**。

原因：`system_server` 在 `StartDreamManager` **之前**就缓存了 framework 资源，
动态 RRO 的 idmap 生效晚于 `DreamManagerService` 初始化。

⇒ **必须用静态 RRO，且必须在 PMS 扫描 `/product/overlay` 之前就位。**

### 3. KernelSU magic mount 对 `/product` 无效

`$MODDIR/system/product/overlay/` 与 `$MODDIR/product/overlay/` **两条路都试过，重启两次都不出现** ——
`/product` 是独立 erofs 挂载，不走 magic mount。

**可行路径**：`/product/overlay` 本身已是 overlayfs
（`lowerdir=/mnt/vendor/mi_ext/product/overlay/:/product/overlay`），
在 `post-fs-data` 阶段**再叠一层** overlayfs 并 bind 回去：

```sh
mount -t overlay overlay \
  -o "lowerdir=/product/overlay,upperdir=$B/po/up,workdir=$B/po/work" \
  "$B/po/mnt" && mount --bind "$B/po/mnt" /product/overlay
```

### 4. RRO 内容

```xml
<string name="config_dozeComponent" translatable="false">com.android.systemui/com.android.systemui.doze.DozeService</string>
<bool name="config_dozeAlwaysOnDisplayAvailable">true</bool>
<bool name="config_dozeAfterScreenOffByDefault">true</bool>
<bool name="config_dozeSupportsAodWallpaper">true</bool>
```

`package=com.dsh.warsaw.aodstatic`、`targetPackage=android`、`isStatic=true`、`priority=1000`。
APK 8,538 B，sha256 **`2c08c8065b7235d25357b602d513c90700a9b89532413b021622f5d56c85c690`**。

### 5. 验收

```
dumpsys dreams → getDozeComponent()=ComponentInfo{com.android.systemui/com.android.systemui.doze.DozeService}
                 mCurrentDream=DreamRecord{... isDozing=true, canDoze=true, dozeScreenState=2}
logcat         → DreamManagerService: Entering dreamland.
                 DreamService[DozeService]: UpdateDoze mDozeScreenState=2 mDozeScreenBrightness=0.0
                 KeyguardTransitionRepository: from=LOCKSCREEN, to=AOD (Sleep transition triggered)
熄屏截图       → 非黑像素 221,657 / 141,824 采样
```

### 6. 设置入口（本来就存在，只是 AOD 未开时是灰的）

`com.android.settings/.display.AmbientDisplayAlwaysOnActivity`
→ 设置 → 显示 → **屏幕常亮**（页内还有「显示锁屏壁纸」「双击唤醒」）。

---

## 三、UDFPS 指纹图标尺寸错乱（已修复）

### 1. 现象

锁屏指纹区显示一个**白色楔形/梯形**，压在 158 px 的深色圆上方，看起来像「图标被拉大只露出左上角」。

### 2. 根因

`SystemUIGoogle.apk` 的 `dimen/udfps_icon_size`（id `0x7f070e03`）值是 **float `6000`**（不是 6000dp）。

`com.android.systemui.biometrics.domain.interactor.UdfpsOverlayInteractor.<init>` 用
**`Resources.getFloat(0x7f070e03)`** 读取，得到 6000 px 的图标塞进 158 px 的圆 → 只露出左上角，形成楔形。

> 这是 AOSP/Google 上游的原始值，原厂 `MiuiSystemUI.apk` 也是 6000，不是 RisingOS 改坏的。

### 3. 类型必须保持 float（踩过坑）

```xml
<!-- 正确 -->
<item name="udfps_icon_size" type="dimen" format="float">158.0</item>

<!-- 错误：会让 SystemUI 无限崩溃 -->
<dimen name="udfps_icon_size">40dp</dimen>
```

写成 `40dp` 会让 arsc entry 变成 `TYPE_DIMENSION(0x5)`，`getFloat` 抛：

```
Resources$NotFoundException: Resource ID #0x7f070e03 type #0x5 is not valid
  at android.content.res.Resources.getFloat(Resources.java:1286)
  at com.android.systemui.biometrics.domain.interactor.UdfpsOverlayInteractor.<init>
```

→ `Process com.android.systemui has crashed too many times, killing! Reason: crashed quickly`

### 4. 产物与验收

`package=com.dsh.warsaw.udfpsize2`、`targetPackage=com.android.systemui`、`priority=999`、`isStatic=false`。
APK 8,538 B，sha256 **`ecbae8555c58867f89788e647331c60e4430d6af20024e5be046e6095dd1702c`**。

```
cmd overlay lookup com.android.systemui com.android.systemui:dimen/udfps_icon_size → 158.0
锁屏截图：圆 bbox 561,2003-718,2160（158×158 未变）
          图标 bbox 611,2040-669,2123，中心 (640.0, 2081.5) = 圆心
          wedge: False
重启后保持。
```

---

## 四、FOD 采图（已修复）

### 1. 两个闸门

1. **`locksettings get-disabled` = `true`**（没有屏幕锁 → 添加指纹直接跳到 `ChooseLockGeneric`）。
   修法：`locksettings set-pin 1234`。
2. **`Touch_Fod_Enable`（ITouchFeature mode 10）从未被打开。**

### 2. 内核态三条件

点按只有同时满足三条，goodix 驱动才调 `update_fod_press_status`（`goodix_ts_report_finger` @`0x1b14`）：

1. `[bl+1780] == 0`
2. `[bl+1056]` bit3（IC `touch_flag & 0x88888888`）
3. **`driver_get_touch_mode(0, 10) ∈ {1,2,3}`**

第 3 条就是 `Touch_Fod_Enable`。RisingOS 里没有任何东西会去打开它，所以需要 `fod_keepalive.sh` 每 3 s 重设一次。

### 3. mode 映射

`ITouchFeature` service call code **9 = `setModeValue(id, mode, value)`**、**1 = `getModeCurValue`**。
MIUI 只用 **mode 10（Touch_Fod_Enable）/ 16（FodIcon）/ 17（Nonui）**。

`/sys/devices/platform/goodix_ts.0/fod_enable`（`echo 0/1`）直接映射内核 mode 10。

### 4. 最大的方法论教训

前 8 小时全部空跑。`/proc/last_touch_events` 显示那段时间**零条真实 P/R 记录** —— 屏幕上根本没手指。

`sendevent /dev/input/event7` 注入的 ABS_MT 事件**永远不触发 goodix 驱动的 FOD 路径**（只进 InputReader）。

**没有 `/proc/last_touch_events` 的正样本，就不能判定链路故障。**

### 5. 验收

```
dumpsys fingerprint → {"id":0,"count":1,"accept":5,"reject":1,"acquire":18,"lockout":0}
/data/system/users/0/settings_fingerprint_5.xml 已生成
```

---

## 五、锁屏「锁」图标方向异常（**未解决**）

### 1. 现象

需要重新输入 PIN 时，锁屏指纹圆内显示的是「圆角方框 + 中心圆点 + **下方开口朝上的 U 形**」，
视觉上像一把**倒过来的锁**（锁体在上、锁梁在下）。

用户反馈（`m18063`）：**「其实连解锁后的指纹都是反的」** —— 说明不只是锁图标，整个 device entry 图标区都受影响。

### 2. 已排除（全部有实测依据）

| 候选 | 排除方式 |
|---|---|
| `com.android.theme.icon_pack.plumpy.systemui` 图标包 | `cmd overlay disable` 后形状不变（仅描边→实心） |
| `com.android.theme.icon_pack.plumpy.android` | 对 `ic_lock*` / finger / udfps 零覆盖 |
| SystemUI `drawable/ic_lock`（0x7f08080b） | 换成纯绿三角 `#FF00FF00`，IDMAP 正确、overlay 启用，**锁定态绿色像素 = 0** |
| SystemUI `drawable/ic_lock_aod`（0x7f08080e） | 同上，纯红方块零像素 |
| SystemUI `ic_lock_locked` / `ic_unlocked` / `ic_unlocked_aod` | 同上，全零像素 |
| `ic_device_lock` / `ic_device_lock_on` / `ic_lock_user` | 同上 |
| AVD 本体 `lock_to_unlock` / `unlocked_to_locked` / `lock_aod_to_ls` / `lock_ls_to_aod` / `unlocked_*` | 一次性全量替换（13 条 IDMAP 全中），仍无标记色 |
| framework-res `ic_lock*`（7 个） | 换标记后形状不变 |
| Compose `androidx.compose.material.icons.filled.LockKt` | 全库 `getLock()` **零调用点** |
| 自定义 `*LockDrawable` 类 | SystemUI 里**不存在** |
| `UdfpsFpIconDrawable` | `draw()` 只有 5 条指令、纯转发 `mUdfpsDrawable`，不自绘 |
| 显示旋转/翻转 | `mRotation=0`、`Rotation 0`、`cutout rotation={0} scale={1.0}` |
| `res/overlayable` 限制 | `SystemUIGoogle.apk` 无该文件 |
| 高优先级 dpi 变体 | `ic_lock` 在 arsc 里只有单一配置 |

### 3. 反汇编给出的矛盾

`DeviceEntryIconView.setupIconStates()`（`classes2.dex` 行 193053–193580）的 8 组 `addState`：

| 状态 | drawable |
|---|---|
| LOCK（`packageInstalled=false`） | `0x7f08080b ic_lock` |
| UNLOCK | `0x7f080a0d ic_unlocked` |
| FINGERPRINT（有 udfps 包） | `fingerprintDrawable`（自绘） |
| FINGERPRINT（无包） | `0x7f08079f ic_fingerprint` |
| LOCK（AOD 变体） | `0x7f08080e ic_lock_aod` |
| UNLOCK（AOD 变体） | `0x7f080a0e ic_unlocked_aod` |
| FINGERPRINT（AOD，有包） | `aodFpDrawable`（Lottie） |
| WILD_CARD | `0x7f0607bf color/transparent` |

**代码明确要读 `ic_lock`，RRO 也确实把它换成了绿块，屏幕却纹丝不动。**
且 `Instance` 里所有 ImageView 操作只有 `setAlpha` / `setImageDrawable` / `setScaleType(CENTER_CROP)`，
**无 `setRotation` / `setScaleX` / `setScaleY`**。

唯一的对照证据：**预装在 `/product/overlay` 的静态 overlay（plumpy）确实能改变这个图标**
（描边→实心），而 `/data/app` 里的动态 RRO 即使 `priority=9999` + `reboot` 也不生效。
—— 但把动态 RRO 做成静态投放又被 AOD 那条路验证过可行，此方向尚未跑完。

### 4. 下次继续的方向

1. 把标记 RRO 做成 `isStatic=true` 投放到 `/product/overlay`（复用 AOD 的 overlayfs 通道），验证静态是否生效。
2. 若静态也无效，说明 `DeviceEntryIconView` 拿到的是**另一份 `Resources` 实例**（例如 `createContextAsUser`
   或 `SystemUI` 的 overlay-context），需在进程内 dump 实际 `Drawable` 类名 —— 这要注入，shell 层做不到。
3. 也有可能是 AOSP 12+ 的**设计本身**（方框+圆点+下方半圆是 Material 的 `lock` 变体），非 bug。

### 5. 当前状态

**已完全回滚**，设备恢复原状。所有诊断 RRO（`lkp4` / `lockmark3` / `lkprobe` / `lockfix`）
已卸载，`lockscreen_hide_lock_icon` 已删除，plumpy 图标包已恢复启用。
