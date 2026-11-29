// libdshreg2.so -- register android.media.audio.IHalAdapterVendorExtension/default
// from inside the audioserver process, then flip the property that makes
// libaudiohal@aidl.so look for it.
//
// Why: stock audioserver (357,376 B) dlopen()s libaudiohalvendorextn.so,
// dlsym()s registerInterface() and calls it.  RisingOS audioserver (3,120,800 B)
// dropped that block; meanwhile /system/lib64/libaudiohal@aidl.so @0x14995c only
// does AServiceManager_waitForService() when
//   ro.audio.ihaladaptervendorextension_enabled == 1
// (property_get_bool default false => it does not even wait).
// Nobody registers => DeviceHalAidl::parseAndSetVendorParameters() silently drops
// vsid/call_state => ModulePrimary::onSetTelephonyParameters never runs =>
// PAL_STREAM_VOICE_UI is never loaded => calls are silent.
//
// ORDER MATTERS: register first, set the property second.  If the property is 1
// while the service does not exist yet, audioserver aborts on startup
// ("could not be found trying to start it as a lazy AIDL service") and
// AudioService.onAudioServerDied fires every 500 ms.
//
// Build (host needs only binutils, no gcc/clang/NDK):
//   aarch64-linux-gnu-as -o reg2.o libdshreg2.S
//   aarch64-linux-gnu-ld -shared -o libdshreg2.so reg2.o
//
// dynsym: 3 UND (dlopen, dlsym, __system_property_set) + 1 GLOBAL (dsh_reg_init).
// No NEEDED entries -- the symbols resolve from the host process (bionic+libdl).

    .section .init_array, "aw"
    .align 3
    .xword  dsh_reg_init

    .text
    .globl  dsh_reg_init
    .type   dsh_reg_init, %function
dsh_reg_init:
    stp     x29, x30, [sp, #-16]!
    mov     x29, sp
    stp     x19, x20, [sp, #-16]!

    adr     x0, libname
    mov     w1, #2                      // RTLD_NOW
    bl      dlopen
    cbz     x0, L_fail_dlopen
    mov     x19, x0

    mov     x0, x19
    adr     x1, symname
    bl      dlsym
    cbz     x0, L_fail_dlsym

    blr     x0                          // registerInterface()
    mov     x20, x0

    adr     x0, propname                // property AFTER registration
    adr     x1, propval
    bl      __system_property_set

    mov     x0, #2                      // stderr
    adr     x1, msg_ok
    mov     x2, #26
    mov     x8, #64                     // write
    svc     #0

    mov     x0, x20
    ldp     x19, x20, [sp], #16
    ldp     x29, x30, [sp], #16
    ret

L_fail_dlopen:
    mov     x0, #2
    adr     x1, msg_dlopen
    mov     x2, #28
    mov     x8, #64
    svc     #0
    mov     x0, #0
    ldp     x19, x20, [sp], #16
    ldp     x29, x30, [sp], #16
    ret

L_fail_dlsym:
    mov     x0, #2
    adr     x1, msg_dlsym
    mov     x2, #26
    mov     x8, #64
    svc     #0
    mov     x0, #0
    ldp     x19, x20, [sp], #16
    ldp     x29, x30, [sp], #16
    ret
    .size dsh_reg_init, .-dsh_reg_init

// strings live inside .text (the original build did the same: no .rodata section)
    .text
libname:    .asciz "libaudiohalvendorextn.so"
symname:    .asciz "registerInterface"
propname:   .asciz "ro.audio.ihaladaptervendorextension_enabled"
propval:    .asciz "1"
msg_ok:     .ascii "DSHREG2: registered + prop=1\n"
msg_dlopen: .ascii "DSHREG2: dlopen FAILED!!!\n"
msg_dlsym:  .ascii "DSHREG2: dlsym FAILED!!!!\n"
