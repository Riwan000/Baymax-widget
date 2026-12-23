"""Precise hardware power draw (Watts), cumulative energy (Wh/kWh), battery health, and electricity cost inspector.

Reads hardware power and energy counters directly via Win32/NT ctypes with
zero subprocesses and zero administrator privileges:
1. Intel RAPL MSR Counters via `pdh.dll` (`\\Energy Meter(*)\\Power` in mW and
   `\\Energy Meter(*)\\Energy` in picowatt-hours, 1e-12 Wh):
   - `RAPL_Package0_PKG`: Total Intel CPU package power (W) & energy (Wh)
   - `RAPL_Package0_PP0`: CPU P-core + E-core power (W) & energy (Wh)
   - `RAPL_Package0_PP1`: Integrated Intel UHD Graphics iGPU power (W) & energy (Wh)
   - Uncore / System Agent / Memory Controller = PKG - (PP0 + PP1)
2. NVIDIA dGPU PMIC Counters via `nvml.dll`:
   - `nvmlDeviceGetPowerUsage`: Live RTX dGPU board power draw in mW -> W
   - `nvmlDeviceGetTotalEnergyConsumption`: Cumulative dGPU energy in mJ -> Wh
3. Direct ACPI Smart Battery Driver IOCTLs via `setupapi.dll` + `kernel32.dll`
   (`IOCTL_BATTERY_QUERY_INFORMATION` & `IOCTL_BATTERY_QUERY_STATUS`):
   - Battery Chemistry (`LiP` / `Li-I`), Cycle Count, Design Capacity (Wh),
     Full Charged Capacity (Wh), Battery Health %, Current Stored Energy (Wh),
     Terminal Voltage (V), and live Charge/Discharge Rate (W).
4. Per-Application Power Attribution:
   - Attributes live CPU Core Watts (`PP0`), iGPU Watts (`PP1`), and dGPU Watts
     across running applications using `ntdll.NtQuerySystemInformation(5)` CPU
     ticks and `\\GPU Engine(*)\\Utilization Percentage`.
"""

import argparse
from collections import defaultdict
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


PDH_FMT_DOUBLE = 0x00000200
IOCTL_BATTERY_QUERY_TAG = 0x00294040
IOCTL_BATTERY_QUERY_INFORMATION = 0x00294044
IOCTL_BATTERY_QUERY_STATUS = 0x0029404C

BATTERY_POWER_ON_LINE = 0x00000001
BATTERY_DISCHARGING = 0x00000002
BATTERY_CHARGING = 0x00000004
BATTERY_CRITICAL = 0x00000008


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class BATTERY_QUERY_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BatteryTag", wintypes.ULONG),
        ("InformationLevel", ctypes.c_int),
        ("AtRate", wintypes.LONG),
    ]


class BATTERY_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("Capabilities", wintypes.ULONG),
        ("Technology", ctypes.c_ubyte),
        ("Reserved", ctypes.c_ubyte * 3),
        ("Chemistry", ctypes.c_char * 4),
        ("DesignedCapacity", wintypes.ULONG),
        ("FullChargedCapacity", wintypes.ULONG),
        ("DefaultAlert1", wintypes.ULONG),
        ("DefaultAlert2", wintypes.ULONG),
        ("CriticalBias", wintypes.ULONG),
        ("CycleCount", wintypes.ULONG),
    ]


class BATTERY_WAIT_STATUS(ctypes.Structure):
    _fields_ = [
        ("BatteryTag", wintypes.ULONG),
        ("Timeout", wintypes.ULONG),
        ("PowerState", wintypes.ULONG),
        ("LowCapacity", wintypes.ULONG),
        ("HighCapacity", wintypes.ULONG),
    ]


class BATTERY_STATUS(ctypes.Structure):
    _fields_ = [
        ("PowerState", wintypes.ULONG),
        ("Capacity", wintypes.ULONG),
        ("Voltage", wintypes.ULONG),
        ("Rate", wintypes.LONG),
    ]


class PDH_FMT_COUNTERVALUE_DOUBLE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class PDH_FMT_COUNTERVALUE_ITEM_DOUBLE_W(ctypes.Structure):
    _fields_ = [
        ("szName", wintypes.LPCWSTR),
        ("FmtValue", PDH_FMT_COUNTERVALUE_DOUBLE),
    ]


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", wintypes.LPWSTR),
    ]


class SYSTEM_PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("NextEntryOffset", wintypes.ULONG),
        ("NumberOfThreads", wintypes.ULONG),
        ("WorkingSetPrivateSize", ctypes.c_longlong),
        ("HardFaultCount", wintypes.ULONG),
        ("NumberOfThreadsHighWatermark", wintypes.ULONG),
        ("CycleTime", ctypes.c_ulonglong),
        ("CreateTime", ctypes.c_longlong),
        ("UserTime", ctypes.c_longlong),
        ("KernelTime", ctypes.c_longlong),
        ("ImageName", UNICODE_STRING),
        ("BasePriority", wintypes.LONG),
        ("UniqueProcessId", ctypes.c_void_p),
        ("InheritedFromUniqueProcessId", ctypes.c_void_p),
        ("HandleCount", wintypes.ULONG),
        ("SessionId", wintypes.ULONG),
        ("UniqueProcessKey", ctypes.c_size_t),
        ("PeakVirtualSize", ctypes.c_size_t),
        ("VirtualSize", ctypes.c_size_t),
        ("PageFaultCount", wintypes.ULONG),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivatePageCount", ctypes.c_size_t),
        ("ReadOperationCount", ctypes.c_longlong),
        ("WriteOperationCount", ctypes.c_longlong),
        ("OtherOperationCount", ctypes.c_longlong),
        ("ReadTransferCount", ctypes.c_longlong),
        ("WriteTransferCount", ctypes.c_longlong),
        ("OtherTransferCount", ctypes.c_longlong),
    ]


