"""Precise Windows hardware & resource usage inspector (GPU, RAM, CPU, Disk, Processes).

Why naive resource scripts report inaccurate numbers on Windows 11:
1. GPU VRAM 4 GB cap: WMI `Win32_VideoController.AdapterRAM` is a 32-bit uint
   and caps at 4 GiB (reporting 4 GB for an 8 GB RTX 4060) while missing
   integrated GPU shared memory and per-engine 3D/Compute/Video utilization.
2. Per-process GPU memory on Windows WDDM: `nvmlDeviceGetGraphicsRunningProcesses`
   returns `NVML_VALUE_NOT_AVAILABLE` (-1) for per-process bytes because the
   Windows kernel (`Dxgkrnl.sys`) owns WDDM memory accounting. Combining
   `dxgi.dll` (64-bit adapter descriptions + LUIDs), `nvml.dll` (NVIDIA die
   sensors, clocks, power, P-state, physical FB VRAM), and `pdh.dll` (`\\GPU
   Adapter Memory(*)`, `\\GPU Process Memory(*)`, `\\GPU Engine(*)`) gives exact
   numbers for both dGPU and iGPU.
3. RAM & Protected System Processes: `OpenProcess` fails on protected/system
   processes like `Memory Compression` and `dwm.exe`, and `WorkingSetSize`
   double-counts shared DLLs across multi-process apps. Calling
   `ntdll.NtQuerySystemInformation(SystemProcessInformation=5)` reads
   `WorkingSetPrivateSize` (the exact "Memory" column in Windows Task Manager),
   `PrivatePageCount` (Commit Size), and CPU kernel/user ticks for every
   process on the system without needing Administrator privileges.
"""

import argparse
from collections import defaultdict
import ctypes
from ctypes import wintypes
import json
import os
import re
import sys
import time
import winreg


# ---------------------------------------------------------------------------
# Win32 / NT / DXGI / PDH / NVML struct definitions
# ---------------------------------------------------------------------------


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", wintypes.DWORD),
        ("ProcessCount", wintypes.DWORD),
        ("ThreadCount", wintypes.DWORD),
    ]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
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


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", wintypes.WCHAR * 128),
        ("VendorId", wintypes.UINT),
        ("DeviceId", wintypes.UINT),
        ("SubSysId", wintypes.UINT),
        ("Revision", wintypes.UINT),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", LUID),
        ("Flags", wintypes.UINT),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class PDH_FMT_COUNTERVALUE_DOUBLE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class PDH_FMT_COUNTERVALUE_ITEM_DOUBLE_W(ctypes.Structure):
    _fields_ = [
        ("szName", wintypes.LPCWSTR),
        ("FmtValue", PDH_FMT_COUNTERVALUE_DOUBLE),
    ]


class PDH_FMT_COUNTERVALUE_LARGE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("largeValue", ctypes.c_longlong)]


class PDH_FMT_COUNTERVALUE_ITEM_LARGE_W(ctypes.Structure):
    _fields_ = [
        ("szName", wintypes.LPCWSTR),
        ("FmtValue", PDH_FMT_COUNTERVALUE_LARGE),
    ]


PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_LARGE = 0x00000400
DXGI_ADAPTER_FLAG_SOFTWARE = 2


# ---------------------------------------------------------------------------
# Process & CPU Kernel Snapshot (ntdll.NtQuerySystemInformation)
# ---------------------------------------------------------------------------


def query_nt_processes():
    """Returns dict of pid -> process metrics using NtQuerySystemInformation(5)."""
    ntdll = ctypes.WinDLL("ntdll.dll")
    buf_len = wintypes.ULONG(1024 * 1024)
    while True:
        buf = (ctypes.c_byte * buf_len.value)()
        status = ntdll.NtQuerySystemInformation(
            5, buf, buf_len.value, ctypes.byref(buf_len)
        )
        if status == 0:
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
            "pid": pid,
            "name": name,
            "threads": int(spi.NumberOfThreads),
            "handles": int(spi.HandleCount),
            "private_ws_bytes": max(0, int(spi.WorkingSetPrivateSize)),
            "total_ws_bytes": max(0, int(spi.WorkingSetSize)),
            "commit_bytes": max(0, int(spi.PrivatePageCount)),
            "cpu_ticks": int(spi.UserTime) + int(spi.KernelTime),
            "kernel_ticks": int(spi.KernelTime),
            "user_ticks": int(spi.UserTime),
        }
        if spi.NextEntryOffset == 0:
            break
        offset += spi.NextEntryOffset
    return procs


# ---------------------------------------------------------------------------
# RAM & Virtual Memory Breakdown
# ---------------------------------------------------------------------------


