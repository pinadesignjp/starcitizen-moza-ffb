"""Read-only MOZA SDK probe: finds the flight base and reports what it supports.

Sends NO force-feedback commands. It only:
  1. loads MOZA_SDK.dll and connects to MOZA's DeviceService
  2. lists MOZA devices and opens the flight base
  3. reads the Main_CtrlFfbEnable parameter
  4. prints the FFB commands (603-610) with their argument counts

Run:
    py moza_probe.py
    py moza_probe.py --dll "C:\\path\\to\\MOZA_SDK\\x64-release\\bin\\MOZA_SDK.dll"
    py moza_probe.py --log            (also print the SDK's internal log)

Where the SDK is: every script takes --dll, and otherwise uses the MOZA_SDK_DLL environment
variable (setup.ps1 can set it). See README.md.
"""
import argparse
import ctypes as C
import os
import sys
import time

# Full path to MOZA_SDK.dll inside the MOZA SDK download (x64-release\bin). Set once with:
#   setx MOZA_SDK_DLL "C:\path\to\MOZA_SDK\x64-release\bin\MOZA_SDK.dll"
DEFAULT_DLL = os.environ.get("MOZA_SDK_DLL", "")

# ---- moza.h, translated. Everything in moza.h is #pragma pack(1). ----

ERRORS = {
    -1: "UNKNOWN", 0: "NO_ERROR", 1: "SERVICE_NOT_FOUND", 2: "SERVICE_VERSION_MISMATCH",
    3: "INVALID_ARGUMENT", 4: "NOT_INITIALIZED", 5: "ALREADY_INITIALIZED", 6: "BUFFER_TOO_SMALL",
    7: "DEVICE_NOT_FOUND", 8: "DEVICE_NOT_OPEN", 9: "INVALID_HANDLE", 10: "BUSY", 11: "TIMEOUT",
    12: "NOT_SUPPORTED", 13: "PARAMETER_READ_COMMAND_ERROR", 14: "PARAMETER_WRITE_COMMAND_ERROR",
    15: "INDEX_OUT_OF_BOUNDS", 16: "PENDING",
}
DC_AS = 2                 # MOZA_DC_AS: aircraft simulation devices
DT_AS_FLIGHTBASE = 1      # MOZA_DT_AS_FLIGHTBASE = 1 << 0
DS_NORMAL = 1
VT_INVALID, VT_NULL, VT_INT, VT_UINT, VT_DOUBLE, VT_BOOL, VT_STRING, VT_BINARY, VT_LIST = range(9)
LOG_LEVELS = {0: "DEBUG", 1: "INFO", 2: "WARNING", 3: "CRITICAL", 4: "FATAL"}

FFB_COMMANDS = [
    "MainCtrl_FfbNewEffect", "MainCtrl_FfbConstant", "MainCtrl_FfbRamp", "MainCtrl_FfbPeriodic",
    "MainCtrl_FfbCondition", "MainCtrl_FfbEnvelope", "MainCtrl_FfbEffectOperation", "MainCtrl_FfbControl",
]


class MozaValue(C.Structure):
    pass


class _Str(C.Structure):
    _pack_ = 1
    _fields_ = [("data", C.c_void_p), ("size", C.c_uint32)]


class _List(C.Structure):
    _pack_ = 1
    _fields_ = [("items", C.POINTER(MozaValue)), ("size", C.c_uint32)]


class _ValueData(C.Union):
    _pack_ = 1
    _fields_ = [("intValue", C.c_int64), ("uintValue", C.c_uint64), ("doubleValue", C.c_double),
                ("boolValue", C.c_uint8), ("stringValue", _Str), ("binaryValue", _Str),
                ("listValue", _List)]


MozaValue._pack_ = 1
MozaValue._fields_ = [("type", C.c_int), ("data", _ValueData)]


class DeviceInfo(C.Structure):
    _pack_ = 1
    _fields_ = [("id", C.c_uint32), ("name", C.c_char * 64), ("portName", C.c_char * 256),
                ("vendorId", C.c_uint16), ("productId", C.c_uint16), ("category", C.c_int),
                ("type", C.c_int), ("state", C.c_int), ("hidDeviceCount", C.c_uint8),
                ("reserved", C.c_void_p)]