# ---------------------------------------------------------------------------
# 1. Direct ACPI Battery IOCTL Telemetry
# ---------------------------------------------------------------------------


def query_acpi_battery():
    """Queries the Windows ACPI battery miniclass driver directly via DeviceIoControl."""
    guid_bat = GUID(
        0x72631E54,
        0x78A4,
        0x11D0,
        (ctypes.c_ubyte * 8)(0xBC, 0xF7, 0x00, 0xAA, 0x00, 0xB7, 0xB3, 0x2A),
    )
    try:
        setupapi = ctypes.WinDLL("setupapi.dll")
        k32 = ctypes.WinDLL("kernel32.dll")
    except OSError:
        return None

    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    k32.CreateFileW.restype = ctypes.c_void_p

    h_dev = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid_bat), None, None, 0x12)
    if not h_dev or h_dev == ctypes.c_void_p(-1).value:
        return None

    try:
        did = SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(SP_DEVICE_INTERFACE_DATA))
        if not setupapi.SetupDiEnumDeviceInterfaces(
            ctypes.c_void_p(h_dev), None, ctypes.byref(guid_bat), 0, ctypes.byref(did)
        ):
            return None

        req_size = wintypes.DWORD(0)
        setupapi.SetupDiGetDeviceInterfaceDetailW(
            ctypes.c_void_p(h_dev),
            ctypes.byref(did),
            None,
            0,
            ctypes.byref(req_size),
            None,
        )
        if req_size.value == 0:
            return None

        buf = (ctypes.c_byte * req_size.value)()
        cb_size = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
        ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cb_size
        if not setupapi.SetupDiGetDeviceInterfaceDetailW(
            ctypes.c_void_p(h_dev),
            ctypes.byref(did),
            buf,
            req_size.value,
            None,
            None,
        ):
            return None

        dev_path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
        h_bat = k32.CreateFileW(dev_path, 0xC0000000, 3, None, 3, 0x80, None)
        if not h_bat or h_bat == ctypes.c_void_p(-1).value:
            return None

        try:
            tag = wintypes.ULONG(0)
            wait = wintypes.ULONG(0)
            ret_bytes = wintypes.DWORD(0)
            if not k32.DeviceIoControl(
                ctypes.c_void_p(h_bat),
                IOCTL_BATTERY_QUERY_TAG,
                ctypes.byref(wait),
                4,
                ctypes.byref(tag),
                4,
                ctypes.byref(ret_bytes),
                None,
            ):
                return None

            bqi = BATTERY_QUERY_INFORMATION(
                BatteryTag=tag.value, InformationLevel=0, AtRate=0
            )
            bi = BATTERY_INFORMATION()
            k32.DeviceIoControl(
                ctypes.c_void_p(h_bat),
                IOCTL_BATTERY_QUERY_INFORMATION,
                ctypes.byref(bqi),
                ctypes.sizeof(bqi),
                ctypes.byref(bi),
                ctypes.sizeof(bi),
                ctypes.byref(ret_bytes),
                None,
            )

            bws = BATTERY_WAIT_STATUS(BatteryTag=tag.value)
            bs = BATTERY_STATUS()
            k32.DeviceIoControl(
                ctypes.c_void_p(h_bat),
                IOCTL_BATTERY_QUERY_STATUS,
                ctypes.byref(bws),
                ctypes.sizeof(bws),
                ctypes.byref(bs),
                ctypes.sizeof(bs),
                ctypes.byref(ret_bytes),
                None,
            )

            design_wh = round(bi.DesignedCapacity / 1000.0, 2)
            full_wh = round(bi.FullChargedCapacity / 1000.0, 2)
            current_wh = round(bs.Capacity / 1000.0, 2)
            voltage_v = round(bs.Voltage / 1000.0, 3)
            # bs.Rate is signed mW (negative when discharging, positive when charging)
            rate_watts = (
                round(bs.Rate / 1000.0, 2) if bs.Rate != -2147483648 else 0.0
            )
            pstate = int(bs.PowerState)
            ac_online = bool(pstate & BATTERY_POWER_ON_LINE)
            charging = bool(pstate & BATTERY_CHARGING)
            discharging = bool(pstate & BATTERY_DISCHARGING)

            health_pct = (
                round((full_wh / design_wh) * 100.0, 1) if design_wh > 0 else 100.0
            )
            charge_pct = (
                round((current_wh / full_wh) * 100.0, 1) if full_wh > 0 else 0.0
            )
            chem = bi.Chemistry.decode("ascii", "ignore").strip("\x00 ") or "LiP"

            if charging:
                mode_str = f"Charging (+{abs(rate_watts):.2f} W into battery)"
            elif discharging:
                mode_str = f"Discharging on Battery ({abs(rate_watts):.2f} W draw)"
            elif ac_online:
                mode_str = "AC Plugged In (Battery Bypass / Conservation Mode, 0.00 W battery flow)"
            else:
                mode_str = "Idle"

            return {
                "present": True,
                "ac_online": ac_online,
                "charging": charging,
                "discharging": discharging,
                "status_text": mode_str,
                "chemistry": chem,
                "cycle_count": int(bi.CycleCount),
                "design_capacity_wh": design_wh,
                "full_charged_capacity_wh": full_wh,
                "current_capacity_wh": current_wh,
                "charge_percent": charge_pct,
                "health_percent": health_pct,
                "wear_percent": round(max(0.0, 100.0 - health_pct), 1),
                "voltage_v": voltage_v,
                "rate_watts": rate_watts,
            }
        finally:
            k32.CloseHandle(ctypes.c_void_p(h_bat))
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(ctypes.c_void_p(h_dev))