def get_ram_metrics(nt_procs):
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi

    ms = MEMORYSTATUSEX(dwLength=ctypes.sizeof(MEMORYSTATUSEX))
    k32.GlobalMemoryStatusEx(ctypes.byref(ms))

    pi = PERFORMANCE_INFORMATION(cb=ctypes.sizeof(PERFORMANCE_INFORMATION))
    psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb)
    page_size = int(pi.PageSize)

    installed_kb = ctypes.c_ulonglong(0)
    k32.GetPhysicallyInstalledSystemMemory(ctypes.byref(installed_kb))
    installed_bytes = int(installed_kb.value) * 1024 if installed_kb.value else int(ms.ullTotalPhys)

    total_phys = int(ms.ullTotalPhys)
    avail_phys = int(ms.ullAvailPhys)
    used_phys = max(0, total_phys - avail_phys)
    hw_reserved = max(0, installed_bytes - total_phys)

    cached_bytes = int(pi.SystemCache) * page_size
    commit_total = int(pi.CommitTotal) * page_size
    commit_limit = int(pi.CommitLimit) * page_size
    commit_peak = int(pi.CommitPeak) * page_size
    pagefile_total = max(0, commit_limit - total_phys)
    pagefile_estimated_used = max(0, commit_total - used_phys)

    kernel_paged = int(pi.KernelPaged) * page_size
    kernel_nonpaged = int(pi.KernelNonpaged) * page_size

    mem_compression_bytes = 0
    for p in nt_procs.values():
        if p["name"] == "Memory Compression":
            mem_compression_bytes = p["private_ws_bytes"]
            break

    gib = 1024 ** 3
    mib = 1024 ** 2
    return {
        "installed_gib": round(installed_bytes / gib, 2),
        "hardware_reserved_gib": round(hw_reserved / gib, 2),
        "usable_total_gib": round(total_phys / gib, 2),
        "in_use_gib": round(used_phys / gib, 2),
        "available_gib": round(avail_phys / gib, 2),
        "usage_percent": round((used_phys / total_phys) * 100.0, 1) if total_phys else 0.0,
        "cached_gib": round(cached_bytes / gib, 2),
        "memory_compression_mib": round(mem_compression_bytes / mib, 1),
        "commit_used_gib": round(commit_total / gib, 2),
        "commit_limit_gib": round(commit_limit / gib, 2),
        "commit_peak_gib": round(commit_peak / gib, 2),
        "commit_percent": round((commit_total / commit_limit) * 100.0, 1) if commit_limit else 0.0,
        "pagefile_size_gib": round(pagefile_total / gib, 2),
        "pagefile_spill_gib": round(pagefile_estimated_used / gib, 2),
        "kernel_paged_mib": round(kernel_paged / mib, 1),
        "kernel_nonpaged_mib": round(kernel_nonpaged / mib, 1),
        "process_count": int(pi.ProcessCount),
        "thread_count": int(pi.ThreadCount),
        "handle_count": int(pi.HandleCount),
    }


# ---------------------------------------------------------------------------
# DXGI + NVML GPU Discovery & Hardware Telemetry
# ---------------------------------------------------------------------------


def enumerate_dxgi_adapters():
    """Enumerates physical GPUs via dxgi.dll with 64-bit VRAM budgets and LUIDs."""
    IID_IDXGIFactory1 = GUID(
        0x770AAE78,
        0xF26F,
        0x4DBA,
        (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
    )
    try:
        dxgi = ctypes.WinDLL("dxgi.dll")
    except OSError:
        return {}

    p_factory = ctypes.c_void_p()
    if dxgi.CreateDXGIFactory1(ctypes.byref(IID_IDXGIFactory1), ctypes.byref(p_factory)) != 0:
        return {}

    vtable = ctypes.cast(
        p_factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
    ).contents
    enum_adapters1 = ctypes.WINFUNCTYPE(
        ctypes.c_long,
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
    )(vtable[12])

    adapters = {}
    idx = 0
    while True:
        p_adapter = ctypes.c_void_p()
        if enum_adapters1(p_factory, idx, ctypes.byref(p_adapter)) != 0:
            break
        avtable = ctypes.cast(
            p_adapter, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
        ).contents
        get_desc1 = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(DXGI_ADAPTER_DESC1)
        )(avtable[10])
        desc = DXGI_ADAPTER_DESC1()
        if get_desc1(p_adapter, ctypes.byref(desc)) == 0:
            if not (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE):
                luid_key = f"luid_0x{desc.AdapterLuid.HighPart & 0xFFFFFFFF:08X}_0x{desc.AdapterLuid.LowPart:08X}".lower()
                adapters[luid_key] = {
                    "dxgi_index": idx,
                    "name": desc.Description.strip(),
                    "vendor_id": f"0x{desc.VendorId:04X}",
                    "device_id": f"0x{desc.DeviceId:04X}",
                    "luid": luid_key,
                    "dxgi_dedicated_vram_mib": round(
                        int(desc.DedicatedVideoMemory) / (1024 ** 2), 1
                    ),
                    "dxgi_shared_system_mib": round(
                        int(desc.SharedSystemMemory) / (1024 ** 2), 1
                    ),
                }
        idx += 1
    return adapters