class CommandInfo(C.Structure):
    _pack_ = 1
    _fields_ = [("id", C.c_int32), ("name", C.c_char * 64), ("requestArgumentsCount", C.c_uint8),
                ("responseArgumentsCount", C.c_uint8), ("reserved", C.c_void_p)]


class LogContext(C.Structure):
    _pack_ = 1
    _fields_ = [("level", C.c_int), ("message", C.c_void_p), ("messageSize", C.c_uint32),
                ("category", C.c_void_p), ("categorySize", C.c_uint32), ("reserved", C.c_size_t * 4)]


LOG_CALLBACK = C.CFUNCTYPE(None, C.POINTER(LogContext), C.c_void_p)

# Layout self-check against moza.h (packed sizes on 64-bit Windows).
assert C.sizeof(MozaValue) == 16, C.sizeof(MozaValue)
assert C.sizeof(DeviceInfo) == 349, C.sizeof(DeviceInfo)
assert C.sizeof(CommandInfo) == 78, C.sizeof(CommandInfo)


# ---- Quiet console + English SDK log ----

SDK_PHRASES = [  # longest first, so longer phrases win over their parts
    ("当前目录启动设备服务失败，尝试注册表查找", "starting device service from current folder failed, trying registry"),
    ("设备服务版本与SDK版本不同，仍尝试启动", "device service version differs from SDK version, starting anyway"),
    ("设备服务尚未就绪，将在启动等待窗口内持续尝试 ZMQ 连接", "device service not ready yet, retrying ZMQ connection"),
    ("检测到设备服务 ZMQ 注册表候选地址", "found device service ZMQ address"),
    ("无法读取设备服务版本，仍尝试启动", "can't read device service version, trying to start anyway"),
    ("初始化设备服务SDK，版本号", "initializing device service SDK, version"),
    ("设备服务进程未启动", "device service not running"),
    ("设备服务进程已启动", "device service already running"),
    ("设备服务SDK资源已关闭", "device service SDK resources released"),
    ("设备服务SDK初始化完毕", "device service SDK initialized"),
    ("正在加载设备服务指令库", "loading device service command libraries"),
    ("已启动ZMQ消息处理线程池", "ZMQ message thread pool started"),
    ("设备服务启动失败", "device service failed to start"),
    ("设备服务启动成功", "device service started"),
    ("未处理消息", "unhandled message"),
    ("指令回复", "command reply"),
    ("回复指令编号", "reply command id"),
    ("参数payload", "payload"),
    ("主客户端", "primary client"),
    ("从客户端", "secondary client"),
    ("加载成功", " loaded"),
    ("尝试启动", "start attempt"),
    ("指令库", "command library "),
    ("注册表", "registry"),
    ("当前exe", "current exe"),
    ("错误码", "error code"),
    ("来源", "source"),
    ("路径", "path"),
    ("设备服务版本", "device service version"),
    ("SDK版本", "SDK version"),
    ("版本号", "version"),
    ("版本", "version"),
]


def translate_sdk(text):
    for zh, en in SDK_PHRASES:
        text = text.replace(zh, en)
    return (text.replace("，", ", ").replace("：", ": ").replace("、", ", ")
            .replace("第1次", "#1 ").replace("第2次", "#2 ").replace("第3次", "#3 "))


def silence_native_console():
    """Stop the MOZA DLL from writing to this console; Python's own output keeps working.

    Call BEFORE load_sdk(). Python and the DLL share the console, so this gives Python a private
    copy of the console and points the shared stdout/stderr (and Windows' std handles) at NUL.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    saved_out, saved_err = os.dup(1), os.dup(2)
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    enc_out, enc_err = sys.stdout.encoding, sys.stderr.encoding
    sys.stdout = os.fdopen(saved_out, "w", buffering=1, encoding=enc_out, errors="replace")
    sys.stderr = os.fdopen(saved_err, "w", buffering=1, encoding=enc_err, errors="replace")
    if os.name == "nt":
        import msvcrt
        k32 = C.WinDLL("kernel32")
        nul = msvcrt.get_osfhandle(devnull)
        k32.SetStdHandle(C.c_uint32(-11 & 0xFFFFFFFF), C.c_void_p(nul))   # STD_OUTPUT_HANDLE
        k32.SetStdHandle(C.c_uint32(-12 & 0xFFFFFFFF), C.c_void_p(nul))   # STD_ERROR_HANDLE


_log_callback_ref = None   # keep the ctypes callback alive for the life of the process


def enable_english_log(sdk, min_level=0):
    """Route the SDK's internal log through Python, translated. Call before Moza_Initialize."""
    global _log_callback_ref

    def on_log(ctx, _user):
        c = ctx.contents
        if c.level < min_level:
            return
        msg = C.string_at(c.message, c.messageSize).decode("utf-8", "replace") if c.message else ""
        print(f"  [moza {LOG_LEVELS.get(c.level, c.level)}] {translate_sdk(msg)}", flush=True)

    _log_callback_ref = LOG_CALLBACK(on_log)
    sdk.Moza_SetLogCallback(_log_callback_ref, None)