# ---------------------------------------------------------------------------
# 2. NVIDIA dGPU Power & Cumulative Energy (NVML)
# ---------------------------------------------------------------------------


def query_nvml_power():
    """Reads live dGPU power draw (W), power limits, and cumulative energy (Wh) via nvml.dll."""
    try:
        nvml = ctypes.WinDLL("nvml.dll")
    except OSError:
        return None

    if nvml.nvmlInit_v2() != 0:
        return None

    try:
        count = ctypes.c_uint(0)
        nvml.nvmlDeviceGetCount_v2(ctypes.byref(count))
        if count.value == 0:
            return None

        h = ctypes.c_void_p()
        if nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
            return None

        name_buf = ctypes.create_string_buffer(96)
        nvml.nvmlDeviceGetName(h, name_buf, 96)
        name = name_buf.value.decode("utf-8", "ignore")

        power_mw = ctypes.c_uint(0)
        nvml.nvmlDeviceGetPowerUsage(h, ctypes.byref(power_mw))

        limit_mw = ctypes.c_uint(0)
        has_limit = nvml.nvmlDeviceGetEnforcedPowerLimit(h, ctypes.byref(limit_mw)) == 0

        energy_mj = ctypes.c_ulonglong(0)
        has_energy = (
            nvml.nvmlDeviceGetTotalEnergyConsumption(h, ctypes.byref(energy_mj)) == 0
        )

        temp_c = ctypes.c_uint(0)
        nvml.nvmlDeviceGetTemperature(h, 0, ctypes.byref(temp_c))

        pstate = ctypes.c_uint(0)
        nvml.nvmlDeviceGetPerformanceState(h, ctypes.byref(pstate))

        # 1 Wh = 3600 Joules = 3,600,000 millijoules
        energy_wh = round(energy_mj.value / 3_600_000.0, 3) if has_energy else 0.0
        return {
            "name": name,
            "power_watts": round(power_mw.value / 1000.0, 2),
            "power_limit_watts": round(limit_mw.value / 1000.0, 1)
            if has_limit and limit_mw.value > 0
            else None,
            "cumulative_energy_wh": energy_wh,
            "cumulative_energy_joules": round(energy_mj.value / 1000.0, 1)
            if has_energy
            else 0.0,
            "temperature_c": int(temp_c.value),
            "pstate": f"P{pstate.value}",
        }
    finally:
        nvml.nvmlShutdown()


# ---------------------------------------------------------------------------
# 3. Intel RAPL Energy Meter + Per-Process Power Attribution
# ---------------------------------------------------------------------------


def _query_nt_cpu_ticks():
    ntdll = ctypes.WinDLL("ntdll.dll")
    buf_len = wintypes.ULONG(1024 * 1024)
    while True:
        buf = (ctypes.c_byte * buf_len.value)()
        if (
            ntdll.NtQuerySystemInformation(
                5, buf, buf_len.value, ctypes.byref(buf_len)
            )
            == 0
        ):
            break
        buf_len.value *= 2
        if buf_len.value > 64 * 1024 * 1024:
            return {}

    procs = {}
    offset = 0
    while True:
        spi = SYSTEM_PROCESS_INFORMATION.from_buffer(buf, offset)
        pid = int(spi.UniqueProcessId or 0)
        if spi.ImageName.Buffer:
            name = spi.ImageName.Buffer
        elif pid == 0:
            name = "System Idle Process"
        elif pid == 4:
            name = "System"
        else:
            name = f"PID-{pid}"
        procs[pid] = {
            "name": name,
            "ticks": int(spi.UserTime) + int(spi.KernelTime),
            "private_ws_mib": round(max(0, int(spi.WorkingSetPrivateSize)) / (1024 ** 2), 1),
        }
        if spi.NextEntryOffset == 0:
            break
        offset += spi.NextEntryOffset
    return procs


def _pdh_double_array(pdh, h_counter):
    bs = wintypes.DWORD(0)
    cnt = wintypes.DWORD(0)
    pdh.PdhGetFormattedCounterArrayW(
        h_counter, PDH_FMT_DOUBLE, ctypes.byref(bs), ctypes.byref(cnt), None
    )
    if bs.value == 0:
        return []
    buf = (ctypes.c_byte * bs.value)()
    if (
        pdh.PdhGetFormattedCounterArrayW(
            h_counter, PDH_FMT_DOUBLE, ctypes.byref(bs), ctypes.byref(cnt), buf
        )
        != 0
    ):
        return []
    items = ctypes.cast(buf, ctypes.POINTER(PDH_FMT_COUNTERVALUE_ITEM_DOUBLE_W))
    return [
        (items[i].szName, float(items[i].FmtValue.doubleValue))
        for i in range(cnt.value)
        if items[i].szName
    ]


