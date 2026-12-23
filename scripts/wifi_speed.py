"""Precise Wi-Fi link speed, live NIC wire throughput, and internet bandwidth test.

Why naive Wi-Fi speed scripts get the wrong number on Windows 11:
1. Virtual switches (WSL Hyper-V at 10 Gbps, VirtualBox at 1 Gbps) report
   OperStatus=Up, so picking the first or fastest active interface reports a
   fake virtual speed instead of the physical 802.11 adapter.
2. Windows 11 24H2+ blocks `netsh wlan show interfaces` with Error 5 whenever
   OS Location Services are disabled.
3. Legacy 32-bit `MIB_IFROW.dwSpeed` only reports a single value (usually the
   lower of Rx/Tx), hiding asymmetric 802.11 Receive vs Transmit PHY rates.

This script queries `iphlpapi.dll` (`GetBestInterface` + `GetIfEntry2` with
`MIB_IF_ROW2`) directly via ctypes to locate the active `IF_TYPE_IEEE80211`
(type 71) / `NdisPhysicalMediumNative802_11` (medium 9) adapter, reads its
exact 64-bit Rx/Tx PHY link speeds and hardware byte counters (`InOctets` /
`OutOctets`), resolves the connected SSID/profile via CIM when `netsh wlan` is
blocked by Location privacy, and runs a multi-stream speed test bound directly
to the Wi-Fi adapter's IPv4 address.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import http.client
import json
from pathlib import Path
import re
import socket
import ssl
import statistics
import subprocess
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


IF_TYPE_IEEE80211 = 71
NDIS_PHYSICAL_MEDIUM_NATIVE_802_11 = 9
IF_OPER_STATUS_UP = 1
MEDIA_CONNECT_STATE_CONNECTED = 1


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class MIB_IF_ROW2(ctypes.Structure):
    _fields_ = [
        ("InterfaceLuid", ctypes.c_uint64),
        ("InterfaceIndex", wintypes.DWORD),
        ("InterfaceGuid", GUID),
        ("Alias", ctypes.c_wchar * 257),
        ("Description", ctypes.c_wchar * 257),
        ("PhysicalAddressLength", wintypes.DWORD),
        ("PhysicalAddress", ctypes.c_ubyte * 32),
        ("PermanentPhysicalAddress", ctypes.c_ubyte * 32),
        ("Mtu", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TunnelType", ctypes.c_int),
        ("MediaType", ctypes.c_int),
        ("PhysicalMediumType", ctypes.c_int),
        ("AccessType", ctypes.c_int),
        ("DirectionType", ctypes.c_int),
        ("InterfaceAndOperStatusFlags", ctypes.c_ubyte),
        ("OperStatus", ctypes.c_int),
        ("AdminStatus", ctypes.c_int),
        ("MediaConnectState", ctypes.c_int),
        ("NetworkGuid", GUID),
        ("ConnectionType", ctypes.c_int),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
        ("InOctets", ctypes.c_uint64),
        ("InUcastPkts", ctypes.c_uint64),
        ("InNUcastPkts", ctypes.c_uint64),
        ("InDiscards", ctypes.c_uint64),
        ("InErrors", ctypes.c_uint64),
        ("InUnknownProtos", ctypes.c_uint64),
        ("InUcastOctets", ctypes.c_uint64),
        ("InMulticastOctets", ctypes.c_uint64),
        ("InBroadcastOctets", ctypes.c_uint64),
        ("OutOctets", ctypes.c_uint64),
        ("OutUcastPkts", ctypes.c_uint64),
        ("OutNUcastPkts", ctypes.c_uint64),
        ("OutDiscards", ctypes.c_uint64),
        ("OutErrors", ctypes.c_uint64),
        ("OutUcastOctets", ctypes.c_uint64),
        ("OutMulticastOctets", ctypes.c_uint64),
        ("OutBroadcastOctets", ctypes.c_uint64),
        ("OutQLen", ctypes.c_uint64),
    ]


def get_if_row2(if_index):
    """Reads a single MIB_IF_ROW2 snapshot directly from iphlpapi.dll."""
    row = MIB_IF_ROW2()
    row.InterfaceIndex = if_index
    res = ctypes.windll.iphlpapi.GetIfEntry2(ctypes.byref(row))
    if res != 0:
        raise OSError(f"GetIfEntry2 failed for InterfaceIndex={if_index} (error {res})")
    return row


def is_wifi_row(row):
    return (
        row.Type == IF_TYPE_IEEE80211
        or row.PhysicalMediumType == NDIS_PHYSICAL_MEDIUM_NATIVE_802_11
    )


def find_connected_wifi_interface():
    """Finds the active connected physical Wi-Fi interface (MIB_IF_ROW2).

    Checks the OS default-route interface first via GetBestInterface(1.1.1.1).
    If a VPN tunnel owns the default route, scans interface indices 1..128 for
    the connected physical 802.11 adapter.
    """
    iphlpapi = ctypes.windll.iphlpapi
    best_idx = wintypes.DWORD()
    # 1.1.1.1 in network byte order = 0x01010101
    if iphlpapi.GetBestInterface(0x01010101, ctypes.byref(best_idx)) == 0:
        try:
            row = get_if_row2(best_idx.value)
            if is_wifi_row(row) and row.OperStatus == IF_OPER_STATUS_UP:
                return row, True
        except OSError:
            pass

    for idx in range(1, 129):
        try:
            row = get_if_row2(idx)
        except OSError:
            continue
        if (
            is_wifi_row(row)
            and row.OperStatus == IF_OPER_STATUS_UP
            and row.MediaConnectState == MEDIA_CONNECT_STATE_CONNECTED
        ):
            return row, (idx == best_idx.value)

    return None, False


def format_mac(row):
    length = min(int(row.PhysicalAddressLength), 32)
    if length <= 0:
        return "Unknown"
    return ":".join(f"{row.PhysicalAddress[i]:02X}" for i in range(length))


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _hidden_startupinfo():
    if hasattr(subprocess, "STARTUPINFO"):
        si = subprocess.STARTUPINFO()
        si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        si.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        return si
    return None


def query_netsh_wlan():
    """Parses `netsh wlan show interfaces` when Location Services are enabled.

    Uses CREATE_NO_WINDOW + SW_HIDE so calling from pythonw.exe never flashes a
    console window on the user's desktop.
    """
    try:
        proc = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=CREATE_NO_WINDOW,
            startupinfo=_hidden_startupinfo(),
        )
        if proc.returncode != 0 or "State" not in proc.stdout:
            return {}
        info = {}
        for line in proc.stdout.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k = k.strip().lower()
            v = v.strip()
            if k == "ssid":
                info["ssid"] = v
            elif k == "bssid":
                info["bssid"] = v
            elif k == "radio type":
                info["radio_type"] = v
            elif k == "band":
                info["band"] = v
            elif k == "channel":
                info["channel"] = v
            elif k == "signal":
                info["signal"] = v
        return info
    except Exception:
        return {}


def query_cim_network_profile(if_index):
    """Fetches the connected Wi-Fi profile name (SSID) and IP config via CIM.

    Works even when Windows 11 Location Services are disabled and `netsh wlan`
    returns Error 5. Uses CREATE_NO_WINDOW + SW_HIDE so pythonw.exe never
    flashes a PowerShell terminal window.
    """
    ps_script = (
        f"$p = Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_NetConnectionProfile "
        f"| Where-Object {{ $_.InterfaceIndex -eq {int(if_index)} }} | Select-Object -First 1; "
        f"$ip = Get-NetIPConfiguration -InterfaceIndex {int(if_index)} -ErrorAction SilentlyContinue; "
        f"@{{ "
        f"ProfileName = if ($p) {{ $p.Name }} else {{ $null }}; "
        f"IPv4 = if ($ip -and $ip.IPv4Address) {{ $ip.IPv4Address[0].IPAddress }} else {{ $null }}; "
        f"Gateway = if ($ip -and $ip.IPv4DefaultGateway) {{ $ip.IPv4DefaultGateway.NextHop }} else {{ $null }} "
        f"}} | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=CREATE_NO_WINDOW,
            startupinfo=_hidden_startupinfo(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout.strip())
    except Exception:
        pass
    return {}


def get_outbound_ipv4():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("1.1.1.1", 80))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


def measure_live_adapter_rate(if_index, duration=2.0):
    """Measures live hardware Rx/Tx throughput on the Wi-Fi adapter over `duration` seconds."""
    r0 = get_if_row2(if_index)
    t0 = time.perf_counter()
    time.sleep(duration)
    r1 = get_if_row2(if_index)
    dt = max(1e-6, time.perf_counter() - t0)

    rx_bytes = max(0, int(r1.InOctets) - int(r0.InOctets))
    tx_bytes = max(0, int(r1.OutOctets) - int(r0.OutOctets))
    return {
        "duration_s": round(dt, 2),
        "rx_mbps": round((rx_bytes * 8) / (dt * 1e6), 2),
        "tx_mbps": round((tx_bytes * 8) / (dt * 1e6), 2),
        "rx_mbs": round(rx_bytes / (dt * 1e6), 3),
        "tx_mbs": round(tx_bytes / (dt * 1e6), 3),
    }


HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://speed.cloudflare.com/",
    "Origin": "https://speed.cloudflare.com",
}


def measure_latency(source_ip, samples=6):
    """Measures unloaded HTTPS request RTT (ping) and jitter to Cloudflare edge."""
    ctx = ssl.create_default_context()
    source_addr = (source_ip, 0) if source_ip else None
    conn = http.client.HTTPSConnection(
        "speed.cloudflare.com", 443, timeout=8, context=ctx, source_address=source_addr
    )
    rtts = []
    colo = None
    try:
        # Warm up TCP + TLS handshake first so RTT reflects network latency
        conn.request("GET", "/__down?bytes=0", headers=HTTP_HEADERS)
        resp = conn.getresponse()
        resp.read()
        cf_ray = resp.getheader("cf-ray", "")
        if "-" in cf_ray:
            colo = cf_ray.rsplit("-", 1)[-1]

        for _ in range(samples):
            t0 = time.perf_counter()
            conn.request("GET", "/__down?bytes=0", headers=HTTP_HEADERS)
            r = conn.getresponse()
            r.read()
            rtts.append((time.perf_counter() - t0) * 1000.0)
    finally:
        conn.close()

    if not rtts:
        return None
    jitter = statistics.stdev(rtts) if len(rtts) > 1 else 0.0
    return {
        "min_ms": round(min(rtts), 2),
        "avg_ms": round(statistics.mean(rtts), 2),
        "jitter_ms": round(jitter, 2),
        "edge_colo": colo,
    }


def _download_worker(source_ip, bytes_per_stream, stop_time):
    ctx = ssl.create_default_context()
    source_addr = (source_ip, 0) if source_ip else None
    conn = http.client.HTTPSConnection(
        "speed.cloudflare.com", 443, timeout=10, context=ctx, source_address=source_addr
    )
    total = 0
    try:
        while time.perf_counter() < stop_time:
            conn.request("GET", f"/__down?bytes={bytes_per_stream}", headers=HTTP_HEADERS)
            resp = conn.getresponse()
            if resp.status != 200:
                resp.read()
                break
            while chunk := resp.read(65536):
                total += len(chunk)
                if time.perf_counter() >= stop_time:
                    break
            if time.perf_counter() >= stop_time:
                break
    except Exception:
        pass
    finally:
        conn.close()
    return total


def _upload_worker(source_ip, payload, stop_time):
    ctx = ssl.create_default_context()
    source_addr = (source_ip, 0) if source_ip else None
    conn = http.client.HTTPSConnection(
        "speed.cloudflare.com", 443, timeout=10, context=ctx, source_address=source_addr
    )
    total = 0
    headers = dict(HTTP_HEADERS, **{"Content-Type": "application/octet-stream"})
    try:
        while time.perf_counter() < stop_time:
            t_req = time.perf_counter()
            if t_req >= stop_time:
                break
            conn.request("POST", "/__up", body=payload, headers=headers)
            resp = conn.getresponse()
            resp.read()
            if resp.status == 200:
                total += len(payload)
    except Exception:
        pass
    finally:
        conn.close()
    return total


def measure_bandwidth(if_index, source_ip, streams=4, duration=5.0):
    """Runs multi-stream download & upload tests while tracking physical Wi-Fi NIC counters."""
    # --- Download test ---
    r_dl_start = get_if_row2(if_index)
    t_dl_start = time.perf_counter()
    stop_dl = t_dl_start + duration

    peak_rx_mbps = 0.0
    with ThreadPoolExecutor(max_workers=streams) as pool:
        futures = [
            pool.submit(_download_worker, source_ip, 10_000_000, stop_dl)
            for _ in range(streams)
        ]
        prev_row = r_dl_start
        prev_t = t_dl_start
        while any(not f.done() for f in futures):
            time.sleep(0.25)
            cur_row = get_if_row2(if_index)
            cur_t = time.perf_counter()
            dt_step = cur_t - prev_t
            if dt_step >= 0.2:
                step_bytes = max(0, int(cur_row.InOctets) - int(prev_row.InOctets))
                step_mbps = (step_bytes * 8) / (dt_step * 1e6)
                if step_mbps > peak_rx_mbps:
                    peak_rx_mbps = step_mbps
                prev_row = cur_row
                prev_t = cur_t

        dl_app_bytes = sum(f.result() for f in futures)

    t_dl_end = time.perf_counter()
    r_dl_end = get_if_row2(if_index)
    dl_dt = max(1e-6, t_dl_end - t_dl_start)
    dl_nic_bytes = max(0, int(r_dl_end.InOctets) - int(r_dl_start.InOctets))

    dl_goodput_mbps = (dl_app_bytes * 8) / (dl_dt * 1e6)
    dl_wire_mbps = (dl_nic_bytes * 8) / (dl_dt * 1e6)

    # --- Upload test ---
    payload = b"0" * 1_000_000  # 1 MB chunks per POST
    r_ul_start = get_if_row2(if_index)
    t_ul_start = time.perf_counter()
    stop_ul = t_ul_start + duration

    peak_tx_mbps = 0.0
    with ThreadPoolExecutor(max_workers=streams) as pool:
        futures = [
            pool.submit(_upload_worker, source_ip, payload, stop_ul)
            for _ in range(streams)
        ]
        prev_row = r_ul_start
        prev_t = t_ul_start
        while any(not f.done() for f in futures):
            time.sleep(0.25)
            cur_row = get_if_row2(if_index)
            cur_t = time.perf_counter()
            dt_step = cur_t - prev_t
            if dt_step >= 0.2:
                step_bytes = max(0, int(cur_row.OutOctets) - int(prev_row.OutOctets))
                step_mbps = (step_bytes * 8) / (dt_step * 1e6)
                if step_mbps > peak_tx_mbps:
                    peak_tx_mbps = step_mbps
                prev_row = cur_row
                prev_t = cur_t

        ul_app_bytes = sum(f.result() for f in futures)

    t_ul_end = time.perf_counter()
    r_ul_end = get_if_row2(if_index)
    ul_dt = max(1e-6, t_ul_end - t_ul_start)
    ul_nic_bytes = max(0, int(r_ul_end.OutOctets) - int(r_ul_start.OutOctets))

    ul_goodput_mbps = (ul_app_bytes * 8) / (ul_dt * 1e6)
    ul_wire_mbps = (ul_nic_bytes * 8) / (ul_dt * 1e6)

    return {
        "download_goodput_mbps": round(dl_goodput_mbps, 2),
        "download_wire_mbps": round(dl_wire_mbps, 2),
        "download_peak_wire_mbps": round(max(peak_rx_mbps, dl_wire_mbps), 2),
        "download_mbs": round(dl_nic_bytes / (dl_dt * 1e6), 2),
        "upload_goodput_mbps": round(ul_goodput_mbps, 2),
        "upload_wire_mbps": round(ul_wire_mbps, 2),
        "upload_peak_wire_mbps": round(max(peak_tx_mbps, ul_wire_mbps), 2),
        "upload_mbs": round(ul_nic_bytes / (ul_dt * 1e6), 2),
    }


def collect_wifi_speed(link_only=False, streams=4, duration=5.0):
    row, is_default_route = find_connected_wifi_interface()
    if row is None:
        return {"connected": False, "error": "No connected Wi-Fi (802.11) interface found."}

    if_index = int(row.InterfaceIndex)
    wlan_extra = query_netsh_wlan()
    cim_info = query_cim_network_profile(if_index)

    ssid = wlan_extra.get("ssid") or cim_info.get("ProfileName") or "Connected Wi-Fi"
    ipv4 = cim_info.get("IPv4") or get_outbound_ipv4()
    gateway = cim_info.get("Gateway")

    rx_link_mbps = round(int(row.ReceiveLinkSpeed) / 1e6, 2)
    tx_link_mbps = round(int(row.TransmitLinkSpeed) / 1e6, 2)

    result = {
        "connected": True,
        "ssid": ssid,
        "interface_alias": row.Alias,
        "interface_index": if_index,
        "adapter": row.Description,
        "mac_address": format_mac(row),
        "ipv4_address": ipv4,
        "gateway": gateway,
        "is_default_internet_route": is_default_route,
        "link_speed": {
            "receive_mbps": rx_link_mbps,
            "transmit_mbps": tx_link_mbps,
            "receive_bps": int(row.ReceiveLinkSpeed),
            "transmit_bps": int(row.TransmitLinkSpeed),
        },
    }
    if wlan_extra:
        result["wlan_details"] = wlan_extra

    if link_only:
        result["live_adapter_traffic"] = measure_live_adapter_rate(if_index, duration=1.5)
        return result

    latency = measure_latency(ipv4)
    bandwidth = measure_bandwidth(if_index, ipv4, streams=streams, duration=duration)
    # Re-read link speed after active transfer in case 802.11 rate scaling shifted MCS upward
    row_after = get_if_row2(if_index)
    result["link_speed_under_load"] = {
        "receive_mbps": round(int(row_after.ReceiveLinkSpeed) / 1e6, 2),
        "transmit_mbps": round(int(row_after.TransmitLinkSpeed) / 1e6, 2),
    }
    result["latency"] = latency
    result["internet_speed"] = bandwidth
    try:
        from companion.brain import memory
        memory.record_wifi_speed_log(result, prune=True)
    except Exception:
        pass
    return result


def print_report(data):
    if not data.get("connected"):
        print(f"ERROR: {data.get('error')}")
        return

    link = data["link_speed"]
    load_link = data.get("link_speed_under_load", link)

    print("=" * 64)
    print("  CONNECTED WI-FI INTERFACE & PHY LINK SPEED")
    print("=" * 64)
    print(f"  Wi-Fi Network (SSID) : {data['ssid']}")
    print(f"  Adapter              : {data['adapter']} ({data['interface_alias']}, IfIndex #{data['interface_index']})")
    print(f"  MAC / IPv4 / Gateway : {data['mac_address']}  |  {data.get('ipv4_address') or 'N/A'}  |  GW {data.get('gateway') or 'N/A'}")
    print(f"  Active Default Route : {'Yes (Primary Internet Interface)' if data['is_default_internet_route'] else 'No'}")
    if "wlan_details" in data:
        w = data["wlan_details"]
        extras = [f"{k}: {v}" for k, v in w.items() if k != "ssid"]
        if extras:
            print(f"  Radio / Signal       : {' | '.join(extras)}")
    print("-" * 64)
    print(f"  PHY Receive Link     : {link['receive_mbps']:.2f} Mbps  (Under load: {load_link['receive_mbps']:.2f} Mbps)")
    print(f"  PHY Transmit Link    : {link['transmit_mbps']:.2f} Mbps  (Under load: {load_link['transmit_mbps']:.2f} Mbps)")

    if "live_adapter_traffic" in data:
        live = data["live_adapter_traffic"]
        print("-" * 64)
        print(f"  Live NIC Traffic     : Rx {live['rx_mbps']:.2f} Mbps ({live['rx_mbs']:.3f} MB/s)  |  Tx {live['tx_mbps']:.2f} Mbps ({live['tx_mbs']:.3f} MB/s)")

    if "internet_speed" in data:
        lat = data.get("latency") or {}
        bw = data["internet_speed"]
        print("=" * 64)
        print("  MEASURED REAL-TIME INTERNET SPEED (OVER THIS WI-FI ADAPTER)")
        print("=" * 64)
        if lat:
            colo_str = f" (Cloudflare Edge: {lat['edge_colo']})" if lat.get("edge_colo") else ""
            print(f"  Latency / Jitter     : {lat['min_ms']:.2f} ms min  |  {lat['avg_ms']:.2f} ms avg  |  {lat['jitter_ms']:.2f} ms jitter{colo_str}")
        print(
            f"  Download Speed       : {bw['download_wire_mbps']:.2f} Mbps wire  "
            f"({bw['download_goodput_mbps']:.2f} Mbps HTTPS payload  |  {bw['download_mbs']:.2f} MB/s  |  Peak: {bw['download_peak_wire_mbps']:.2f} Mbps)"
        )
        print(
            f"  Upload Speed         : {bw['upload_wire_mbps']:.2f} Mbps wire  "
            f"({bw['upload_goodput_mbps']:.2f} Mbps HTTPS payload  |  {bw['upload_mbs']:.2f} MB/s  |  Peak: {bw['upload_peak_wire_mbps']:.2f} Mbps)"
        )
    print("=" * 64)


def main():
    parser = argparse.ArgumentParser(
        description="Get precise Wi-Fi link speed and real internet speed for the connected Wi-Fi adapter."
    )
    parser.add_argument(
        "--link-only",
        action="store_true",
        help="Only query the negotiated Wi-Fi PHY link speed and current live NIC traffic (skip internet bandwidth test).",
    )
    parser.add_argument(
        "--streams",
        type=int,
        default=4,
        help="Number of parallel HTTPS streams for the bandwidth test (default: 4).",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=4.0,
        help="Seconds per download/upload test phase (default: 4.0).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output results as JSON.",
    )
    args = parser.parse_args()

    data = collect_wifi_speed(
        link_only=args.link_only,
        streams=max(1, args.streams),
        duration=max(1.0, args.duration),
    )
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print_report(data)


if __name__ == "__main__":
    main()
