"""Unified non-blocking system resource & Wi-Fi telemetry service for Rafiq.

Combines:
- CPU & Kernel Scheduler (Registry model/base clock + PDH `% Processor Utility`
  & `% Processor Performance` live Turbo clock + kernel object counts)
- Physical RAM & Virtual Commit (`GetPhysicallyInstalledSystemMemory` DIMM total,
  hardware-reserved carve-out, `GlobalMemoryStatusEx`, `GetPerformanceInfo`
  standby cache, pagefile spill, kernel pools, and `Memory Compression`)
- Dual-GPU Telemetry (`dxgi.dll` 64-bit VRAM budgets & LUIDs + `pdh.dll` WDDM
  per-engine 3D/Compute/Video/Copy utilization and Dedicated/Shared memory +
  `nvml.dll` NVIDIA die temperature, power draw, clocks, PCIe link, P-state,
  and physical framebuffer VRAM)
- Per-Application Rolled-Up RAM & Per-Process GPU Attribution via
  `ntdll.NtQuerySystemInformation(SystemProcessInformation=5)` (reads
  `WorkingSetPrivateSize`, `PrivatePageCount`, and CPU ticks for all processes
  including protected system processes without Administrator elevation)
- Wi-Fi Link & Internet Speed (`iphlpapi.dll` `GetBestInterface` + `GetIfEntry2`
  `MIB_IF_ROW2` 64-bit Rx/Tx PHY link rates, live NIC wire throughput, CIM
  network profile fallback when Windows 11 Location Services block `netsh wlan`,
  and on-demand multi-stream Cloudflare bandwidth & latency test bound to the
  Wi-Fi adapter's IPv4 address)
"""

from datetime import datetime
import threading
import time

from scripts import electricity_usage, system_resources, wifi_speed