def sample_rapl_and_processes(sample_seconds=0.5):
    """Samples Windows RAPL Energy Meter (Power in mW, Energy in pWh) and process power share."""
    pdh = ctypes.WinDLL("pdh.dll")
    h_query = wintypes.HANDLE()
    pdh.PdhOpenQueryW(None, 0, ctypes.byref(h_query))

    h_em_power = wintypes.HANDLE()
    pdh.PdhAddEnglishCounterW(
        h_query, r"\Energy Meter(*)\Power", 0, ctypes.byref(h_em_power)
    )
    h_em_energy = wintypes.HANDLE()
    pdh.PdhAddEnglishCounterW(
        h_query, r"\Energy Meter(*)\Energy", 0, ctypes.byref(h_em_energy)
    )
    h_gpu_eng = wintypes.HANDLE()
    pdh.PdhAddEnglishCounterW(
        h_query, r"\GPU Engine(*)\Utilization Percentage", 0, ctypes.byref(h_gpu_eng)
    )
    h_disk_r = wintypes.HANDLE()
    pdh.PdhAddEnglishCounterW(
        h_query, r"\PhysicalDisk(_Total)\Disk Read Bytes/sec", 0, ctypes.byref(h_disk_r)
    )
    h_disk_w = wintypes.HANDLE()
    pdh.PdhAddEnglishCounterW(
        h_query, r"\PhysicalDisk(_Total)\Disk Write Bytes/sec", 0, ctypes.byref(h_disk_w)
    )

    pdh.PdhCollectQueryData(h_query)
    p0 = _query_nt_cpu_ticks()
    t0 = time.perf_counter()

    time.sleep(sample_seconds)

    pdh.PdhCollectQueryData(h_query)
    p1 = _query_nt_cpu_ticks()
    dt = max(1e-4, time.perf_counter() - t0)

    def _pdh_scalar(hc):
        v = PDH_FMT_COUNTERVALUE_DOUBLE()
        if pdh.PdhGetFormattedCounterValue(hc, PDH_FMT_DOUBLE, None, ctypes.byref(v)) == 0:
            return max(0.0, float(v.doubleValue))
        return 0.0

    try:
        raw_power = dict(_pdh_double_array(pdh, h_em_power))
        raw_energy = dict(_pdh_double_array(pdh, h_em_energy))
        gpu_engines = _pdh_double_array(pdh, h_gpu_eng)
        disk_read_mbs = _pdh_scalar(h_disk_r) / (1024 ** 2)
        disk_write_mbs = _pdh_scalar(h_disk_w) / (1024 ** 2)
    finally:
        pdh.PdhCloseQuery(h_query)

    # \Energy Meter(*)\Power is in milliwatts (mW) -> divide by 1000 for Watts
    pkg_w = round(raw_power.get("RAPL_Package0_PKG", 0.0) / 1000.0, 2)
    cores_w = round(raw_power.get("RAPL_Package0_PP0", 0.0) / 1000.0, 2)
    igpu_w = round(raw_power.get("RAPL_Package0_PP1", 0.0) / 1000.0, 2)
    dram_w = round(raw_power.get("RAPL_Package0_DRAM", 0.0) / 1000.0, 2)
    uncore_w = round(max(0.0, pkg_w - cores_w - igpu_w), 2)

    # \Energy Meter(*)\Energy is in picowatt-hours (1e-12 Wh) -> divide by 1e12 for Wh
    pkg_wh = round(raw_energy.get("RAPL_Package0_PKG", 0.0) / 1e12, 3)
    cores_wh = round(raw_energy.get("RAPL_Package0_PP0", 0.0) / 1e12, 3)
    igpu_wh = round(raw_energy.get("RAPL_Package0_PP1", 0.0) / 1e12, 3)
    uncore_wh = round(max(0.0, pkg_wh - cores_wh - igpu_wh), 3)

    # Per-process CPU active tick delta (excluding PID 0 System Idle Process)
    proc_cpu_deltas = {}
    total_active_ticks = 0
    for pid, info1 in p1.items():
        if pid == 0:
            continue
        info0 = p0.get(pid)
        if info0:
            d_ticks = max(0, info1["ticks"] - info0["ticks"])
            if d_ticks > 0:
                proc_cpu_deltas[pid] = d_ticks
                total_active_ticks += d_ticks

    # Per-process GPU engine utilization
    proc_gpu_load = defaultdict(float)
    total_gpu_load = 0.0
    for name, val in gpu_engines:
        if val <= 0.0:
            continue
        m = re.search(r"pid_(\d+)_luid_", name)
        if m:
            pid = int(m.group(1))
            proc_gpu_load[pid] += val
            total_gpu_load += val

    return {
        "rapl": {
            "cpu_package_watts": pkg_w,
            "cpu_cores_watts": cores_w,
            "igpu_watts": igpu_w,
            "cpu_uncore_watts": uncore_w,
            "dram_sensor_watts": dram_w,
            "cpu_package_cumulative_wh": pkg_wh,
            "cpu_cores_cumulative_wh": cores_wh,
            "igpu_cumulative_wh": igpu_wh,
            "cpu_uncore_cumulative_wh": uncore_wh,
        },
        "proc_cpu_deltas": proc_cpu_deltas,
        "total_active_ticks": total_active_ticks,
        "proc_gpu_load": proc_gpu_load,
        "total_gpu_load": total_gpu_load,
        "disk_read_mbs": round(disk_read_mbs, 2),
        "disk_write_mbs": round(disk_write_mbs, 2),
        "processes": p1,
    }


class _DISPLAY_BRIGHTNESS(ctypes.Structure):
    _fields_ = [
        ("ucDisplayPolicy", ctypes.c_ubyte),
        ("ucACBrightness", ctypes.c_ubyte),
        ("ucDCBrightness", ctypes.c_ubyte),
    ]


def query_lcd_brightness_percent(ac_online=True):
    """Reads exact internal laptop LCD backlight brightness (0-100%) via \\\\.\\LCD IOCTL."""
    try:
        k32 = ctypes.WinDLL("kernel32.dll")
        k32.CreateFileW.restype = ctypes.c_void_p
        h_lcd = k32.CreateFileW(r"\\.\LCD", 0xC0000000, 3, None, 3, 0, None)
        if not h_lcd or h_lcd == ctypes.c_void_p(-1).value:
            return None
        try:
            db = _DISPLAY_BRIGHTNESS()
            ret = wintypes.DWORD(0)
            # IOCTL_VIDEO_QUERY_DISPLAY_BRIGHTNESS = 0x00230498
            if k32.DeviceIoControl(
                ctypes.c_void_p(h_lcd),
                0x00230498,
                None,
                0,
                ctypes.byref(db),
                ctypes.sizeof(db),
                ctypes.byref(ret),
                None,
            ):
                pct = int(db.ucACBrightness if ac_online else db.ucDCBrightness)
                return max(0, min(100, pct))
        finally:
            k32.CloseHandle(ctypes.c_void_p(h_lcd))
    except Exception:
        pass
    return None


