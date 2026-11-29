# SIM 卡：通话 / 短信 / VoLTE 修复（Qualcomm IMS 上层栈移植）

`warsaw` 上 RisingOS 的 SIM 卡能上网（数据通），但**打不了电话、收发不了短信**。
本文记录根因、完整移植清单、四个炸点，以及最终固化方案。

---

## 一、现象与定位过程

```
W Telephony: registerMmTelCapabilityCallback: registration failed, no ImsService available. Exception: code: 2
D Phone-0   : getImsRegistrationTechnology =-1
D Phone-1   : getImsRegistrationTechnology =-1
```

先排除了射频侧，全部正常：

| 项 | 值 |
|---|---|
| `gsm.sim.state` | `LOADED,LOADED`（双卡都在） |
| `gsm.operator.alpha` | `中国联通,中国移动` |
| `gsm.network.type` | `NR_SA,NR_SA` |
| `mVoiceRegState` / `mDataRegState` | 两个 slot 均 `0 (IN_SERVICE)` |
| `getRilVoiceRadioTechnology` | `20 (NR_SA)` |
| `availableServices` | `[VOICE, SMS, VIDEO]` |
| `mVopsSupport` | `1`（网络侧 VoPS 支持） |

`service list` 显示底层 HAL 全部已注册且 daemon 全在跑：
`vendor.qti.hardware.radio.ims.IImsRadio/{imsradio0,imsradio1}`、`IImsFactory`、`IImsCmService`、
`IUceService`、`IDataChannelService`、`IRTPService`，以及 `imsdaemon` / `ims_rtp_daemon` /
`ims-dataservice-daemon` / `vsimservice`。

**⇒ 缺的不是底层，是上层 `ImsService` 实现 APK。**

对照原厂 `system_ext`：有 `priv-app/ims/ims.apk`（914,699 B，`org.codeaurora.ims`）。遍历 RisingOS 的
`system_ext/{priv-app,app}`、`system/priv-app`、`product/priv-app` 全部 APK 找 `android.telephony.ims.ImsService`
声明 —— **零命中**。RisingOS 只留了 AOSP 框架层 `ims-common.jar` 和 `ImsServiceEntitlement`。

这是 AOSP 系 ROM 在 Qualcomm 设备上的经典缺口：**Qualcomm 的 IMS 实现不在 AOSP 里，必须从原厂搬。**

---

## 二、移植清单（全部来自原厂 `system_ext`）

### 2.1 APK（4 个）

| 文件 | 大小 | 说明 |
|---|---|---|
| `priv-app/ims/ims.apk` | 914,699 | `org.codeaurora.ims`，`sharedUserId=android.uid.qtiphone`、`coreApp`、`persistent`、`directBootAware` |
| `priv-app/QtiTelephony.apk` | 496,285 | 同 `android.uid.qtiphone` |
| `priv-app/qcrilmsgtunnel.apk` | 668,062 | 同 `android.uid.qtiphone` |
| `app/ImsDataChannelService` | 151,774 | 独立进程 |

> ⚠️ **`android.uid.qtiphone` 的三个 APK 必须同进同出。** 只装其中一两个会因为 `sharedUserId`
> 的签名/权限组不完整而装不上（`INSTALL_FAILED_...`）。

`imssettings.apk`（5,543,391 B）是设置界面，可选。

### 2.2 native 库

`libimsmedia_jni.so`（70,152）、`lib-imsvtextutils.so`（51,464）、`lib-imsvt.so`（407,400）、
`lib-imsvtutils.so`（52,200），另加它们的依赖链（共 22 个，约 3.68 MB）。

### 2.3 framework jar

46 个，约 6.4 MB，每个都带 `.fsv_meta`。含 `com.qualcomm.qti.imscmservice-V2.{0,1,2}-java.jar`、
`vendor.qti.ims.{callcapability,callinfo,configservice,connection,factory,rcsconfig,rcssip,rcsuce}*-java.jar`、
`vendor.qti.imsdatachannel.jar`、`vendor.qti.ImsVtService-java.jar` 等。

### 2.4 权限 XML

11 个 `library` 声明 + 4 个 `privapp-permissions`，含
`qti_telephony_utils.xml`、`qti_telephony_hidl_wrapper.xml`、`android.hardware.telephony.ims.xml` 等。

---

## 三、四个炸点与修法

### 炸点 1：`INSTALL_FAILED_MISSING_SHARED_LIBRARY: qti-telephony-utils`

补 library 声明 XML 即可。

### 炸点 2：`NoClassDefFoundError: RegistrantList`

**`<library>` 的 `dependency="qti-telephony-utils:qti-telephony-hidl-wrapper"` 属性被我重写 XML 时丢了。**
shared-library 的 classloader 是**兄弟关系**，必须靠 `dependency` 建链接，不能靠安装顺序。
补回该属性即解。

### 炸点 3：`NoClassDefFoundError: android.telephony.TelephonyBaseUtilsStub`

这是 MIUI 私有 framework 类，RisingOS 删掉了。**手工造桩 dex**：

`/tmp/stub/mkclass.py` 用 `struct.pack` 手写 `.class` 文件（major 52），只实现 `isMiuiRom()Z` 返回 `false`
（字节码 `03 ac`），然后：