def query_nvml_gpus():
    """Queries NVIDIA GPU sensors directly from nvml.dll via ctypes."""
    try:
        nvml = ctypes.WinDLL("nvml.dll")
    except OSError:
        return []

    if nvml.nvmlInit_v2() != 0:
        return []

    class nvmlMemory_t(ctypes.Structure):
        _fields_ = [
            ("total", ctypes.c_ulonglong),
            ("free", ctypes.c_ulonglong),
            ("used", ctypes.c_ulonglong),
        ]

    class nvmlUtilization_t(ctypes.Structure):
        _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

    class nvmlProcessInfo_v2_t(ctypes.Structure):
        _fields_ = [
            ("pid", ctypes.c_uint),
            ("usedGpuMemory", ctypes.c_ulonglong),
            ("gpuInstanceId", ctypes.c_uint),
            ("computeInstanceId", ctypes.c_uint),
        ]

    gpus = []
    try:
        drv_buf = ctypes.create_string_buffer(80)
        driver_ver = (
            drv_buf.value.decode("utf-8", "ignore")
            if nvml.nvmlSystemGetDriverVersion(drv_buf, 80) == 0
            else "Unknown"
        )
        cuda_int = ctypes.c_int(0)
        cuda_ver = (
            f"{cuda_int.value // 1000}.{(cuda_int.value % 1000) // 10}"
            if nvml.nvmlSystemGetCudaDriverVersion_v2(ctypes.byref(cuda_int)) == 0
            else "Unknown"
        )

        count = ctypes.c_uint(0)
        nvml.nvmlDeviceGetCount_v2(ctypes.byref(count))

        for i in range(count.value):
            h = ctypes.c_void_p()
            if nvml.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(h)) != 0:
                continue

            name_buf = ctypes.create_string_buffer(96)
            nvml.nvmlDeviceGetName(h, name_buf, 96)
            name = name_buf.value.decode("utf-8", "ignore")

            mem = nvmlMemory_t()
            nvml.nvmlDeviceGetMemoryInfo(h, ctypes.byref(mem))

            util = nvmlUtilization_t()
            nvml.nvmlDeviceGetUtilizationRates(h, ctypes.byref(util))

            temp = ctypes.c_uint(0)
            nvml.nvmlDeviceGetTemperature(h, 0, ctypes.byref(temp))

            power_mw = ctypes.c_uint(0)
            has_power = nvml.nvmlDeviceGetPowerUsage(h, ctypes.byref(power_mw)) == 0

            pstate = ctypes.c_uint(0)
            nvml.nvmlDeviceGetPerformanceState(h, ctypes.byref(pstate))

            clk_gfx = ctypes.c_uint(0)
            clk_mem = ctypes.c_uint(0)
            max_gfx = ctypes.c_uint(0)
            max_mem = ctypes.c_uint(0)
            nvml.nvmlDeviceGetClockInfo(h, 0, ctypes.byref(clk_gfx))
            nvml.nvmlDeviceGetClockInfo(h, 2, ctypes.byref(clk_mem))
            nvml.nvmlDeviceGetMaxClockInfo(h, 0, ctypes.byref(max_gfx))
            nvml.nvmlDeviceGetMaxClockInfo(h, 2, ctypes.byref(max_mem))

            pcie_gen = ctypes.c_uint(0)
            pcie_width = ctypes.c_uint(0)
            nvml.nvmlDeviceGetCurrPcieLinkGeneration(h, ctypes.byref(pcie_gen))
            nvml.nvmlDeviceGetCurrPcieLinkWidth(h, ctypes.byref(pcie_width))

            dec_util = ctypes.c_uint(0)
            enc_util = ctypes.c_uint(0)
            samp_period = ctypes.c_uint(0)
            nvml.nvmlDeviceGetDecoderUtilization(
                h, ctypes.byref(dec_util), ctypes.byref(samp_period)
            )
            nvml.nvmlDeviceGetEncoderUtilization(
                h, ctypes.byref(enc_util), ctypes.byref(samp_period)
            )

            active_pids = set()
            for fn_name in (
                "nvmlDeviceGetGraphicsRunningProcesses_v2",
                "nvmlDeviceGetComputeRunningProcesses_v2",
            ):
                fn = getattr(nvml, fn_name, None)
                if not fn:
                    continue
                p_cnt = ctypes.c_uint(0)
                fn(h, ctypes.byref(p_cnt), None)
                if p_cnt.value > 0:
                    arr = (nvmlProcessInfo_v2_t * p_cnt.value)()
                    if fn(h, ctypes.byref(p_cnt), arr) == 0:
                        for item in arr:
                            active_pids.add(int(item.pid))

            mib = 1024 ** 2
            gpus.append(
                {
                    "nvml_index": i,
                    "name": name,
                    "driver_version": driver_ver,
                    "cuda_version": cuda_ver,
                    "core_util_percent": int(util.gpu),
                    "memory_bus_util_percent": int(util.memory),
                    "decoder_util_percent": int(dec_util.value),
                    "encoder_util_percent": int(enc_util.value),
                    "vram_used_mib": round(mem.used / mib, 1),
                    "vram_free_mib": round(mem.free / mib, 1),
                    "vram_total_mib": round(mem.total / mib, 1),
                    "vram_percent": round((mem.used / mem.total) * 100.0, 1)
                    if mem.total
                    else 0.0,
                    "temperature_c": int(temp.value),
                    "power_watts": round(power_mw.value / 1000.0, 2) if has_power else None,
                    "pstate": f"P{pstate.value}",
                    "clock_graphics_mhz": int(clk_gfx.value),
                    "clock_graphics_max_mhz": int(max_gfx.value),
                    "clock_memory_mhz": int(clk_mem.value),
                    "clock_memory_max_mhz": int(max_mem.value),
                    "pcie_link": f"Gen {pcie_gen.value} x{pcie_width.value}",
                    "active_pids": sorted(active_pids),
                }
            )
    finally:
        nvml.nvmlShutdown()
    return gpus


# ---------------------------------------------------------------------------
# PDH Counter Sampling (CPU Utility, GPU Engines, WDDM Memory, Disk I/O)
# ---------------------------------------------------------------------------


def _pdh_get_large_array(pdh, h_counter):
    buf_size = wintypes.DWORD(0)
    item_count = wintypes.DWORD(0)
    pdh.PdhGetFormattedCounterArrayW(
        h_counter, PDH_FMT_LARGE, ctypes.byref(buf_size), ctypes.byref(item_count), None
    )
    if buf_size.value == 0:
        return []
    buf = (ctypes.c_byte * buf_size.value)()
    if (
        pdh.PdhGetFormattedCounterArrayW(
            h_counter,
            PDH_FMT_LARGE,
            ctypes.byref(buf_size),
            ctypes.byref(item_count),
            buf,
        )
        != 0
    ):
        return []
    items = ctypes.cast(buf, ctypes.POINTER(PDH_FMT_COUNTERVALUE_ITEM_LARGE_W))
    return [
        (items[i].szName, int(items[i].FmtValue.largeValue))
        for i in range(item_count.value)
        if items[i].szName
    ]