def compute_dynamic_chassis_and_ac(
    measured_silicon_w,
    cpu_cores_w,
    dgpu_temp_c,
    disk_read_mbs,
    disk_write_mbs,
    wifi_mbps=0.0,
    ac_online=True,
    battery=None,
):
    """Computes physics-modeled non-RAPL chassis power, battery shunt self-calibration, and AC efficiency curve."""
    brightness_pct = query_lcd_brightness_percent(ac_online=ac_online)
    eff_b = brightness_pct if brightness_pct is not None else 60

    # 1. 16-inch IPS high-refresh panel: 1.40W TCON/panel logic + non-linear LED backlight array (up to 5.40W @ 100%)
    display_w = round(1.40 + 5.40 * ((eff_b / 100.0) ** 1.35), 2)

    # 2. DDR5 SO-DIMM memory (when RAPL DRAM domain is 0): 1.35W refresh + dynamic load term
    ddr5_w = round(1.35 + min(2.15, cpu_cores_w * 0.025), 2)

    # 3. NVMe PCIe Gen4 SSD + Intel Wi-Fi 6E AX211 radio
    nvme_w = min(4.80, 0.35 + disk_read_mbs * 0.008 + disk_write_mbs * 0.012)
    wifi_w = min(2.20, 0.65 + max(0.0, wifi_mbps) * 0.015)
    io_storage_wifi_w = round(nvme_w + wifi_w, 2)

    # 4. Motherboard VRM switching loss (~7.5% of CPU+dGPU load) + dual cooling fans & EC
    vrm_loss_w = round(measured_silicon_w * 0.075, 2)
    thermal_drive = max(
        0.0,
        (measured_silicon_w - 22.0) / 65.0,
        ((dgpu_temp_c or 48) - 52.0) / 30.0,
    )
    fans_ec_w = round(1.15 + min(3.85, thermal_drive * 2.60), 2)

    raw_modeled_chassis_w = round(
        display_w + ddr5_w + io_storage_wifi_w + vrm_loss_w + fans_ec_w, 2
    )

    # 5. Battery BMS Coulomb-shunt self-calibration:
    # When discharging on battery, |bs.Rate| is the true total DC laptop draw.
    calibration_offset_w = 0.0
    calibrated_source = "dynamic_component_model"
    try:
        from companion.brain import memory
        saved_off = memory.get_profile_value("battery_calibrated_chassis_offset_w")
        if saved_off is not None:
            calibration_offset_w = max(-6.0, min(8.0, float(saved_off)))
            calibrated_source = "battery_shunt_calibrated"
    except Exception:
        pass

    bat_rate_w = battery["rate_watts"] if battery else 0.0
    if battery and battery["discharging"] and abs(bat_rate_w) > measured_silicon_w + 2.0:
        empirical_chassis_w = abs(bat_rate_w) - measured_silicon_w
        new_offset = max(-6.0, min(8.0, empirical_chassis_w - raw_modeled_chassis_w))
        calibration_offset_w = round(0.7 * new_offset + 0.3 * calibration_offset_w, 2)
        calibrated_source = "live_battery_bms_shunt"
        try:
            from companion.brain import memory
            memory.set_profile_value(
                "battery_calibrated_chassis_offset_w", str(calibration_offset_w)
            )
        except Exception:
            pass

    chassis_total_w = round(max(3.5, raw_modeled_chassis_w + calibration_offset_w), 2)
    charging_w = bat_rate_w if (battery and battery["charging"] and bat_rate_w > 0) else 0.0

    if battery and battery["discharging"] and abs(bat_rate_w) > measured_silicon_w:
        total_dc_w = round(abs(bat_rate_w), 2)
    else:
        total_dc_w = round(measured_silicon_w + chassis_total_w + charging_w, 2)

    # 6. Load-dependent SMPS/GaN AC power brick efficiency curve (81.5% idle -> 91.5% load)
    ac_efficiency = round(
        min(0.915, max(0.815, 0.922 - (2.1 / (total_dc_w + 6.0)))), 4
    )
    wall_ac_w = round(total_dc_w / ac_efficiency, 2) if ac_online else total_dc_w

    return {
        "lcd_brightness_percent": brightness_pct,
        "display_panel_w": display_w,
        "ddr5_memory_w": ddr5_w,
        "nvme_and_wifi_w": io_storage_wifi_w,
        "vrm_switching_loss_w": vrm_loss_w,
        "fans_and_ec_w": fans_ec_w,
        "calibration_offset_w": round(calibration_offset_w, 2),
        "calibration_mode": calibrated_source,
        "chassis_total_w": chassis_total_w,
        "charging_w": round(charging_w, 2),
        "total_dc_w": total_dc_w,
        "ac_adapter_efficiency_percent": round(ac_efficiency * 100.0, 1),
        "wall_ac_w": wall_ac_w,
    }