```bash
d8 --min-api 37 --output merged <orig_classes.dex> Stub.class
```

直接把新类合并进现有 dex，**无需 javac / smali**。

4 处调用点的语义都是「只有 MIUI 才做某动作」，返回 `false` 是正确降级。

#### ★桩到底装在哪个文件里（2026-11-29 实测订正）

**不是 `ims.apk`，是 `qti-telephony-utils.jar`。**

```
/system_ext/framework/qti-telephony-utils.jar     原厂 49,490  →  设备 49,879  (+389 B)  ← 桩在这
/system_ext/framework/qti-telephony-common.jar    原厂 1,109,106 → 设备 1,109,106 (无变化)
/system_ext/priv-app/ims/ims.apk                  原厂 914,699  →  设备 914,699  (逐字节相同)
```

三份 `ims.apk`（stock / 模块内 / 设备上）sha256 全是 `14b9fa06004e5431…`，`class_defs` 都是 **540**。

桩的实际形态（`dexdump -d`，`classes.dex` 49,504 B）：

```
Class descriptor : 'Landroid/telephony/TelephonyBaseUtilsStub;'
Access flags     : 0x0001 (PUBLIC)
Superclass       : 'Ljava/lang/Object;'
Direct methods:
  #0  isMiuiRom  ()Z  PUBLIC STATIC
      002df8: 1200  |0000: const/4 v0, #int 0
      002e0a: 0f00  |0001: return v0
source_file_idx : -1 (unknown)
DEX version 039
```

备份：`module/payload/qti-telephony-utils.patched.jar`（49,879 B，sha256 `c148e220f1a64a79…`）
重建说明：`module/payload/STUB-CLASS-REBUILD.md`

### 炸点 4：`UnsatisfiedLinkError: libbinder.so not found in namespace product-clns-11`

把 `libSurfaceUtil_jni.so` 和 `libimsmedia_jni.so` 塞进 `/product/lib64` 会进 `product-clns-11` 命名空间，
那里看不到 `libbinder`。

**正解：放进 `/system_ext/priv-app/ims/lib/arm64/`** —— 走 APK 的 `nativeLibraryDir`，落 system 命名空间。

> 改 `ld.config.txt` 与 `public.libraries.txt` 都无效，clns 白名单不认。

---

## 四、SELinux

`ksud sepolicy apply` **只认 magiskpolicy 语法**（无括号）。用 CIL 的 `(allow ...)` 会静默失败：
`rc=0`，但输出里没有 `NormalPerm(...)` 回显，规则实际没进去。

所需 8 条见 [`module.md`](module.md#四sepolicyrule8-条magiskpolicy-语法)。

**顺序陷阱**：只 apply 前三条（`vendor_hal_telephony_service2` / `vendor_hal_factory_aidlservice` 的
`find`，以及 `vendor_radio_prop` 的读）时，`mImsMmTelRegistrationState` 仍是 `0`；
必须补上 `rild` / `vendor_cnd` 与 `platform_app_36` 之间的**双向 binder** 才变 `2`。

---

## 五、`cmd phone ims set-ims-service`

```
cmd phone ims set-ims-service -d -f {0,1,2} org.codeaurora.ims
cmd phone ims get-ims-service -d
```

**该命令不落地持久存储** —— 每次开机都要重跑一遍，所以放在 `service.sh` 的循环里。

---

## 六、验收

```
dumpsys activity service com.android.phone | grep mImsMmTelRegistrationState
  → mImsMmTelRegistrationState = 2

mMmTelCapabilities = [Voice: true, Video: true, UT: false, SMS: true]
```

真机实测：VoLTE `ACTIVE` + HD 图标 + `networkType:13`，来电 UI（`InCallActivity`）不崩。

---

## 七、短信：7 组实测，唯一失败与设备无关

| 发送方 | 目标 | 结果 |
|---|---|---|
| CMCC | 10086 | `mSendSmsResult=1` |
| CMCC | 10010 | `mSendSmsResult=1` |
| CMCC | 真实移动号 | `mSendSmsResult=1` |
| CMCC | 1069000012345 | `mSendSmsResult=1` |
| CU | 10010 | `mSendSmsResult=1` |
| CU | 真实移动号 | `mSendSmsResult=1` |
| **CU** | **10086** | **`mSendSmsResult=2`，`reason=16`，`networkErrorCode=21`** |

`networkErrorCode=21` = 3GPP *Short message transfer rejected*，属**联通不向移动特服号转发**，
不是设备问题。

> 早期「两张卡全失败」是会话绑定残留造成的假象：Messaging 会话会把 `subId` 绑死。
> 改 `settings put global multi_sim_sms` 后必须 `kill -9 $(pidof com.android.phone)` 再等 24 s。

---

## 八、已废弃的结论（勿重复排查）

- `mSupportedByImsService=false` 是 `TelephonyDebugService` 的**陈旧缓存字段**，不能作为判据。
- 改 `carrier config` 覆盖 XML 关掉 `imssms.sms_over_ims_supported_bool`：无效，已复原（`grep -c sms_over_ims` = 0）。
- `ro.vendor.qti.va_aosp.support`（相机路径）与 IMS 无关。