class SystemMonitor:
    """Thread-safe background hardware & Wi-Fi telemetry monitor."""

    def __init__(self, poll_interval=2.0):
        self.poll_interval = poll_interval
        self._lock = threading.Lock()
        self._snapshot = None
        self._last_poll_ts = 0.0
        self._running = False
        self._thread = None

        # Cached Wi-Fi profile info (SSID, IPv4, Gateway) so PowerShell/CIM is
        # only queried when the interface index changes or every 60 seconds.
        self._wifi_profile_cache = {}
        self._wifi_profile_ts = 0.0
        self._prev_wifi_row = None
        self._prev_wifi_t = 0.0

        # Background active speed test state
        self._speed_test_lock = threading.Lock()
        self._speed_test_running = False
        self._speed_test_phase = "Idle"
        self._last_speed_test = None

        # Continuous Watt-second -> Wh SQLite energy integrator state
        self._prev_elec_t = None
        self._prev_elec_date = None
        self._prev_wall_w = 0.0
        self._prev_dc_w = 0.0
        self._prev_sil_w = 0.0
        self._prev_cpu_w = 0.0
        self._prev_dgpu_w = 0.0
        self._prev_rapl_wh = None
        self._prev_nvml_wh = None
        self._pending_elec = {
            "wall_wh": 0.0,
            "dc_wh": 0.0,
            "sil_wh": 0.0,
            "cpu_wh": 0.0,
            "dgpu_wh": 0.0,
            "sec": 0.0,
            "samples": 0,
        }
        self._last_ledger_flush_t = 0.0

        # Periodic 60s SQLite telemetry logger + 30-day retention auto-pruner
        self.telemetry_log_interval = 60.0
        self._last_telemetry_log_t = 0.0
        self._last_prune_t = 0.0
        self._cached_log_summary = None

    def start(self):
        """Starts the background daemon polling thread if not already running."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._poll_loop,
                daemon=True,
                name="RafiqSystemMonitorThread",
            )
            self._thread.start()

    def _poll_loop(self):
        while self._running:
            try:
                snap = self._collect_once(sample_seconds=0.3)
                with self._lock:
                    self._snapshot = snap
                    self._last_poll_ts = time.time()
            except Exception:
                pass
            time.sleep(self.poll_interval)

    def _get_wifi_fast(self):
        """Collects connected Wi-Fi PHY link speed and live NIC wire rate without blocking."""
        row, is_default_route = wifi_speed.find_connected_wifi_interface()
        if row is None:
            return {"connected": False, "error": "No connected Wi-Fi (802.11) interface found."}

        if_index = int(row.InterfaceIndex)
        net_guid_key = bytes(row.NetworkGuid)

        if (
            not self._wifi_profile_cache
            or self._wifi_profile_cache.get("if_index") != if_index
            or self._wifi_profile_cache.get("net_guid") != net_guid_key
        ):
            wlan_extra = wifi_speed.query_netsh_wlan()
            cim_info = wifi_speed.query_cim_network_profile(if_index)
            ssid = wlan_extra.get("ssid") or cim_info.get("ProfileName") or "Connected Wi-Fi"
            ipv4 = cim_info.get("IPv4") or wifi_speed.get_outbound_ipv4()
            gateway = cim_info.get("Gateway")
            self._wifi_profile_cache = {
                "if_index": if_index,
                "net_guid": net_guid_key,
                "ssid": ssid,
                "ipv4": ipv4,
                "gateway": gateway,
                "wlan_extra": wlan_extra,
            }
            self._wifi_profile_ts = time.time()

        prof = self._wifi_profile_cache
        cur_t = time.perf_counter()
        rx_mbps = 0.0
        tx_mbps = 0.0
        rx_mbs = 0.0
        tx_mbs = 0.0

        if self._prev_wifi_row is not None and int(self._prev_wifi_row.InterfaceIndex) == if_index:
            dt = max(1e-4, cur_t - self._prev_wifi_t)
            rx_bytes = max(0, int(row.InOctets) - int(self._prev_wifi_row.InOctets))
            tx_bytes = max(0, int(row.OutOctets) - int(self._prev_wifi_row.OutOctets))
            rx_mbps = round((rx_bytes * 8) / (dt * 1e6), 2)
            tx_mbps = round((tx_bytes * 8) / (dt * 1e6), 2)
            rx_mbs = round(rx_bytes / (dt * 1e6), 3)
            tx_mbs = round(tx_bytes / (dt * 1e6), 3)

        self._prev_wifi_row = row
        self._prev_wifi_t = cur_t

        with self._speed_test_lock:
            st_running = self._speed_test_running
            st_phase = self._speed_test_phase
            st_last = self._last_speed_test

        return {
            "connected": True,
            "ssid": prof.get("ssid") or "Connected Wi-Fi",
            "interface_alias": row.Alias,
            "interface_index": if_index,
            "adapter": row.Description,
            "mac_address": wifi_speed.format_mac(row),
            "ipv4_address": prof.get("ipv4"),
            "gateway": prof.get("gateway"),
            "is_default_internet_route": is_default_route,
            "link_speed": {
                "receive_mbps": round(int(row.ReceiveLinkSpeed) / 1e6, 2),
                "transmit_mbps": round(int(row.TransmitLinkSpeed) / 1e6, 2),
            },
            "live_traffic": {
                "rx_mbps": rx_mbps,
                "tx_mbps": tx_mbps,
                "rx_mbs": rx_mbs,
                "tx_mbs": tx_mbs,
            },
            "speed_test_running": st_running,
            "speed_test_phase": st_phase,
            "last_speed_test": st_last,
        }

    def _integrate_electricity_ledger(self, elec_data):
        """Integrates second-by-second power draw and hardware RAPL/NVML counter deltas into SQLite."""
        if not elec_data or "power_breakdown_watts" not in elec_data:
            return
        from companion.brain import memory

        pw = elec_data["power_breakdown_watts"]
        ce = elec_data.get("cumulative_energy") or {}
        now_t = time.perf_counter()
        now_dt = datetime.now()
        today_str = now_dt.strftime("%Y-%m-%d")

        wall_w = float(pw.get("estimated_wall_socket_ac_w", 0.0))
        dc_w = float(pw.get("total_dc_system_w", 0.0))
        sil_w = float(pw.get("measured_silicon_total_w", 0.0))
        cpu_w = float(pw.get("cpu_package_total_w", 0.0))
        dgpu_w = float(pw.get("dgpu_nvidia_w", 0.0))
        rapl_wh = float(ce.get("cpu_package_counter_wh", 0.0))
        nvml_wh = float(ce.get("dgpu_nvidia_boot_wh", 0.0))

        # First sample of this daemon process: seed today's row if empty using today's boot counters
        if self._prev_elec_t is None or self._prev_elec_date != today_str:
            uptime_h = float(ce.get("uptime_hours", 0.0))
            midnight = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            hours_today = max(0.0, (now_dt - midnight).total_seconds() / 3600.0)
            boot_hours_today = min(uptime_h, hours_today)
            seed_payload = None
            if boot_hours_today > 0.01 and uptime_h > 0.01:
                frac = min(1.0, boot_hours_today / uptime_h)
                seed_cpu_wh = rapl_wh * frac if rapl_wh < uptime_h * 160.0 else cpu_w * boot_hours_today
                seed_dgpu_wh = nvml_wh * frac
                seed_sil_wh = seed_cpu_wh + seed_dgpu_wh
                chassis_w = float(pw.get("chassis_display_ram_nvme_est_w", 10.0))
                seed_dc_wh = seed_sil_wh + (chassis_w * boot_hours_today)
                eff = float(pw.get("ac_adapter_efficiency_percent", 89.0)) / 100.0
                seed_wall_wh = seed_dc_wh / max(0.80, eff)
                seed_payload = {
                    "wall_ac_wh": seed_wall_wh,
                    "dc_board_wh": seed_dc_wh,
                    "silicon_wh": seed_sil_wh,
                    "cpu_wh": seed_cpu_wh,
                    "dgpu_wh": seed_dgpu_wh,
                    "active_seconds": boot_hours_today * 3600.0,
                }
            try:
                memory.record_electricity_delta(
                    date_str=today_str,
                    wall_ac_wh_delta=0.0,
                    dc_board_wh_delta=0.0,
                    silicon_wh_delta=0.0,
                    cpu_wh_delta=0.0,
                    dgpu_wh_delta=0.0,
                    elapsed_seconds=0.0,
                    current_wall_watts=wall_w,
                    samples_delta=1,
                    seed_if_new=seed_payload,
                )
            except Exception:
                pass
            self._prev_elec_t = now_t
            self._prev_elec_date = today_str
            self._prev_wall_w = wall_w
            self._prev_dc_w = dc_w
            self._prev_sil_w = sil_w
            self._prev_cpu_w = cpu_w
            self._prev_dgpu_w = dgpu_w
            self._prev_rapl_wh = rapl_wh
            self._prev_nvml_wh = nvml_wh
            self._last_ledger_flush_t = now_t
            try:
                elec_data["ledger"] = memory.get_electricity_ledger_summary()
            except Exception:
                pass
            return

        dt = now_t - self._prev_elec_t
        self._prev_elec_t = now_t

        # Clamp: ignore sleep/suspend gaps (>15s) so standby time isn't integrated at active wattage
        if 0.05 <= dt <= 15.0:
            dh = dt / 3600.0
            # Use exact hardware energy accumulator deltas for CPU/dGPU when valid, else trapezoidal W*dt
            d_cpu_wh = (
                (rapl_wh - self._prev_rapl_wh)
                if (self._prev_rapl_wh is not None and 0.0 <= (rapl_wh - self._prev_rapl_wh) <= 0.8)
                else ((self._prev_cpu_w + cpu_w) * 0.5 * dh)
            )
            d_dgpu_wh = (
                (nvml_wh - self._prev_nvml_wh)
                if (self._prev_nvml_wh is not None and 0.0 <= (nvml_wh - self._prev_nvml_wh) <= 0.8)
                else ((self._prev_dgpu_w + dgpu_w) * 0.5 * dh)
            )
            d_sil_wh = d_cpu_wh + d_dgpu_wh
            avg_chassis_plus_chg_w = max(
                0.0,
                ((self._prev_dc_w - self._prev_sil_w) + (dc_w - sil_w)) * 0.5,
            )
            d_dc_wh = d_sil_wh + (avg_chassis_plus_chg_w * dh)
            eff_ratio = (wall_w / dc_w) if dc_w > 0.1 else 1.0
            d_wall_wh = d_dc_wh * eff_ratio

            self._pending_elec["wall_wh"] += d_wall_wh
            self._pending_elec["dc_wh"] += d_dc_wh
            self._pending_elec["sil_wh"] += d_sil_wh
            self._pending_elec["cpu_wh"] += d_cpu_wh
            self._pending_elec["dgpu_wh"] += d_dgpu_wh
            self._pending_elec["sec"] += dt
            self._pending_elec["samples"] += 1

        self._prev_wall_w = wall_w
        self._prev_dc_w = dc_w
        self._prev_sil_w = sil_w
        self._prev_cpu_w = cpu_w
        self._prev_dgpu_w = dgpu_w
        self._prev_rapl_wh = rapl_wh
        self._prev_nvml_wh = nvml_wh

        # Flush accumulated Wh slice to SQLite every ~8 seconds
        if (now_t - self._last_ledger_flush_t) >= 8.0 and self._pending_elec["samples"] > 0:
            try:
                memory.record_electricity_delta(
                    date_str=today_str,
                    wall_ac_wh_delta=self._pending_elec["wall_wh"],
                    dc_board_wh_delta=self._pending_elec["dc_wh"],
                    silicon_wh_delta=self._pending_elec["sil_wh"],
                    cpu_wh_delta=self._pending_elec["cpu_wh"],
                    dgpu_wh_delta=self._pending_elec["dgpu_wh"],
                    elapsed_seconds=self._pending_elec["sec"],
                    current_wall_watts=wall_w,
                    samples_delta=self._pending_elec["samples"],
                )
                for k in self._pending_elec:
                    self._pending_elec[k] = 0 if k == "samples" else 0.0
                self._last_ledger_flush_t = now_t
            except Exception:
                pass

        try:
            ledger = memory.get_electricity_ledger_summary()
            # Include un-flushed in-memory slice so live UI ticks every 2 seconds smoothly
            unflushed_wh = self._pending_elec["wall_wh"]
            if unflushed_wh > 0:
                ledger["today_wall_wh"] = round(ledger["today_wall_wh"] + unflushed_wh, 2)
                ledger["today_wall_kwh"] = round(ledger["today_wall_wh"] / 1000.0, 4)
                ledger["month_wall_wh"] = round(ledger["month_wall_wh"] + unflushed_wh, 2)
                ledger["month_wall_kwh"] = round(ledger["month_wall_wh"] / 1000.0, 4)
            elec_data["ledger"] = ledger
        except Exception:
            pass

    def _collect_once(self, sample_seconds=0.25, top_n=10):
        sys_data = system_resources.collect_all_metrics(
            sample_seconds=sample_seconds, top_n=top_n
        )
        wifi_data = self._get_wifi_fast()
        live_wifi_mbps = 0.0
        if wifi_data.get("connected") and wifi_data.get("live_traffic"):
            lt = wifi_data["live_traffic"]
            live_wifi_mbps = float(lt.get("rx_mbps", 0.0)) + float(lt.get("tx_mbps", 0.0))
        try:
            elec_data = electricity_usage.collect_electricity_usage(
                sample_seconds=0.2, top_n=top_n, wifi_mbps=live_wifi_mbps
            )
            self._integrate_electricity_ledger(elec_data)
        except Exception:
            elec_data = {}
        sys_data["wifi"] = wifi_data
        sys_data["electricity"] = elec_data
        sys_data["timestamp"] = datetime.now().isoformat(timespec="seconds")

        # Persist periodic 60s telemetry snapshot to SQLite and prune logs > 30 days
        now_t = time.perf_counter()
        if self._last_telemetry_log_t == 0.0 or (
            now_t - self._last_telemetry_log_t
        ) >= self.telemetry_log_interval:
            should_prune = (
                self._last_prune_t == 0.0 or (now_t - self._last_prune_t) >= 3600.0
            )
            try:
                from companion.brain import memory
                memory.record_telemetry_snapshot(sys_data, prune=should_prune)
                self._last_telemetry_log_t = now_t
                if should_prune:
                    self._last_prune_t = now_t
                self._cached_log_summary = memory.get_telemetry_logs(
                    limit=1, speed_limit=5
                ).get("summary")
            except Exception:
                pass

        if self._cached_log_summary:
            sys_data["log_summary"] = self._cached_log_summary
        return sys_data

    def get_snapshot(self, force=False):
        """Returns the latest cached telemetry snapshot (or collects one if none exists yet)."""
        self.start()
        with self._lock:
            snap = self._snapshot
        if snap is not None and not force:
            # Refresh fast Wi-Fi speed test status fields in place
            with self._speed_test_lock:
                if "wifi" in snap and isinstance(snap["wifi"], dict):
                    snap["wifi"]["speed_test_running"] = self._speed_test_running
                    snap["wifi"]["speed_test_phase"] = self._speed_test_phase
                    snap["wifi"]["last_speed_test"] = self._last_speed_test
            return snap

        snap = self._collect_once(sample_seconds=0.2)
        with self._lock:
            self._snapshot = snap
            self._last_poll_ts = time.time()
        return snap

    def run_speed_test(self, streams=4, duration=3.0):
        """Runs a live multi-stream Wi-Fi internet speed test synchronously and caches the result."""
        with self._speed_test_lock:
            if self._speed_test_running:
                return self._last_speed_test
            self._speed_test_running = True
            self._speed_test_phase = "Measuring latency & download/upload..."

        try:
            res = wifi_speed.collect_wifi_speed(
                link_only=False, streams=streams, duration=duration
            )
            res["tested_at"] = datetime.now().strftime("%H:%M:%S")
            try:
                from companion.brain import memory
                self._cached_log_summary = memory.get_telemetry_logs(
                    limit=1, speed_limit=5
                ).get("summary")
            except Exception:
                pass
            with self._speed_test_lock:
                self._last_speed_test = res
                self._speed_test_phase = f"Last tested at {res['tested_at']}"
                self._speed_test_running = False
            return res
        except Exception as exc:
            with self._speed_test_lock:
                self._speed_test_phase = f"Failed: {exc}"
                self._speed_test_running = False
            return {"connected": False, "error": str(exc)}

    def run_speed_test_async(self, on_complete=None, streams=4, duration=3.0):
        """Triggers the live Wi-Fi internet speed test on a background thread."""
        with self._speed_test_lock:
            if self._speed_test_running:
                return False

        def _worker():
            res = self.run_speed_test(streams=streams, duration=duration)
            if on_complete is not None:
                try:
                    on_complete(res)
                except Exception:
                    pass

        th = threading.Thread(target=_worker, daemon=True, name="RafiqWifiSpeedTest")
        th.start()
        return True

    def format_system_card(self):
        """Formats a concise multi-line system & GPU vitals card for Tray and Telegram."""
        snap = self.get_snapshot()
        cpu = snap.get("cpu", {})
        ram = snap.get("ram", {})
        gpus = snap.get("gpus", [])
        wifi = snap.get("wifi", {})
        sp = snap.get("storage_and_power", {})

        lines = [
            "🖥️ RAFIQ SYSTEM & GPU TELEMETRY:",
            f"• CPU: {cpu.get('model', 'CPU')} — {cpu.get('utility_percent', 0):.1f}% Utility ({cpu.get('effective_turbo_clock_ghz') or cpu.get('base_clock_ghz') or 0:.2f} GHz)",
            f"• Physical RAM: {ram.get('in_use_gib', 0):.2f} / {ram.get('usable_total_gib', 0):.2f} GiB ({ram.get('usage_percent', 0):.1f}%) | Avail: {ram.get('available_gib', 0):.2f} GiB",
            f"• Virtual Commit: {ram.get('commit_used_gib', 0):.2f} / {ram.get('commit_limit_gib', 0):.2f} GiB ({ram.get('commit_percent', 0):.1f}%) | Swap Spill: ~{ram.get('pagefile_spill_gib', 0):.2f} GiB",
        ]

        for g in gpus:
            nv = g.get("nvidia_hardware")
            if nv:
                pwr = f", {nv['power_watts']:.1f}W" if nv.get("power_watts") is not None else ""
                lines.append(
                    f"• dGPU ({g['name']}): {nv['core_util_percent']}% Core | "
                    f"VRAM: {nv['vram_used_mib']:.0f}/{nv['vram_total_mib']:.0f} MiB ({nv['vram_percent']:.1f}%) | "
                    f"{nv['temperature_c']}°C{pwr}"
                )
            else:
                lines.append(
                    f"• iGPU ({g['name']}): {g.get('wddm_engine_peak_percent', 0):.1f}% Engine | "
                    f"Shared RAM: {g.get('wddm_shared_used_mib', 0):.0f}/{g.get('wddm_shared_budget_mib', 0):.0f} MiB"
                )

        if wifi.get("connected"):
            ls = wifi.get("link_speed", {})
            lt = wifi.get("live_traffic", {})
            lines.append(
                f"• Wi-Fi ({wifi.get('ssid')}): Link Rx {ls.get('receive_mbps', 0):.1f} / Tx {ls.get('transmit_mbps', 0):.1f} Mbps | "
                f"Live Rx {lt.get('rx_mbps', 0):.2f} / Tx {lt.get('tx_mbps', 0):.2f} Mbps"
            )

        drives = sp.get("drives", [])
        if drives:
            d0 = drives[0]
            lines.append(
                f"• Disk ({d0['drive']}): {d0['used_gib']:.1f}/{d0['total_gib']:.1f} GiB ({d0['usage_percent']:.1f}%) — Free: {d0['free_gib']:.1f} GiB"
            )

        elec = snap.get("electricity") or {}
        pw = elec.get("power_breakdown_watts") or {}
        ce = elec.get("cumulative_energy") or {}
        cost = elec.get("electricity_cost_and_projections") or {}
        bat = elec.get("battery_hardware") or {}
        if pw:
            lines.append(
                f"• Power & Energy: Wall ~{pw.get('estimated_wall_socket_ac_w', 0):.1f}W "
                f"(Silicon {pw.get('measured_silicon_total_w', 0):.1f}W: CPU {pw.get('cpu_package_total_w', 0):.1f}W + dGPU {pw.get('dgpu_nvidia_w', 0):.1f}W) | "
                f"Used: {ce.get('silicon_counters_total_wh', 0):.1f} Wh ({ce.get('silicon_counters_total_kwh', 0):.3f} kWh) | "
                f"Cost: ₹{cost.get('cost_per_hour_inr', 0):.2f}/hr (₹{cost.get('monthly_8h_cost_inr', 0):.0f}/mo @ 8h/d)"
            )
        if bat:
            lines.append(
                f"• Battery Health: {bat.get('current_capacity_wh', 0):.1f}/{bat.get('full_charged_capacity_wh', 0):.1f} Wh ({bat.get('charge_percent', 0):.1f}%) | "
                f"Health: {bat.get('health_percent', 0):.1f}% (Design {bat.get('design_capacity_wh', 0):.0f} Wh, {bat.get('cycle_count', 0)} cycles, {bat.get('voltage_v', 0):.2f}V)"
            )

        top_apps = snap.get("top_applications_by_ram", [])[:4]
        if top_apps:
            app_strs = [f"{a['name']} ({a['private_ws_mib']:.0f}M)" for a in top_apps]
            lines.append(f"• Top RAM Apps: {', '.join(app_strs)}")

        return "\n".join(lines)

    def format_electricity_card(self):
        """Formats a detailed Electricity, Wattage, Cumulative Wh/kWh, Cost & Battery Health report."""
        snap = self.get_snapshot()
        elec = snap.get("electricity") or {}
        if not elec or "power_breakdown_watts" not in elec:
            try:
                elec = electricity_usage.collect_electricity_usage(sample_seconds=0.25)
            except Exception as exc:
                return f"⚡ Electricity Telemetry Unavailable: {exc}"

        pw = elec.get("power_breakdown_watts") or {}
        ce = elec.get("cumulative_energy") or {}
        cost = elec.get("electricity_cost_and_projections") or {}
        ledger = elec.get("ledger") or {}
        bat = elec.get("battery_hardware") or {}
        dgpu = elec.get("dgpu_sensor") or {}
        top_p = elec.get("top_applications_by_power") or []

        b_str = f"{pw['lcd_brightness_percent']}%" if pw.get("lcd_brightness_percent") is not None else "auto"
        lines = [
            "⚡ RAFIQ PRECISION ELECTRICITY, BATTERY HEALTH & LEDGER:",
            f"• CPU Package (RAPL): {pw.get('cpu_package_total_w', 0):.2f} W (Cores: {pw.get('cpu_cores_pp0_w', 0):.2f} W | iGPU: {pw.get('igpu_pp1_w', 0):.2f} W | Uncore: {pw.get('cpu_uncore_sa_w', 0):.2f} W)",
            f"• NVIDIA dGPU: {pw.get('dgpu_nvidia_w', 0):.2f} W ({dgpu.get('pstate', 'P8')}, {dgpu.get('temperature_c', 0)}°C)",
            f"• Dynamic Chassis ({pw.get('chassis_display_ram_nvme_est_w', 0):.2f} W): LCD@{b_str} {pw.get('display_panel_w', 0):.2f}W | DDR5 {pw.get('ddr5_memory_w', 0):.2f}W | SSD+WiFi {pw.get('nvme_and_wifi_w', 0):.2f}W | VRM+Fan {pw.get('vrm_switching_loss_w', 0) + pw.get('fans_and_ec_w', 0):.2f}W",
            f"• Total Power Draw: Silicon {pw.get('measured_silicon_total_w', 0):.2f} W | Laptop DC {pw.get('total_dc_system_w', 0):.2f} W | Wall AC ~{pw.get('estimated_wall_socket_ac_w', 0):.2f} W ({pw.get('ac_adapter_efficiency_percent', 88.0):.1f}% AC Eff)",
        ]
        if ledger:
            lines.append(
                f"• Measured Today ({ledger.get('today_date')}): {ledger.get('today_wall_wh', 0):.2f} Wh ({ledger.get('today_wall_kwh', 0):.4f} kWh) | Cost: ₹{ledger.get('today_cost_inr', 0):.2f} (${ledger.get('today_cost_usd', 0):.4f}) | True Avg: {ledger.get('today_avg_wall_watts', 0):.1f} W (Peak {ledger.get('today_peak_wall_watts', 0):.1f} W)"
            )
            lines.append(
                f"• 30-Day Ledger ({ledger.get('month_days_logged', 1)}d): {ledger.get('month_wall_wh', 0):.1f} Wh ({ledger.get('month_wall_kwh', 0):.4f} kWh, ₹{ledger.get('month_cost_inr', 0):.2f}) | Time-Weighted 8h/d Monthly: {ledger.get('time_weighted_monthly_8h_kwh', 0):.2f} kWh/mo (₹{ledger.get('time_weighted_monthly_8h_cost_inr', 0):.0f} / ${ledger.get('time_weighted_monthly_8h_cost_usd', 0):.2f})"
            )
        else:
            lines.append(
                f"• Cumulative Silicon Energy: {ce.get('silicon_counters_total_wh', 0):.2f} Wh ({ce.get('silicon_counters_total_kwh', 0):.4f} kWh) | Burn: ₹{cost.get('cost_per_hour_inr', 0):.2f}/hr"
            )
        if bat:
            lines.append(
                f"• Battery Status: {bat.get('status_text', 'AC')} | {bat.get('current_capacity_wh', 0):.2f}/{bat.get('full_charged_capacity_wh', 0):.2f} Wh ({bat.get('charge_percent', 0):.1f}%) @ {bat.get('voltage_v', 0):.3f} V"
            )
            lines.append(
                f"• Battery Health: {bat.get('health_percent', 0):.1f}% ({bat.get('wear_percent', 0):.1f}% Wear) | Design {bat.get('design_capacity_wh', 0):.1f} Wh -> Full {bat.get('full_charged_capacity_wh', 0):.1f} Wh | {bat.get('cycle_count', 0)} Cycles ({bat.get('chemistry', 'LiP')})"
            )
        if top_p:
            p_strs = [f"{a['name']} ({a['total_watts']:.1f}W)" for a in top_p[:4]]
            lines.append(f"• Top Power Apps: {', '.join(p_strs)}")
        return "\n".join(lines)

    def format_wifi_card(self, run_bandwidth_test=False):
        """Formats a Wi-Fi link & internet speed report card."""
        if run_bandwidth_test:
            res = self.run_speed_test(streams=4, duration=3.0)
        else:
            snap = self.get_snapshot()
            res = snap.get("wifi", {})

        if not res or not res.get("connected"):
            return f"📶 Wi-Fi Status: Disconnected ({res.get('error', 'No 802.11 adapter active')})"

        ls = res.get("link_speed", {})
        lines = [
            "📶 RAFIQ WI-FI & NETWORK DIAGNOSTICS:",
            f"• SSID (Network): {res.get('ssid')}",
            f"• Adapter: {res.get('adapter')} ({res.get('interface_alias')}, IfIndex #{res.get('interface_index')})",
            f"• IPv4 / Gateway: {res.get('ipv4_address') or 'N/A'} | GW {res.get('gateway') or 'N/A'}",
            f"• PHY Link Speed: Rx {ls.get('receive_mbps', 0):.2f} Mbps | Tx {ls.get('transmit_mbps', 0):.2f} Mbps",
        ]

        lt = res.get("live_traffic")
        if lt:
            lines.append(
                f"• Live NIC Traffic: Rx {lt.get('rx_mbps', 0):.2f} Mbps ({lt.get('rx_mbs', 0):.3f} MB/s) | "
                f"Tx {lt.get('tx_mbps', 0):.2f} Mbps ({lt.get('tx_mbs', 0):.3f} MB/s)"
            )

        st = res if "internet_speed" in res else (res.get("last_speed_test") or {})
        bw = st.get("internet_speed")
        lat = st.get("latency")
        if bw:
            if lat:
                colo = f" (Edge: {lat['edge_colo']})" if lat.get("edge_colo") else ""
                lines.append(
                    f"• Latency / Jitter: {lat['min_ms']:.2f} ms min | {lat['avg_ms']:.2f} ms avg | {lat['jitter_ms']:.2f} ms jitter{colo}"
                )
            lines.append(
                f"• Download Speed: {bw['download_wire_mbps']:.2f} Mbps wire ({bw['download_goodput_mbps']:.2f} Mbps payload | {bw['download_mbs']:.2f} MB/s | Peak {bw['download_peak_wire_mbps']:.2f} Mbps)"
            )
            lines.append(
                f"• Upload Speed: {bw['upload_wire_mbps']:.2f} Mbps wire ({bw['upload_goodput_mbps']:.2f} Mbps payload | {bw['upload_mbs']:.2f} MB/s | Peak {bw['upload_peak_wire_mbps']:.2f} Mbps)"
            )
        return "\n".join(lines)

    def format_logs_card(self):
        """Formats a 30-day rolling SQLite telemetry, Wi-Fi speed & electricity log summary."""
        from companion.brain import memory
        data = memory.get_telemetry_logs(limit=6, speed_limit=5)
        s = data.get("summary") or {}
        lines = [
            f"🗄️ RAFIQ 30-DAY TELEMETRY DATABASE (Auto-prunes >{data.get('retention_days', 30)}d):",
            f"• Stored Snapshots: {s.get('total_snapshots', 0)} (60s interval) | Wi-Fi Speed Tests: {s.get('total_speed_tests', 0)} | Electricity Days: {s.get('electricity_days_logged', 0)}",
            f"• 30d Power & Load: Avg Wall {s.get('avg_wall_watts', 0):.1f}W (Peak {s.get('max_wall_watts', 0):.1f}W) | Avg CPU {s.get('avg_cpu_pct', 0):.1f}% | Avg RAM {s.get('avg_ram_pct', 0):.1f}% (Max {s.get('max_ram_pct', 0):.1f}%) | Max dGPU {s.get('max_dgpu_temp_c', 0):.0f}°C",
        ]
        if s.get("total_speed_tests", 0) > 0:
            lines.append(
                f"• 30d Wi-Fi Speeds: Avg ↓ {s.get('avg_download_mbps', 0):.2f} Mbps (Peak {s.get('max_download_mbps', 0):.2f} Mbps) | Avg ↑ {s.get('avg_upload_mbps', 0):.2f} Mbps | Avg Ping {s.get('avg_ping_ms', 0):.1f} ms"
            )
        wlogs = data.get("wifi_speed_logs") or []
        if wlogs:
            lines.append("• Recent Wi-Fi Speed Tests:")
            for w in wlogs[:3]:
                lines.append(
                    f"  [{w['timestamp'].replace('T', ' ')}] {w.get('ssid') or 'Wi-Fi'}: ↓{w['download_wire_mbps']:.1f}M / ↑{w['upload_wire_mbps']:.1f}M (Ping {w.get('ping_min_ms') or 0:.1f}ms)"
                )
        elogs = data.get("electricity_daily_ledger") or []
        if elogs:
            lines.append("• Recent Daily Electricity Ledger:")
            for e in elogs[:5]:
                wh = float(e.get("wall_ac_wh") or 0.0)
                lines.append(
                    f"  [{e['date']}] {wh:.1f} Wh ({wh / 1000.0:.3f} kWh) | Peak {float(e.get('peak_wall_watts') or 0.0):.1f}W"
                )
        return "\n".join(lines)


_monitor_instance = None
_monitor_lock = threading.Lock()


def get_system_monitor():
    global _monitor_instance
    with _monitor_lock:
        if _monitor_instance is None:
            _monitor_instance = SystemMonitor()
        return _monitor_instance