def collect_electricity_usage(
    sample_seconds=0.5,
    rate_inr_per_kwh=8.0,
    rate_usd_per_kwh=0.15,
    top_n=8,
    wifi_mbps=0.0,
):
    battery = query_acpi_battery()
    dgpu = query_nvml_power()
    sampled = sample_rapl_and_processes(sample_seconds=sample_seconds)
    rapl = sampled["rapl"]

    cpu_pkg_w = rapl["cpu_package_watts"]
    dgpu_w = dgpu["power_watts"] if dgpu else 0.0
    measured_silicon_w = round(cpu_pkg_w + dgpu_w, 2)
    ac_online = battery["ac_online"] if battery else True

    dyn = compute_dynamic_chassis_and_ac(
        measured_silicon_w=measured_silicon_w,
        cpu_cores_w=rapl["cpu_cores_watts"],
        dgpu_temp_c=dgpu["temperature_c"] if dgpu else 50,
        disk_read_mbs=sampled["disk_read_mbs"],
        disk_write_mbs=sampled["disk_write_mbs"],
        wifi_mbps=wifi_mbps,
        ac_online=ac_online,
        battery=battery,
    )

    chassis_estimated_w = dyn["chassis_total_w"]
    charging_w = dyn["charging_w"]
    total_board_dc_w = dyn["total_dc_w"]
    wall_ac_w = dyn["wall_ac_w"]

    # Cumulative energy since boot / counter reset
    uptime_hours = ctypes.windll.kernel32.GetTickCount64() / 3_600_000.0
    silicon_cumulative_wh = round(
        rapl["cpu_package_cumulative_wh"] + (dgpu["cumulative_energy_wh"] if dgpu else 0.0),
        3,
    )
    chassis_session_wh = round(chassis_estimated_w * uptime_hours, 3)
    estimated_total_session_wh = round(
        (rapl["cpu_package_cumulative_wh"] if rapl["cpu_package_cumulative_wh"] < uptime_hours * 150 else cpu_pkg_w * uptime_hours)
        + (dgpu["cumulative_energy_wh"] if dgpu else 0.0)
        + chassis_session_wh,
        2,
    )

    # Projections & Cost at current wall draw
    kwh_per_hour = wall_ac_w / 1000.0
    kwh_per_day_8h = round(kwh_per_hour * 8.0, 3)
    kwh_per_day_24h = round(kwh_per_hour * 24.0, 3)
    kwh_per_month_8h = round(kwh_per_day_8h * 30.0, 2)
    kwh_per_month_24h = round(kwh_per_day_24h * 30.0, 2)

    # Carbon intensity (~0.71 kg CO2/kWh India grid / ~0.40 kg global avg)
    co2_grams_per_hour = round(kwh_per_hour * 650.0, 1)

    # Per-application power attribution (rolls up multi-process apps)
    app_power = defaultdict(
        lambda: {
            "name": "",
            "procs": 0,
            "cpu_watts": 0.0,
            "gpu_watts": 0.0,
            "total_watts": 0.0,
            "ram_mib": 0.0,
        }
    )
    total_ticks = max(1, sampled["total_active_ticks"])
    total_gpu_load = max(1.0, sampled["total_gpu_load"])
    active_cpu_pool_w = rapl["cpu_cores_watts"] + rapl["cpu_uncore_watts"]
    active_gpu_pool_w = rapl["igpu_watts"] + dgpu_w

    for pid, pinfo in sampled["processes"].items():
        if pid == 0:
            continue
        c_ticks = sampled["proc_cpu_deltas"].get(pid, 0)
        g_load = sampled["proc_gpu_load"].get(pid, 0.0)
        c_w = (c_ticks / total_ticks) * active_cpu_pool_w if c_ticks > 0 else 0.0
        g_w = (g_load / total_gpu_load) * active_gpu_pool_w if g_load > 0 else 0.0

        app = app_power[pinfo["name"]]
        app["name"] = pinfo["name"]
        app["procs"] += 1
        app["cpu_watts"] += c_w
        app["gpu_watts"] += g_w
        app["total_watts"] += c_w + g_w
        app["ram_mib"] += pinfo["private_ws_mib"]

    top_apps = sorted(
        app_power.values(), key=lambda x: x["total_watts"], reverse=True
    )[:top_n]
    for a in top_apps:
        a["cpu_watts"] = round(a["cpu_watts"], 2)
        a["gpu_watts"] = round(a["gpu_watts"], 2)
        a["total_watts"] = round(a["total_watts"], 2)
        a["ram_mib"] = round(a["ram_mib"], 1)

    ledger = None
    try:
        from companion.brain import memory
        ledger = memory.get_electricity_ledger_summary(
            rate_inr=rate_inr_per_kwh, rate_usd=rate_usd_per_kwh
        )
    except Exception:
        pass

    return {
        "power_breakdown_watts": {
            "cpu_package_total_w": cpu_pkg_w,
            "cpu_cores_pp0_w": rapl["cpu_cores_watts"],
            "igpu_pp1_w": rapl["igpu_watts"],
            "cpu_uncore_sa_w": rapl["cpu_uncore_watts"],
            "dgpu_nvidia_w": dgpu_w,
            "measured_silicon_total_w": measured_silicon_w,
            "chassis_display_ram_nvme_est_w": chassis_estimated_w,
            "display_panel_w": dyn["display_panel_w"],
            "lcd_brightness_percent": dyn["lcd_brightness_percent"],
            "ddr5_memory_w": dyn["ddr5_memory_w"],
            "nvme_and_wifi_w": dyn["nvme_and_wifi_w"],
            "vrm_switching_loss_w": dyn["vrm_switching_loss_w"],
            "fans_and_ec_w": dyn["fans_and_ec_w"],
            "calibration_offset_w": dyn["calibration_offset_w"],
            "calibration_mode": dyn["calibration_mode"],
            "ac_adapter_efficiency_percent": dyn["ac_adapter_efficiency_percent"],
            "battery_charging_w": charging_w,
            "total_dc_system_w": total_board_dc_w,
            "estimated_wall_socket_ac_w": wall_ac_w,
        },
        "cumulative_energy": {
            "uptime_hours": round(uptime_hours, 2),
            "cpu_package_counter_wh": rapl["cpu_package_cumulative_wh"],
            "cpu_cores_counter_wh": rapl["cpu_cores_cumulative_wh"],
            "igpu_counter_wh": rapl["igpu_cumulative_wh"],
            "dgpu_nvidia_boot_wh": dgpu["cumulative_energy_wh"] if dgpu else 0.0,
            "silicon_counters_total_wh": silicon_cumulative_wh,
            "silicon_counters_total_kwh": round(silicon_cumulative_wh / 1000.0, 4),
            "estimated_boot_session_wh": estimated_total_session_wh,
        },
        "electricity_cost_and_projections": {
            "rate_inr_per_kwh": rate_inr_per_kwh,
            "rate_usd_per_kwh": rate_usd_per_kwh,
            "current_kwh_per_hour": round(kwh_per_hour, 4),
            "cost_per_hour_inr": round(kwh_per_hour * rate_inr_per_kwh, 2),
            "cost_per_hour_usd": round(kwh_per_hour * rate_usd_per_kwh, 4),
            "daily_8h_kwh": kwh_per_day_8h,
            "daily_8h_cost_inr": round(kwh_per_day_8h * rate_inr_per_kwh, 2),
            "daily_24h_kwh": kwh_per_day_24h,
            "daily_24h_cost_inr": round(kwh_per_day_24h * rate_inr_per_kwh, 2),
            "monthly_8h_per_day_kwh": kwh_per_month_8h,
            "monthly_8h_cost_inr": round(kwh_per_month_8h * rate_inr_per_kwh, 2),
            "monthly_8h_cost_usd": round(kwh_per_month_8h * rate_usd_per_kwh, 2),
            "monthly_24x7_kwh": kwh_per_month_24h,
            "monthly_24x7_cost_inr": round(kwh_per_month_24h * rate_inr_per_kwh, 2),
            "monthly_24x7_cost_usd": round(kwh_per_month_24h * rate_usd_per_kwh, 2),
            "co2_grams_per_hour": co2_grams_per_hour,
        },
        "ledger": ledger,
        "dgpu_sensor": dgpu,
        "battery_hardware": battery,
        "top_applications_by_power": top_apps,
    }