def load_sdk(path):
    if path and os.path.isdir(path):      # accept the folder that holds the DLL, too
        path = os.path.join(path, "MOZA_SDK.dll")
    if not path:
        raise RuntimeError("Where is MOZA_SDK.dll? Set the MOZA_SDK_DLL environment variable (run setup.ps1, "
                           "or: setx MOZA_SDK_DLL \"C:\\...\\x64-release\\bin\\MOZA_SDK.dll\" and open a new "
                           "terminal), or pass --dll. See README.md.")
    if not os.path.exists(path):
        raise RuntimeError(f"MOZA_SDK.dll not found at: {path}\nCheck MOZA_SDK_DLL / --dll (README.md).")
    if hasattr(os, "add_dll_directory"):   # Windows: let the SDK find its sibling DLLs
        os.add_dll_directory(os.path.dirname(os.path.abspath(path)))
    try:
        sdk = C.CDLL(path)
    except OSError as e:
        raise RuntimeError(f"Couldn't load the MOZA SDK from {path} ({e}).\n"
                           "Use the 64-bit DLL from ...\\MOZA_SDK\\x64-release\\bin and keep the other files of "
                           "that folder next to it. See README.md.")
    H = C.c_void_p  # MOZA_DEVICE_HANDLE
    sigs = {
        "Moza_Initialize": (C.c_int, []),
        "Moza_Shutdown": (None, []),
        "Moza_GetSdkVersionString": (C.c_char_p, []),
        "Moza_SetLogCallback": (C.c_int, [LOG_CALLBACK, C.c_void_p]),
        "Moza_DeviceGetList": (C.c_int, [C.POINTER(DeviceInfo), C.POINTER(C.c_uint32)]),
        "Moza_DeviceOpen": (C.c_int, [C.c_uint32, C.POINTER(H)]),
        "Moza_DeviceClose": (C.c_int, [H]),
        "Moza_DeviceParameterGetIdByName": (C.c_int, [H, C.c_char_p, C.POINTER(C.c_int32)]),
        "Moza_DeviceParameterGetValueSync": (C.c_int, [H, C.c_int32, C.c_int32, C.POINTER(MozaValue)]),
        "Moza_DeviceCommandGetInfoByName": (C.c_int, [H, C.c_char_p, C.POINTER(CommandInfo)]),
        "Moza_ValueDestroy": (None, [C.POINTER(MozaValue)]),
    }
    for name, (restype, argtypes) in sigs.items():
        fn = getattr(sdk, name)
        fn.restype, fn.argtypes = restype, argtypes
    return sdk


def load_sdk_or_exit(path):
    """load_sdk for command-line tools: a clean message instead of a traceback."""
    try:
        return load_sdk(path)
    except RuntimeError as e:
        sys.exit(str(e))


def err(code):
    return f"{ERRORS.get(code, '?')} ({code})"