def _pdh_get_double_array(pdh, h_counter):
    buf_size = wintypes.DWORD(0)
    item_count = wintypes.DWORD(0)
    pdh.PdhGetFormattedCounterArrayW(
        h_counter,
        PDH_FMT_DOUBLE,
        ctypes.byref(buf_size),
        ctypes.byref(item_count),
        None,
    )
    if buf_size.value == 0:
        return []
    buf = (ctypes.c_byte * buf_size.value)()
    if (
        pdh.PdhGetFormattedCounterArrayW(
            h_counter,
            PDH_FMT_DOUBLE,
            ctypes.byref(buf_size),
            ctypes.byref(item_count),
            buf,
        )
        != 0
    ):
        return []
    items = ctypes.cast(buf, ctypes.POINTER(PDH_FMT_COUNTERVALUE_ITEM_DOUBLE_W))
    return [
        (items[i].szName, float(items[i].FmtValue.doubleValue))
        for i in range(item_count.value)
        if items[i].szName
    ]


def _pdh_get_double(pdh, h_counter):
    val = PDH_FMT_COUNTERVALUE_DOUBLE()
    if (
        pdh.PdhGetFormattedCounterValue(
            h_counter, PDH_FMT_DOUBLE, None, ctypes.byref(val)
        )
        == 0
    ):
        return float(val.doubleValue)
    return 0.0


def sample_system_and_wddm(sample_seconds=0.35):
    """Samples PDH counters and NT process snapshots simultaneously over `sample_seconds`."""
    pdh = ctypes.WinDLL("pdh.dll")
    h_query = wintypes.HANDLE()
    pdh.PdhOpenQueryW(None, 0, ctypes.byref(h_query))

    def add_counter(path):
        hc = wintypes.HANDLE()
        pdh.PdhAddEnglishCounterW(h_query, path, 0, ctypes.byref(hc))
        return hc

    h_cpu_util = add_counter(r"\Processor Information(_Total)\% Processor Utility")
    h_cpu_perf = add_counter(r"\Processor Information(_Total)\% Processor Performance")
    h_cpu_time = add_counter(r"\Processor(_Total)\% Processor Time")
    h_disk_read = add_counter(r"\PhysicalDisk(_Total)\Disk Read Bytes/sec")
    h_disk_write = add_counter(r"\PhysicalDisk(_Total)\Disk Write Bytes/sec")
    h_disk_idle = add_counter(r"\PhysicalDisk(_Total)\% Idle Time")
    h_gpu_ada_ded = add_counter(r"\GPU Adapter Memory(*)\Dedicated Usage")
    h_gpu_ada_shr = add_counter(r"\GPU Adapter Memory(*)\Shared Usage")
    h_gpu_proc_ded = add_counter(r"\GPU Process Memory(*)\Dedicated Usage")
    h_gpu_proc_shr = add_counter(r"\GPU Process Memory(*)\Shared Usage")
    h_gpu_eng = add_counter(r"\GPU Engine(*)\Utilization Percentage")

    # Baseline snapshot
    pdh.PdhCollectQueryData(h_query)
    procs_t0 = query_nt_processes()
    t0 = time.perf_counter()

    time.sleep(sample_seconds)

    # Second snapshot
    pdh.PdhCollectQueryData(h_query)
    procs_t1 = query_nt_processes()
    dt = max(1e-4, time.perf_counter() - t0)

    try:
        cpu_utility = min(100.0, max(0.0, _pdh_get_double(pdh, h_cpu_util)))
        cpu_perf = max(0.0, _pdh_get_double(pdh, h_cpu_perf))
        cpu_active = min(100.0, max(0.0, _pdh_get_double(pdh, h_cpu_time)))
        disk_read_bps = max(0.0, _pdh_get_double(pdh, h_disk_read))
        disk_write_bps = max(0.0, _pdh_get_double(pdh, h_disk_write))
        disk_busy_pct = min(100.0, max(0.0, 100.0 - _pdh_get_double(pdh, h_disk_idle)))

        adapter_ded = {}
        for name, val in _pdh_get_large_array(pdh, h_gpu_ada_ded):
            m = re.search(r"(luid_0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)", name)
            if m:
                adapter_ded[m.group(1).lower()] = val

        adapter_shr = {}
        for name, val in _pdh_get_large_array(pdh, h_gpu_ada_shr):
            m = re.search(r"(luid_0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)", name)
            if m:
                adapter_shr[m.group(1).lower()] = val

        # Per-process GPU memory: pid -> {luid -> {"dedicated": bytes, "shared": bytes}}
        proc_gpu_mem = defaultdict(lambda: defaultdict(lambda: {"dedicated": 0, "shared": 0}))
        for name, val in _pdh_get_large_array(pdh, h_gpu_proc_ded):
            if val <= 0:
                continue
            m = re.search(r"pid_(\d+)_(luid_0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)", name)
            if m:
                proc_gpu_mem[int(m.group(1))][m.group(2).lower()]["dedicated"] += val

        for name, val in _pdh_get_large_array(pdh, h_gpu_proc_shr):
            if val <= 0:
                continue
            m = re.search(r"pid_(\d+)_(luid_0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)", name)
            if m:
                proc_gpu_mem[int(m.group(1))][m.group(2).lower()]["shared"] += val

        # GPU Engine Utilization: per-adapter engine breakdown + per-process GPU %
        adapter_engines = defaultdict(lambda: defaultdict(float))
        proc_gpu_util = defaultdict(lambda: defaultdict(float))
        for name, val in _pdh_get_double_array(pdh, h_gpu_eng):
            if val <= 0.0:
                continue
            m = re.search(
                r"pid_(\d+)_(luid_0x[0-9a-fA-F]+_0x[0-9a-fA-F]+)_phys_\d+_eng_\d+_engtype_(.+)$",
                name,
            )
            if m:
                pid = int(m.group(1))
                luid = m.group(2).lower()
                eng_type = m.group(3)
                adapter_engines[luid][eng_type] += val
                proc_gpu_util[pid][luid] += val
    finally:
        pdh.PdhCloseQuery(h_query)

    # Calculate per-process CPU % from NT kernel ticks (100ns units)
    logical_cpus = max(1, os.cpu_count() or 1)
    total_window_ticks = dt * 1e7 * logical_cpus
    for pid, p1 in procs_t1.items():
        if pid == 0:
            p1["cpu_percent"] = 0.0
            continue
        p0 = procs_t0.get(pid)
        if p0:
            delta_ticks = max(0, p1["cpu_ticks"] - p0["cpu_ticks"])
            p1["cpu_percent"] = round((delta_ticks / total_window_ticks) * 100.0, 2)
        else:
            p1["cpu_percent"] = 0.0

    return {
        "cpu_utility_percent": round(cpu_utility, 1),
        "cpu_active_percent": round(cpu_active, 1),
        "cpu_turbo_performance_percent": round(cpu_perf, 1),
        "disk_read_mbs": round(disk_read_bps / (1024 ** 2), 2),
        "disk_write_mbs": round(disk_write_bps / (1024 ** 2), 2),
        "disk_active_percent": round(disk_busy_pct, 1),
        "adapter_dedicated_bytes": adapter_ded,
        "adapter_shared_bytes": adapter_shr,
        "adapter_engines": {
            k: {ek: round(min(100.0, ev), 1) for ek, ev in sorted(v.items(), key=lambda x: x[1], reverse=True)}
            for k, v in adapter_engines.items()
        },
        "proc_gpu_mem": proc_gpu_mem,
        "proc_gpu_util": proc_gpu_util,
        "processes": procs_t1,
    }