def print_report(data):
    pw = data["power_breakdown_watts"]
    ce = data["cumulative_energy"]
    cost = data["electricity_cost_and_projections"]
    bat = data.get("battery_hardware")
    dgpu = data.get("dgpu_sensor")

    print("=" * 80)
    print("  1. LIVE HARDWARE POWER DRAW (WATTS)")
    print("=" * 80)
    print(f"  Intel CPU Package (RAPL PKG) : {pw['cpu_package_total_w']:6.2f} W")
    print(f"    ├─ CPU Cores (P+E PP0)     : {pw['cpu_cores_pp0_w']:6.2f} W")
    print(f"    ├─ Intel UHD iGPU (PP1)    : {pw['igpu_pp1_w']:6.2f} W")
    print(f"    └─ Uncore / System Agent   : {pw['cpu_uncore_sa_w']:6.2f} W")
    if dgpu:
        lim = f" (Limit: {dgpu['power_limit_watts']} W)" if dgpu.get("power_limit_watts") else ""
        print(
            f"  NVIDIA dGPU ({dgpu['name'][:14]}) : {pw['dgpu_nvidia_w']:6.2f} W  "
            f"[{dgpu['pstate']}, {dgpu['temperature_c']} C]{lim}"
        )
    print("  " + "-" * 76)
    print(f"  Measured Silicon Power Total : {pw['measured_silicon_total_w']:6.2f} W  (Exact Hardware MSR + PMIC)")
    b_txt = f"{pw['lcd_brightness_percent']}%" if pw.get("lcd_brightness_percent") is not None else "auto"
    print(
        f"  Dynamic Chassis Components   : {pw['chassis_display_ram_nvme_est_w']:6.2f} W  "
        f"[LCD@{b_txt}: {pw['display_panel_w']:.2f}W | DDR5: {pw['ddr5_memory_w']:.2f}W | "
        f"SSD+WiFi: {pw['nvme_and_wifi_w']:.2f}W | VRM+Fan: {pw['vrm_switching_loss_w'] + pw['fans_and_ec_w']:.2f}W]"
    )
    if pw["battery_charging_w"] > 0:
        print(f"  Battery Charging Draw        : {pw['battery_charging_w']:6.2f} W")
    print(f"  Total Laptop DC Board Power  : {pw['total_dc_system_w']:6.2f} W  ({pw.get('calibration_mode', 'dynamic')})")
    print(
        f"  Estimated Wall-Socket AC Draw: {pw['estimated_wall_socket_ac_w']:6.2f} W  "
        f"({pw.get('ac_adapter_efficiency_percent', 88.0):.1f}% Load-Curved AC Brick Efficiency)"
    )

    print("\n" + "=" * 80)
    print("  2. CUMULATIVE ENERGY CONSUMED (Wh & kWh), SQLITE LEDGER & ELECTRICITY COST")
    print("=" * 80)
    print(
        f"  Intel RAPL Package Counter   : {ce['cpu_package_counter_wh']:8.2f} Wh  "
        f"(Cores: {ce['cpu_cores_counter_wh']:.2f} Wh | iGPU: {ce['igpu_counter_wh']:.2f} Wh)"
    )
    if dgpu:
        print(
            f"  NVIDIA dGPU Counter (Boot)   : {ce['dgpu_nvidia_boot_wh']:8.2f} Wh  "
            f"({dgpu['cumulative_energy_joules']:.0f} Joules over {ce['uptime_hours']:.2f}h uptime)"
        )
    print(
        f"  Total Silicon Counter Energy : {ce['silicon_counters_total_wh']:8.2f} Wh  "
        f"({ce['silicon_counters_total_kwh']:.4f} kWh)"
    )
    ledger = data.get("ledger")
    if ledger and ledger.get("today_samples", 0) > 0:
        print("  " + "-" * 76)
        print(
            f"  True Integrated Today ({ledger['today_date']}) : {ledger['today_wall_wh']:7.2f} Wh ({ledger['today_wall_kwh']:.4f} kWh)  |  "
            f"Cost: Rs {ledger['today_cost_inr']:.2f} (${ledger['today_cost_usd']:.4f})  |  "
            f"True Avg: {ledger['today_avg_wall_watts']:.1f} W (Peak: {ledger['today_peak_wall_watts']:.1f} W)"
        )
        print(
            f"  True Integrated 30-Day Total : {ledger['month_wall_wh']:7.2f} Wh ({ledger['month_wall_kwh']:.4f} kWh across {ledger['month_days_logged']}d / {ledger['month_active_hours']:.2f}h)  |  "
            f"Cost: Rs {ledger['month_cost_inr']:.2f} (${ledger['month_cost_usd']:.4f})"
        )
        print(
            f"  Time-Weighted Monthly (8h/d) : {ledger['time_weighted_monthly_8h_kwh']:7.2f} kWh/month  ->  "
            f"Rs {ledger['time_weighted_monthly_8h_cost_inr']:.2f} / ${ledger['time_weighted_monthly_8h_cost_usd']:.2f}  "
            f"(Based on {ledger['month_avg_wall_watts']:.1f} W True Avg)"
        )
    print("  " + "-" * 76)
    print(
        f"  Live Burn Rate               : {cost['current_kwh_per_hour']:.4f} kWh/hr  |  "
        f"Rs {cost['cost_per_hour_inr']:.2f}/hr (${cost['cost_per_hour_usd']:.4f}/hr)  |  "
        f"CO2: {cost['co2_grams_per_hour']:.1f} g/hr"
    )
    print(
        f"  Projected 8h/day Work Usage  : {cost['daily_8h_kwh']:.3f} kWh/day (Rs {cost['daily_8h_cost_inr']:.2f}/day)  ->  "
        f"{cost['monthly_8h_per_day_kwh']:.2f} kWh/month (Rs {cost['monthly_8h_cost_inr']:.2f} / ${cost['monthly_8h_cost_usd']:.2f})"
    )
    print(
        f"  Projected 24/7 Continuous    : {cost['daily_24h_kwh']:.3f} kWh/day (Rs {cost['daily_24h_cost_inr']:.2f}/day)  ->  "
        f"{cost['monthly_24x7_kwh']:.2f} kWh/month (Rs {cost['monthly_24x7_cost_inr']:.2f} / ${cost['monthly_24x7_cost_usd']:.2f})"
    )

    if bat:
        print("\n" + "=" * 80)
        print("  3. ACPI SMART BATTERY TELEMETRY & HEALTH")
        print("=" * 80)
        print(f"  Power Source & Flow          : {bat['status_text']}")
        print(
            f"  Stored Energy & Voltage      : {bat['current_capacity_wh']:.2f} / {bat['full_charged_capacity_wh']:.2f} Wh "
            f"({bat['charge_percent']:.1f}%)  |  Terminal Voltage: {bat['voltage_v']:.3f} V"
        )
        print(
            f"  Battery Health & Cycles      : {bat['health_percent']:.1f}% Health ({bat['wear_percent']:.1f}% Wear)  |  "
            f"Design: {bat['design_capacity_wh']:.2f} Wh -> Full: {bat['full_charged_capacity_wh']:.2f} Wh  |  "
            f"Cycles: {bat['cycle_count']} ({bat['chemistry']})"
        )

    print("\n" + "=" * 80)
    print("  4. TOP APPLICATIONS BY LIVE POWER DRAW (CPU + GPU WATTS)")
    print("=" * 80)
    print(
        f"  {'Application':<26} {'Procs':>5} {'Total Power':>13} {'CPU Power':>12} {'GPU Power':>12} {'Phys RAM':>12}"
    )
    print("  " + "-" * 76)
    for app in data["top_applications_by_power"]:
        print(
            f"  {app['name'][:26]:<26} {app['procs']:>5d} "
            f"{app['total_watts']:>10.2f} W "
            f"{app['cpu_watts']:>9.2f} W "
            f"{app['gpu_watts']:>9.2f} W "
            f"{app['ram_mib']:>8.1f} MiB"
        )
    print("=" * 80)


def main():
    parser = argparse.ArgumentParser(
        description="Get precise hardware power draw (Watts), cumulative energy (Wh/kWh), battery health, and electricity cost."
    )
    parser.add_argument(
        "--sample",
        type=float,
        default=0.5,
        help="Sampling window in seconds for RAPL and process power delta (default: 0.5).",
    )
    parser.add_argument(
        "--rate-inr",
        type=float,
        default=8.0,
        help="Electricity tariff in INR per kWh (default: 8.0).",
    )
    parser.add_argument(
        "--rate-usd",
        type=float,
        default=0.15,
        help="Electricity tariff in USD per kWh (default: 0.15).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output all metrics as JSON.",
    )
    args = parser.parse_args()

    data = collect_electricity_usage(
        sample_seconds=max(0.15, args.sample),
        rate_inr_per_kwh=args.rate_inr,
        rate_usd_per_kwh=args.rate_usd,
    )
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print_report(data)


if __name__ == "__main__":
    main()