def value_to_py(v):
    t = v.type
    if t == VT_INT:
        return v.data.intValue
    if t == VT_UINT:
        return v.data.uintValue
    if t == VT_DOUBLE:
        return v.data.doubleValue
    if t == VT_BOOL:
        return bool(v.data.boolValue)
    if t == VT_STRING:
        s = v.data.stringValue
        return C.string_at(s.data, s.size).decode("utf-8", "replace") if s.data else ""
    if t == VT_LIST:
        lst = v.data.listValue
        return [value_to_py(lst.items[i]) for i in range(lst.size)]
    if t == VT_NULL:
        return None
    return f"<type {t}>"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dll", default=DEFAULT_DLL)
    ap.add_argument("--log", action="store_true")
    args = ap.parse_args()

    sdk = load_sdk_or_exit(args.dll)
    print(f"SDK runtime version: {sdk.Moza_GetSdkVersionString().decode()}")

    def on_log(ctx, _user):
        c = ctx.contents
        cat = C.string_at(c.category, c.categorySize).decode("utf-8", "replace") if c.category else ""
        msg = C.string_at(c.message, c.messageSize).decode("utf-8", "replace") if c.message else ""
        print(f"  [sdk log {LOG_LEVELS.get(c.level, c.level)}] {cat}: {msg}")

    log_cb = LOG_CALLBACK(on_log)  # keep a reference so it is not garbage-collected
    if args.log:
        sdk.Moza_SetLogCallback(log_cb, None)

    rc = sdk.Moza_Initialize()
    print(f"Moza_Initialize: {err(rc)}")
    if rc != 0:
        if rc == 1:
            print("-> MOZA DeviceService isn't running. Is MOZA Cockpit / Pit House installed and started?")
        if rc == 2:
            print("-> DeviceService version doesn't match the SDK. The SDK wants DeviceService 1.1.0.0+;"
                  " update MOZA Cockpit.")
        return
    handle = C.c_void_p()
    try:
        # Discovery is asynchronous: poll for up to 2 s.
        devices = []
        for _ in range(20):
            count = C.c_uint32(0)
            sdk.Moza_DeviceGetList(None, C.byref(count))
            if count.value:
                buf = (DeviceInfo * count.value)()
                if sdk.Moza_DeviceGetList(buf, C.byref(count)) == 0:
                    devices = list(buf[: count.value])
                    break
            time.sleep(0.1)

        if not devices:
            print("No MOZA devices found within 2 s. Is the AB6 plugged in and powered?")
            return
        print(f"\nDevices ({len(devices)}):")
        base = None
        for d in devices:
            is_base = d.category == DC_AS and (d.type & DT_AS_FLIGHTBASE)
            print(f"  id={d.id} name={d.name.decode(errors='replace')!r} category={d.category} "
                  f"type={d.type} state={d.state} vid=0x{d.vendorId:04X} pid=0x{d.productId:04X}"
                  + ("   <-- flight base" if is_base else ""))
            if is_base and base is None and d.state == DS_NORMAL:
                base = d
        if base is None:
            print("\nNo flight base in normal state found.")
            return

        rc = sdk.Moza_DeviceOpen(base.id, C.byref(handle))
        print(f"\nMoza_DeviceOpen({base.id}): {err(rc)}")
        if rc != 0:
            return

        # FFB enable flag. The guide says: if 0, don't send real-time FFB.
        pid = C.c_int32(-1)
        rc = sdk.Moza_DeviceParameterGetIdByName(handle, b"Main_CtrlFfbEnable", C.byref(pid))
        if rc == 0:
            val = MozaValue()
            rc = sdk.Moza_DeviceParameterGetValueSync(handle, pid, 2000, C.byref(val))
            if rc == 0:
                print(f"Main_CtrlFfbEnable (param {pid.value}) = {value_to_py(val)}")
            else:
                print(f"Main_CtrlFfbEnable read failed: {err(rc)}")
            sdk.Moza_ValueDestroy(C.byref(val))
        else:
            print(f"Main_CtrlFfbEnable not found: {err(rc)}")

        print("\nFFB commands (lookup only, nothing is sent):")
        for name in FFB_COMMANDS:
            info = CommandInfo()
            rc = sdk.Moza_DeviceCommandGetInfoByName(handle, name.encode(), C.byref(info))
            if rc == 0:
                print(f"  {info.id:4}  {name:28} request args={info.requestArgumentsCount}"
                      f"  response args={info.responseArgumentsCount}")
            else:
                print(f"        {name:28} not found: {err(rc)}")
    finally:
        if handle.value:
            sdk.Moza_DeviceClose(handle)
        sdk.Moza_Shutdown()
        if args.log:
            sdk.Moza_SetLogCallback(LOG_CALLBACK(), None)
    print("\nDone. No commands were sent to the device.")


if __name__ == "__main__":
    main()