# ---------------------------------------------------------------------------
# CPU, Disks, and Battery Helpers
# ---------------------------------------------------------------------------


def get_cpu_info(pdh_data):
    cpu_name = "Unknown CPU"
    base_mhz = 0
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ) as k:
            cpu_name, _ = winreg.QueryValueEx(k, "ProcessorNameString")
            base_mhz, _ = winreg.QueryValueEx(k, "~MHz")
    except OSError:
        pass

    logical_cpus = os.cpu_count() or 1
    perf_pct = pdh_data["cpu_turbo_performance_percent"] or 100.0
    effective_ghz = round((base_mhz * (perf_pct / 100.0)) / 1000.0, 2) if base_mhz else None
    uptime_sec = ctypes.windll.kernel32.GetTickCount64() / 1000.0

    return {
        "model": cpu_name.strip(),
        "logical_processors": logical_cpus,
        "base_clock_ghz": round(base_mhz / 1000.0, 2) if base_mhz else None,
        "effective_turbo_clock_ghz": effective_ghz,
        "utility_percent": pdh_data["cpu_utility_percent"],
        "active_time_percent": pdh_data["cpu_active_percent"],
        "uptime_hours": round(uptime_sec / 3600.0, 2),
    }


def get_storage_and_power(pdh_data):
    k32 = ctypes.windll.kernel32
    bitmask = k32.GetLogicalDrives()
    drives = []
    gib = 1024 ** 3
    for i in range(26):
        if not (bitmask & (1 << i)):
            continue
        drive = f"{chr(65 + i)}:\\"
        if k32.GetDriveTypeW(drive) != 3:  # DRIVE_FIXED
            continue
        free_avail = ctypes.c_ulonglong(0)
        total = ctypes.c_ulonglong(0)
        total_free = ctypes.c_ulonglong(0)
        if k32.GetDiskFreeSpaceExW(
            drive,
            ctypes.byref(free_avail),
            ctypes.byref(total),
            ctypes.byref(total_free),
        ):
            used = max(0, total.value - total_free.value)
            drives.append(
                {
                    "drive": drive,
                    "total_gib": round(total.value / gib, 2),
                    "used_gib": round(used / gib, 2),
                    "free_gib": round(total_free.value / gib, 2),
                    "usage_percent": round((used / total.value) * 100.0, 1)
                    if total.value
                    else 0.0,
                }
            )

    sps = SYSTEM_POWER_STATUS()
    power_info = None
    if k32.GetSystemPowerStatus(ctypes.byref(sps)):
        power_info = {
            "ac_plugged_in": sps.ACLineStatus == 1,
            "battery_percent": int(sps.BatteryLifePercent)
            if sps.BatteryLifePercent <= 100
            else None,
        }

    return {
        "drives": drives,
        "io": {
            "read_mbs": pdh_data["disk_read_mbs"],
            "write_mbs": pdh_data["disk_write_mbs"],
            "active_percent": pdh_data["disk_active_percent"],
        },
        "power": power_info,
    }


# ---------------------------------------------------------------------------
# Assemble Unified GPU + Process Attribution
# ---------------------------------------------------------------------------


