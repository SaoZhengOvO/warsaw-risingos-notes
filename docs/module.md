# KernelSU 模块 `warsaw_ims` —— 全部修复的落地载体

RisingOS 上的修复全部靠运行时叠加实现，**不改任何镜像**，因此可以随时用 `uninstall.sh` 回滚。
模块名沿用 `warsaw_ims`（最初只为 IMS 而建），现在承载四块互不相关的修复。

前置：KernelSU（SukiSU）已装、`adb root` 可用（`uid=0 context=u:r:ksu:s0`）。

---

## 一、目录结构

```
/data/adb/modules/warsaw_ims/
├── module.prop
├── post-fs-data.sh          # 4 个 overlayfs + 7 条 bind + 1 个 /product/overlay 叠加 (7,032 B)
├── service.sh               # 拉起两个 keepalive、循环注册 ImsService (2,346 B)
├── uninstall.sh             # 全量回滚 (989 B)
├── sepolicy.rule            # magiskpolicy 语法，8 条
├── audio_keepalive.sh       # 通话音频 watchdog (3,167 B)
├── fod_keepalive.sh         # 指纹 mode 10 常驻 (2,268 B)
└── files/
    ├── lib64/               # → /system_ext/lib64（IMS 56 个 jar 的 native 依赖 + 音频 2 库）
    ├── framework/           # → /system_ext/framework（46 个 IMS jar）
    ├── permissions/         # → /system_ext/etc/permissions（11 个 library xml + 4 个 privapp xml）
    ├── priv-app/            # → /system_ext/priv-app（ims / QtiTelephony / qcrilmsgtunnel / ImsDataChannelService）
    ├── audio/               # audio_module_config_primary.xml（module 名改 primary）
    ├── product_overlay/     # WarsawAodOverlay.apk（静态 RRO）
    └── libdshreg2.so        # 音频 vendor-extension 注册 shim
```

---

## 二、`post-fs-data.sh` 干的事（顺序不能改）

1. `rm -rf /data/system/warsaw_ims_ovl` 后重建 4 组 `up/work/mnt`。
2. `cp -a files/{lib64,framework,permissions,priv-app}/. → $B/<d>/up/`。
3. `chmod -R 755` + 文件 `644`，`chcon -R u:object_r:system_file:s0`；`lib64/up` 再单独 `system_lib_file`。
4. 4 个 `mount -t overlay`（lower = 对应 `/system_ext/*`，upper = 我们的目录）。
5. **把 `libSurfaceUtil_jni.so` 与 `libimsmedia_jni.so` 复制进 `priv-app/mnt/ims/lib/arm64/`** —— 这是让 `dlopen` 在 system 命名空间解析 `libbinder`/`libgui` 的唯一办法（塞 `/product/lib64` 会进 `product-clns-11`，报 `libbinder.so not found`）。
6. 4 个 `mount --bind` 到 `/system_ext/{lib64,framework,etc/permissions,priv-app}`。
7. 音频三件套 bind（见 [`audio.md`](audio.md)）。
8. **最后**把静态 RRO `WarsawAodOverlay.apk` 通过再叠一层 overlayfs 放进 `/product/overlay`（见 [`display.md`](display.md)）。

> ⚠️ **overlayfs 反模式**：直接 `cp` 进 upperdir 会产生坏 inode —— `ls` 能列出名字，但 `stat` 报 `No such file or directory`、`ls -la` 显示 `-?????????`。必须通过**已挂载的 overlay 路径**创建。本模块先 `cp` 再 mount，顺序正确，不受影响。

> ⚠️ **`service.sh` 第一行之后必须有 `MODDIR=${0%/*}`**。缺它会让所有 `[ -f "$MODDIR/..." ]` 恒假、整段静默跳过 —— 这是「指纹重启后失效」的真正原因，也是第一次音频固化失败的原因。

---

## 三、`service.sh`

等 `sys.boot_completed`，然后：

- 循环 `cmd phone ims set-ims-service -d -f {0,1,2} org.codeaurora.ims` 直到三条都返回 `true`。
  该命令**不落地持久存储**，所以每次开机都要重设。
- 轮询 `dumpsys activity service com.android.phone | grep mImsMmTelRegistrationState` 直到 `= 2`。
- `setsid audio_keepalive.sh &` 与 `setsid fod_keepalive.sh &`。

---

## 四、`sepolicy.rule`（8 条，magiskpolicy 语法）

**只认无括号语法**（`allow A B class perm`）。CIL 的 `(allow ...)` 会静默失败（`rc=0` 但无 `NormalPerm(...)` 回显）。

```
allow platform_app_36 vendor_hal_telephony_service2 service_manager find
allow platform_app_36 vendor_hal_factory_aidlservice service_manager find
allow platform_app_36 vendor_radio_prop file { read getattr map open }
allow platform_app_36 vendor_cnd binder { call transfer }
allow rild platform_app_36 binder { call transfer }
allow vendor_cnd platform_app_36 binder { call transfer }
allow platform_app_36 rild binder { call transfer }
allow platform_app_36 vendor_cnd binder { call transfer }
```

**顺序陷阱**：只 apply 前三条（正向 find / 属性读）时 `mImsMmTelRegistrationState` 仍是 `0`；
必须补上 `rild` / `vendor_cnd` 与 `platform_app_36` 之间的**双向** binder 才变 `2`。

> 注：最后一行 `platform_app_36 vendor_cnd binder` 与第四行重复，是历史遗留（`apply` 幂等，无害）。

---

## 五、模块承载的四项修复

| 修复 | 落点 | 详见 |
|---|---|---|
| SIM 通话/短信（Qualcomm IMS 上层栈） | overlayfs + `sepolicy.rule` + `service.sh` | [`ims.md`](ims.md) |
| 通话无声（`IHalAdapterVendorExtension`） | `libdshreg2.so` + `audio_keepalive.sh` | [`audio.md`](audio.md) |
| 音量分级（引擎 XML 枚举非法） | `post-fs-data.sh` 三条 bind | [`audio.md`](audio.md) |
| FOD 采图（`Touch_Fod_Enable` mode 10） | `fod_keepalive.sh` | [`display.md`](display.md) |

静态 RRO 的 AOD 修复也走 `post-fs-data.sh`，但 RRO 是 APK 不是脚本，单独记在 [`display.md`](display.md)。

---

## 六、回滚

```bash
sh /data/adb/modules/warsaw_ims/uninstall.sh
```

依次：`pkill` 两个 keepalive → `umount -l /product/overlay` → 卸 4 个 `/system_ext` bind →
卸 `audio_module_config_primary.xml` 与 3 个 `_mi` engine bind →
`resetprop ro.audio.ihaladaptervendorextension_enabled 0` → `ctl.stop/start audioserver` →
`rm -rf /data/system/warsaw_ims_ovl`。

**注意**：`uninstall.sh` 不会卸载动态 RRO APK（`com.dsh.warsaw.udfpsize2` / `com.dsh.warsaw.aodstatic`），
因为它们装在 `/data/app`，与模块无关。需要手动：

```bash
cmd overlay disable com.dsh.warsaw.udfpsize2
pm uninstall com.dsh.warsaw.udfpsize2
```

静态的那份（`WarsawAodOverlay.apk`）由 `umount -l /product/overlay` 直接失效，无需 pm 操作。
