# `libdshreg2.so` —— 通话音频的 vendor-extension 注册 shim

## 它解决什么

`android.media.audio.IHalAdapterVendorExtension/default` 这个服务负责把
`vsid` / `call_state` 封装成 `VendorParameter` 透传给 `audiohalservice.qti`。
没有它，AHAL 永远停在 `IN_ACTIVE`，`PAL_STREAM_VOICE_UI` 不会起流 → **通话无声**。

RisingOS 把这个功能的实现切成两半，只留了一半：

| | 原厂 HyperOS | RisingOS |
|---|---|---|
| `audioserver` 主动 `dlopen` + `registerInterface()` | ✅（`0x1a07c`） | ❌（整段删除） |
| `libaudiohal@aidl.so` 侧 | — | 只在 `ro.audio.ihaladaptervendorextension_enabled == 1` 时 `waitForService()`（`0x14995c`），默认 false 连等都不等 |

两边都不做，服务就永远不存在。

## 它的行为

`.init_array` → `dsh_reg_init()`，严格按这个顺序：

1. `dlopen("libaudiohalvendorextn.so", RTLD_NOW)`
2. `dlsym(h, "registerInterface")`
3. `blr` 调用它 → 服务注册完成
4. **然后**才 `__system_property_set("ro.audio.ihaladaptervendorextension_enabled", "1")`

第 4 步必须在第 3 步之后：若属性先为 1 而服务还不存在，`audioserver` 启动时会立刻崩
（`servicemanager: could not be found trying to start it as a lazy AIDL service`），
`AudioService.onAudioServerDied` 每 500 ms 一条，`media.audio_policy` 完全消失。

失败时向 fd 2 打印 `DSHREG2: dlopen FAILED!!!` / `DSHREG2: dlsym FAILED!!!!`。

## 依赖

`dlopen` 加载的 `libaudiohalvendorextn.so` 自身 NEEDED `qti-audio-types-aidl-V1-ndk.so`。
后者原本只在 `/vendor/lib64`，而 `audioserver` 的 default namespace 搜不到 vendor 路径，会报：

```
dlopen failed: library "qti-audio-types-aidl-V1-ndk.so" not found:
needed by /system_ext/lib64/libaudiohalvendorextn.so in namespace (default)
```

⇒ 两个库都要放进 `/system_ext/lib64`（走模块的 overlayfs，标签 `system_lib_file`）。

## 构建

宿主只需要 binutils，**不需要** gcc / clang / NDK：

```bash
aarch64-linux-gnu-as -o reg2.o libdshreg2.S
aarch64-linux-gnu-ld -shared -o libdshreg2.so reg2.o
```

- 无 NEEDED 段（`dlopen` / `dlsym` / `__system_property_set` 从宿主进程 bionic+libdl 解析）
- `dynsym` 只有 3 个 UND + 1 个 GLOBAL（`dsh_reg_init`）
- 字符串放在 `.text` 里（与原构建一致，避免多一个 `.rodata` 段）

## 两个版本的 sha256

| 文件 | 大小 | sha256 |
|---|---|---|
| `libdshreg2.device.so`（**设备上正在跑的**） | 67,712 B | `60ca4f3aae100161a21e03256d1cf7f810637d4e4e64a76347212156b78bd59d` |
| 由本仓库 `.S` 重建 | 67,688 B | 由构建产生（指令序列与设备版逐条一致，仅对齐填充差异） |

用 `.device.so` 可以直接部署；用 `.S` 可以从零复现一份行为等价的。

## 怎么用

由 `audio_keepalive.sh` 通过 `LD_PRELOAD` 注入 `audioserver`：

```bash
setprop ctl.stop audioserver; sleep 3
/data/adb/ksu/bin/resetprop ro.audio.ihaladaptervendorextension_enabled 1
setsid env LD_PRELOAD=/data/adb/modules/warsaw_ims/files/libdshreg2.so \
  /system/bin/audioserver < /dev/null >> /data/local/tmp/as_module.log 2>&1 &
```

`init` 不会重启已被 `stop` 的服务，所以这里能稳定接管。

> ⚠️ 这样拉起的 `audioserver` 跑在 `u:r:ksu:s0`（root）域，不是 `u:r:audioserver:s0`。
> 功能正常、零 avc，但权限模型与正式 audioserver 不同。

## 为什么不能更干净

三条路都试过、全部走不通（详见 [`docs/dead-ends.md`](../../docs/dead-ends.md)）：

1. `wrap.<service>` 属性 —— KernelSU 的 init 没有这个 Magisk patch（`strings init | grep -c "^wrap\."` = 0）
2. 独立 helper 进程注册 —— binder 服务跨 SELinux 域不可见，`audioserver` 的 `waitForService` 取不到
3. bind 一个 wrapper 覆盖 `/system/bin/audioserver` —— init 在根 mount namespace，看不到 shell 后挂的
   overlay/bind，`execv` 直接 `ENOENT`/127（`setenforce 0` 也一样）

## 验证

```bash
service list | grep IHalAdapterVendorExtension
# 89  android.media.audio.IHalAdapterVendorExtension/default: [...]

getprop ro.audio.ihaladaptervendorextension_enabled     # 1
cat /data/local/tmp/as_module.log | grep DSHREG2        # registered + prop=1
logcat | grep -c "foundPos"                             # >0，parseVendorParameterIds 被真实调用
```

通话中应能看到：

```
ResourceManager: handleConcurrentStreamSwitch: 6317: load/start stream type 17 (PAL_STREAM_VOICE_UI)
```