def build_gpu_summary(dxgi_adapters, nvml_gpus, pdh_data):
    mib = 1024 ** 2
    gpus = []
    luid_to_label = {}

    for luid, dx in sorted(dxgi_adapters.items(), key=lambda x: x[1]["dxgi_index"]):
        name = dx["name"]
        wddm_ded_mib = round(pdh_data["adapter_dedicated_bytes"].get(luid, 0) / mib, 1)
        wddm_shr_mib = round(pdh_data["adapter_shared_bytes"].get(luid, 0) / mib, 1)
        engines = pdh_data["adapter_engines"].get(luid, {})
        # Task Manager reports the max utilization among a GPU's active engines
        peak_engine_pct = max(engines.values()) if engines else 0.0

        nv_match = None
        for nv in nvml_gpus:
            if nv["name"].lower() in name.lower() or name.lower() in nv["name"].lower():
                nv_match = nv
                break

        gpu_type = "Dedicated dGPU" if nv_match or "nvidia" in name.lower() else "Integrated iGPU"
        short_label = "dGPU (RTX 4060)" if nv_match else "iGPU (Intel UHD)"
        if nv_match:
            short_label = f"dGPU ({nv_match['name'].replace('NVIDIA GeForce ', '').replace(' Laptop GPU', '')})"
        elif "intel" in name.lower():
            short_label = f"iGPU ({name})"
        luid_to_label[luid] = short_label

        entry = {
            "name": name,
            "type": gpu_type,
            "luid": luid,
            "wddm_engine_peak_percent": round(peak_engine_pct, 1),
            "wddm_engines_percent": engines,
            "wddm_dedicated_used_mib": wddm_ded_mib,
            "wddm_dedicated_budget_mib": dx["dxgi_dedicated_vram_mib"],
            "wddm_shared_used_mib": wddm_shr_mib,
            "wddm_shared_budget_mib": dx["dxgi_shared_system_mib"],
        }
        if nv_match:
            entry["nvidia_hardware"] = nv_match
        gpus.append(entry)

    return gpus, luid_to_label


def build_top_processes(pdh_data, luid_to_label, top_n=10):
    mib = 1024 ** 2
    procs = pdh_data["processes"]
    proc_gpu_mem = pdh_data["proc_gpu_mem"]
    proc_gpu_util = pdh_data["proc_gpu_util"]

    # Enrich each process with its GPU memory and engine %
    for pid, p in procs.items():
        gpu_mem_by_luid = proc_gpu_mem.get(pid, {})
        gpu_util_by_luid = proc_gpu_util.get(pid, {})

        ded_total = sum(v["dedicated"] for v in gpu_mem_by_luid.values())
        shr_total = sum(v["shared"] for v in gpu_mem_by_luid.values())
        util_total = sum(gpu_util_by_luid.values())

        gpu_tags = []
        for luid in set(gpu_mem_by_luid.keys()) | set(gpu_util_by_luid.keys()):
            d_mib = gpu_mem_by_luid.get(luid, {}).get("dedicated", 0) / mib
            u_pct = gpu_util_by_luid.get(luid, 0.0)
            if d_mib >= 1.0 or u_pct >= 0.1:
                lbl = luid_to_label.get(luid, luid)
                gpu_tags.append(f"{lbl}: {d_mib:.0f}M/{u_pct:.1f}%")

        p["gpu_dedicated_bytes"] = ded_total
        p["gpu_shared_bytes"] = shr_total
        p["gpu_util_percent"] = round(min(100.0, util_total), 1)
        p["gpu_breakdown"] = ", ".join(gpu_tags)

    # 1. Group by Application Name (rolled-up multi-process apps like Chrome / VS Code / Antigravity)
    app_groups = defaultdict(
        lambda: {
            "name": "",
            "process_count": 0,
            "threads": 0,
            "private_ws_bytes": 0,
            "total_ws_bytes": 0,
            "commit_bytes": 0,
            "cpu_percent": 0.0,
            "gpu_dedicated_bytes": 0,
            "gpu_shared_bytes": 0,
            "gpu_util_percent": 0.0,
        }
    )
    for pid, p in procs.items():
        if pid == 0:
            continue
        g = app_groups[p["name"]]
        g["name"] = p["name"]
        g["process_count"] += 1
        g["threads"] += p["threads"]
        g["private_ws_bytes"] += p["private_ws_bytes"]
        g["total_ws_bytes"] += p["total_ws_bytes"]
        g["commit_bytes"] += p["commit_bytes"]
        g["cpu_percent"] += p["cpu_percent"]
        g["gpu_dedicated_bytes"] += p["gpu_dedicated_bytes"]
        g["gpu_shared_bytes"] += p["gpu_shared_bytes"]
        g["gpu_util_percent"] += p["gpu_util_percent"]

    top_apps_ram = sorted(
        app_groups.values(), key=lambda x: x["private_ws_bytes"], reverse=True
    )[:top_n]
    for g in top_apps_ram:
        g["private_ws_mib"] = round(g["private_ws_bytes"] / mib, 1)
        g["commit_mib"] = round(g["commit_bytes"] / mib, 1)
        g["gpu_dedicated_mib"] = round(g["gpu_dedicated_bytes"] / mib, 1)
        g["cpu_percent"] = round(g["cpu_percent"], 1)
        g["gpu_util_percent"] = round(min(100.0, g["gpu_util_percent"]), 1)

    # 2. Top individual GPU processes (sorted by Dedicated VRAM + GPU Engine %)
    gpu_procs = [
        p
        for p in procs.values()
        if p["gpu_dedicated_bytes"] > 1024 * 1024 or p["gpu_util_percent"] > 0.0
    ]
    gpu_procs.sort(
        key=lambda x: (x["gpu_util_percent"] > 0.5, x["gpu_dedicated_bytes"]),
        reverse=True,
    )
    top_gpu_procs = []
    for p in gpu_procs[:top_n]:
        top_gpu_procs.append(
            {
                "pid": p["pid"],
                "name": p["name"],
                "gpu_util_percent": p["gpu_util_percent"],
                "gpu_dedicated_mib": round(p["gpu_dedicated_bytes"] / mib, 1),
                "gpu_shared_mib": round(p["gpu_shared_bytes"] / mib, 1),
                "ram_private_ws_mib": round(p["private_ws_bytes"] / mib, 1),
                "gpu_breakdown": p["gpu_breakdown"],
            }
        )

    return top_apps_ram, top_gpu_procs


def collect_all_metrics(sample_seconds=0.35, top_n=10):
    dxgi_adapters = enumerate_dxgi_adapters()
    nvml_gpus = query_nvml_gpus()
    pdh_data = sample_system_and_wddm(sample_seconds=sample_seconds)
    cpu = get_cpu_info(pdh_data)
    ram = get_ram_metrics(pdh_data["processes"])
    gpus, luid_to_label = build_gpu_summary(dxgi_adapters, nvml_gpus, pdh_data)
    storage_power = get_storage_and_power(pdh_data)
    top_apps_ram, top_gpu_procs = build_top_processes(
        pdh_data, luid_to_label, top_n=top_n
    )

    return {
        "cpu": cpu,
        "ram": ram,
        "gpus": gpus,
        "storage_and_power": storage_power,
        "top_applications_by_ram": top_apps_ram,
        "top_processes_by_gpu": top_gpu_procs,
    }


# ---------------------------------------------------------------------------
# Formatted Console Report
# ---------------------------------------------------------------------------


def _bar(percent, width=22):
    filled = int(round((max(0.0, min(100.0, percent)) / 100.0) * width))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def print_report(data):
    cpu = data["cpu"]
    ram = data["ram"]
    gpus = data["gpus"]
    sp = data["storage_and_power"]

    print("=" * 82)
    print("  1. CPU & KERNEL SCHEDULER")
    print("=" * 82)
    print(f"  Processor          : {cpu['model']} ({cpu['logical_processors']} Logical Threads)")
    print(
        f"  CPU Utilization    : {_bar(cpu['utility_percent'])} {cpu['utility_percent']:5.1f}% Task Manager Utility  "
        f"({cpu['active_time_percent']:.1f}% Raw Active)"
    )
    if cpu["base_clock_ghz"] and cpu["effective_turbo_clock_ghz"]:
        print(
            f"  Clock Speed        : {cpu['effective_turbo_clock_ghz']:.2f} GHz Live Effective Turbo  "
            f"(Base: {cpu['base_clock_ghz']:.2f} GHz)  |  Uptime: {cpu['uptime_hours']:.1f}h"
        )
    print(
        f"  Kernel Objects     : {ram['process_count']} Processes  |  "
        f"{ram['thread_count']} Threads  |  {ram['handle_count']} Handles"
    )

    print("\n" + "=" * 82)
    print("  2. PHYSICAL RAM & VIRTUAL COMMIT MEMORY")
    print("=" * 82)
    print(
        f"  Installed DIMM RAM : {ram['installed_gib']:.2f} GiB Total  "
        f"->  {ram['usable_total_gib']:.2f} GiB OS Usable  "
        f"({ram['hardware_reserved_gib']:.2f} GiB Hardware/BIOS/iGPU Reserved)"
    )
    print(
        f"  Physical RAM Used  : {_bar(ram['usage_percent'])} {ram['usage_percent']:5.1f}%  "
        f"({ram['in_use_gib']:.2f} / {ram['usable_total_gib']:.2f} GiB  |  Available: {ram['available_gib']:.2f} GiB)"
    )
    print(
        f"  Virtual Committed  : {_bar(ram['commit_percent'])} {ram['commit_percent']:5.1f}%  "
        f"({ram['commit_used_gib']:.2f} / {ram['commit_limit_gib']:.2f} GiB  |  Peak: {ram['commit_peak_gib']:.2f} GiB)"
    )
    print(
        f"  Memory Internals   : Standby/Cache: {ram['cached_gib']:.2f} GiB  |  "
        f"Compressed RAM: {ram['memory_compression_mib']:.0f} MiB  |  "
        f"Pagefile Spill: ~{ram['pagefile_spill_gib']:.2f} GiB"
    )
    print(
        f"  Kernel Pools       : Paged Pool: {ram['kernel_paged_mib']:.1f} MiB  |  "
        f"Non-Paged Pool: {ram['kernel_nonpaged_mib']:.1f} MiB"
    )

    print("\n" + "=" * 82)
    print("  3. GPUs (DEDICATED dGPU + INTEGRATED iGPU)")
    print("=" * 82)
    for idx, g in enumerate(gpus):
        if idx > 0:
            print("-" * 82)
        nv = g.get("nvidia_hardware")
        print(f"  GPU #{idx} ({g['type']}) : {g['name']}")
        if nv:
            print(
                f"  Driver / Bus       : NVIDIA {nv['driver_version']} (CUDA {nv['cuda_version']})  |  "
                f"PCIe {nv['pcie_link']}  |  State: {nv['pstate']}"
            )
            print(
                f"  Core & Bus Load    : {_bar(nv['core_util_percent'])} {nv['core_util_percent']:5.1f}% GPU Core  |  "
                f"Mem Bus: {nv['memory_bus_util_percent']}%  |  "
                f"WDDM Peak Engine: {g['wddm_engine_peak_percent']:.1f}%"
            )
            print(
                f"  Dedicated VRAM     : {_bar(nv['vram_percent'])} {nv['vram_percent']:5.1f}%  "
                f"({nv['vram_used_mib']:.1f} / {nv['vram_total_mib']:.1f} MiB Physical FB  |  "
                f"Free: {nv['vram_free_mib']:.1f} MiB)"
            )
            print(
                f"  WDDM GPU Memory    : Dedicated: {g['wddm_dedicated_used_mib']:.1f} MiB  |  "
                f"Shared System RAM: {g['wddm_shared_used_mib']:.1f} / {g['wddm_shared_budget_mib']:.0f} MiB"
            )
            pwr_str = f"{nv['power_watts']:.2f} W" if nv["power_watts"] is not None else "N/A"
            print(
                f"  Thermals & Clocks  : Temp: {nv['temperature_c']} C  |  Power: {pwr_str}  |  "
                f"Core: {nv['clock_graphics_mhz']}/{nv['clock_graphics_max_mhz']} MHz  |  "
                f"Mem: {nv['clock_memory_mhz']}/{nv['clock_memory_max_mhz']} MHz"
            )
        else:
            shr_pct = (
                (g["wddm_shared_used_mib"] / g["wddm_shared_budget_mib"]) * 100.0
                if g["wddm_shared_budget_mib"]
                else 0.0
            )
            print(
                f"  WDDM Engine Load   : {_bar(g['wddm_engine_peak_percent'])} {g['wddm_engine_peak_percent']:5.1f}% Peak Engine"
            )
            print(
                f"  iGPU Shared Memory : {_bar(shr_pct)} {shr_pct:5.1f}%  "
                f"({g['wddm_shared_used_mib']:.1f} / {g['wddm_shared_budget_mib']:.0f} MiB Shared  +  "
                f"{g['wddm_dedicated_used_mib']:.1f} MiB Dedicated Carve-out)"
            )

        if g["wddm_engines_percent"]:
            eng_str = "  |  ".join(
                f"{k}: {v:.1f}%" for k, v in g["wddm_engines_percent"].items()
            )
            print(f"  Active GPU Engines : {eng_str}")

    print("\n" + "=" * 82)
    print("  4. STORAGE DRIVES, LIVE DISK I/O & POWER")
    print("=" * 82)
    for d in sp["drives"]:
        print(
            f"  Drive {d['drive']:12s} : {_bar(d['usage_percent'])} {d['usage_percent']:5.1f}%  "
            f"({d['used_gib']:.2f} / {d['total_gib']:.2f} GiB used  |  Free: {d['free_gib']:.2f} GiB)"
        )
    io = sp["io"]
    pwr = sp["power"]
    pwr_txt = ""
    if pwr:
        ac_txt = "AC Plugged In" if pwr["ac_plugged_in"] else "On Battery"
        bat_txt = f" ({pwr['battery_percent']}%)" if pwr["battery_percent"] is not None else ""
        pwr_txt = f"  |  Power: {ac_txt}{bat_txt}"
    print(
        f"  Live Disk I/O      : Read {io['read_mbs']:.2f} MB/s  |  "
        f"Write {io['write_mbs']:.2f} MB/s  |  Disk Busy: {io['active_percent']:.1f}%{pwr_txt}"
    )

    print("\n" + "=" * 82)
    print("  5. TOP APPLICATIONS BY PHYSICAL RAM (PRIVATE WORKING SET + COMMIT + CPU + VRAM)")
    print("=" * 82)
    print(
        f"  {'Application':<26} {'Procs':>5} {'Physical RAM':>13} {'Commit (Swap)':>14} {'CPU %':>8} {'GPU VRAM':>11} {'GPU %':>7}"
    )
    print("  " + "-" * 78)
    for app in data["top_applications_by_ram"]:
        print(
            f"  {app['name'][:26]:<26} {app['process_count']:>5d} "
            f"{app['private_ws_mib']:>9.1f} MiB "
            f"{app['commit_mib']:>10.1f} MiB "
            f"{app['cpu_percent']:>7.1f}% "
            f"{app['gpu_dedicated_mib']:>7.1f} MiB "
            f"{app['gpu_util_percent']:>6.1f}%"
        )

    print("\n" + "=" * 82)
    print("  6. TOP GPU PROCESSES (PER-ADAPTER DEDICATED VRAM, SHARED VRAM & ENGINE %)")
    print("=" * 82)
    print(
        f"  {'PID':>6}  {'Process':<23} {'GPU %':>7} {'Dedicated VRAM':>15} {'Shared GPU':>12}  {'Adapter Breakdown'}"
    )
    print("  " + "-" * 78)
    for gp in data["top_processes_by_gpu"]:
        print(
            f"  {gp['pid']:>6d}  {gp['name'][:23]:<23} "
            f"{gp['gpu_util_percent']:>6.1f}% "
            f"{gp['gpu_dedicated_mib']:>11.1f} MiB "
            f"{gp['gpu_shared_mib']:>8.1f} MiB  "
            f"{gp['gpu_breakdown']}"
        )
    print("=" * 82)


def main():
    parser = argparse.ArgumentParser(
        description="Get precise GPU (dGPU + iGPU), RAM, Virtual Commit, CPU, Disk, and Per-Process usage."
    )
    parser.add_argument(
        "--sample",
        type=float,
        default=0.4,
        help="Sampling window in seconds for live CPU/GPU/Disk rate counters (default: 0.4).",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="Number of top applications/processes to show (default: 10).",
    )
    parser.add_argument(
        "--watch",
        type=float,
        default=0.0,
        help="Continuously refresh every N seconds (0 = run once and exit).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output all metrics as JSON.",
    )
    args = parser.parse_args()

    while True:
        data = collect_all_metrics(
            sample_seconds=max(0.1, args.sample), top_n=max(1, args.top)
        )
        if args.json:
            print(json.dumps(data, indent=2))
        else:
            if args.watch > 0:
                os.system("cls")
            print_report(data)

        if args.watch <= 0:
            break
        time.sleep(max(0.2, args.watch))


if __name__ == "__main__":
    main()
