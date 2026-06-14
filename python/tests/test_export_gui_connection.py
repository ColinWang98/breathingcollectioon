import importlib.util
import pathlib
import asyncio
from unittest import mock
import types
import unittest
from collections import deque
from dataclasses import asdict


MODULE_PATH = pathlib.Path(__file__).resolve().parents[1] / "Export_gui.py"
SPEC = importlib.util.spec_from_file_location("export_gui", MODULE_PATH)
export_gui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(export_gui)


class FakeDevice:
    def __init__(self, headers=None, devices=None, discovered=None):
        self.headers = headers
        self.devices = [] if devices is None else devices
        self.discovered = [] if discovered is None else discovered
        self.calls = []

    def discover_ble_devices(self):
        self.calls.append(("discover_ble_devices",))
        return self.discovered

    def open(self, connection="ble"):
        self.calls.append(("open", connection))

    def select_sensors(self, sensors):
        self.calls.append(("select_sensors", tuple(sensors)))

    def enabled_sensor_info(self):
        self.calls.append(("enabled_sensor_info",))
        return self.headers


class FakeLslChannel:
    def __init__(self, label):
        self.label = label
        self.next_channel = None

    def child_value(self, name):
        return self.label if name == "label" else ""

    def next_sibling(self):
        return self.next_channel or FakeLslEmptyNode()


class FakeLslEmptyNode:
    def empty(self):
        return True


class FakeLslChannels:
    def __init__(self, labels):
        self.labels = labels

    def child(self, name):
        if name != "channel" or not self.labels:
            return FakeLslEmptyNode()
        channels = [FakeLslChannel(label) for label in self.labels]
        for current, next_channel in zip(channels, channels[1:]):
            current.next_channel = next_channel
        return channels[0]


class FakeLslDesc:
    def __init__(self, labels):
        self.labels = labels

    def child(self, name):
        if name == "channels":
            return FakeLslChannels(self.labels)
        return FakeLslEmptyNode()


class FakeLslStreamInfo:
    def __init__(self, name, labels=None, channel_count=None):
        self._name = name
        self.labels = [] if labels is None else labels
        self._channel_count = channel_count or len(self.labels)

    def name(self):
        return self._name

    def channel_count(self):
        return self._channel_count

    def desc(self):
        return FakeLslDesc(self.labels)


class FakeLslInlet:
    def __init__(self, info, sample=None):
        self.info = info
        self.sample = sample or [1.0] * info.channel_count()

    def pull_sample(self, timeout=0.0):
        return self.sample, 12.5


class ConnectDeviceTests(unittest.TestCase):
    def tearDown(self):
        try:
            loop = asyncio.get_event_loop_policy().get_event_loop()
        except RuntimeError:
            return
        if not loop.is_closed():
            loop.close()
        asyncio.set_event_loop(None)

    def test_connect_ble_device_creates_event_loop_when_thread_has_none(self):
        fake_device = FakeDevice(headers=["Force (N)"], devices=[object()])
        export_gui.gdx = types.SimpleNamespace(gdx=lambda: fake_device)
        new_loop = object()

        with mock.patch.object(export_gui.asyncio, "get_event_loop", side_effect=RuntimeError("no loop")):
            with mock.patch.object(export_gui.asyncio, "new_event_loop", return_value=new_loop) as new_event_loop:
                with mock.patch.object(export_gui.asyncio, "set_event_loop") as set_event_loop:
                    export_gui.connect_ble_device()

        new_event_loop.assert_called_once_with()
        set_event_loop.assert_called_once_with(new_loop)

    def test_finalize_connect_success_updates_state(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.btn_connect = mock.Mock()
        app.btn_disconnect = mock.Mock()
        app.status_var = mock.Mock()
        app._append_log = mock.Mock()
        export_gui.gdx_device = None
        export_gui.sock = None
        export_gui.connected = False

        fake_device = object()

        with mock.patch.object(export_gui.socket, "socket", return_value="sock") as socket_ctor:
            with mock.patch.object(export_gui.messagebox, "showinfo") as showinfo:
                app._finalize_connect_success(fake_device, 3)

        self.assertIs(export_gui.gdx_device, fake_device)
        self.assertEqual(export_gui.force_index, 3)
        self.assertTrue(export_gui.connected)
        self.assertEqual(export_gui.sock, "sock")
        app.btn_connect.config.assert_called_once_with(state=export_gui.tk.DISABLED)
        app.btn_disconnect.config.assert_called_once_with(state=export_gui.tk.NORMAL)
        app.status_var.set.assert_called_once()
        app._append_log.assert_called_with("BLE connection established.")
        socket_ctor.assert_called_once()
        showinfo.assert_called_once()

    def test_finalize_connect_failure_restores_idle_state(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.btn_connect = mock.Mock()
        app.btn_disconnect = mock.Mock()
        app.status_var = mock.Mock()
        app._append_log = mock.Mock()
        export_gui.gdx_device = object()
        export_gui.connected = True

        with mock.patch.object(export_gui.messagebox, "showerror") as showerror:
            app._finalize_connect_failure(RuntimeError("boom"))

        self.assertIsNone(export_gui.gdx_device)
        self.assertFalse(export_gui.connected)
        app.btn_connect.config.assert_called_once_with(state=export_gui.tk.NORMAL)
        app.btn_disconnect.config.assert_called_once_with(state=export_gui.tk.DISABLED)
        app.status_var.set.assert_called_once()
        app._append_log.assert_called_with("Connection failed: boom")
        showerror.assert_called_once()

    def test_connect_ble_device_waits_for_device_to_appear_after_open(self):
        logs = []
        fake_device = FakeDevice(headers=["Force (N)"], devices=[])
        export_gui.gdx = types.SimpleNamespace(gdx=lambda: fake_device)

        timeline = iter([0.0, 0.05, 0.1, 0.15, 0.25])

        def fake_monotonic():
            current = next(timeline)
            if current >= 0.1:
                fake_device.devices = [object()]
            return current

        with mock.patch.object(export_gui.time, "sleep", side_effect=lambda _: None):
            with mock.patch.object(export_gui.time, "monotonic", side_effect=fake_monotonic):
                device, force_index = export_gui.connect_ble_device(log_callback=logs.append, connect_timeout=0.2)

        self.assertIs(device, fake_device)
        self.assertEqual(force_index, 0)
        self.assertIn("Waiting for BLE device to report connected state...", logs)

    def test_connect_ble_device_continues_when_scan_fails_but_open_succeeds(self):
        logs = []

        class ScanFailDevice(FakeDevice):
            def discover_ble_devices(self):
                self.calls.append(("discover_ble_devices",))
                raise RuntimeError("Thread is configured for Windows GUI but callbacks are not working.")

        fake_device = ScanFailDevice(headers=["Force (N)"], devices=[object()])
        export_gui.gdx = types.SimpleNamespace(gdx=lambda: fake_device)

        device, force_index = export_gui.connect_ble_device(log_callback=logs.append)

        self.assertIs(device, fake_device)
        self.assertEqual(force_index, 0)
        self.assertIn(
            "BLE scan failed: Thread is configured for Windows GUI but callbacks are not working.",
            logs,
        )
        self.assertIn("Opening BLE device...", logs)

    def test_connect_ble_device_emits_connection_trace(self):
        logs = []
        fake_device = FakeDevice(
            headers=["Force (N)"],
            devices=[object()],
            discovered=[["GDX-FOR 001", -42], ["GDX-FOR 002", -55]],
        )
        export_gui.gdx = types.SimpleNamespace(gdx=lambda: fake_device)

        export_gui.connect_ble_device(log_callback=logs.append)

        self.assertEqual(
            logs,
            [
                "Starting BLE scan...",
                "Discovered 2 BLE device(s): GDX-FOR 001 (RSSI -42), GDX-FOR 002 (RSSI -55)",
                "Opening BLE device...",
                "Selecting Force sensor (channel 1)...",
                "Connected sensor channels: Force (N)",
            ],
        )

    def test_connect_ble_device_raises_when_no_devices_are_connected(self):
        export_gui.gdx = types.SimpleNamespace(gdx=lambda: FakeDevice(headers=None, devices=[]))

        with self.assertRaises(RuntimeError):
            export_gui.connect_ble_device()

    def test_connect_ble_device_returns_force_index_for_connected_device(self):
        fake_device = FakeDevice(headers=["Force (N)"], devices=[object()])
        export_gui.gdx = types.SimpleNamespace(gdx=lambda: fake_device)

        device, force_index = export_gui.connect_ble_device()

        self.assertIs(device, fake_device)
        self.assertEqual(force_index, 0)
        self.assertEqual(
            fake_device.calls,
            [
                ("discover_ble_devices",),
                ("open", "ble"),
                ("select_sensors", (1,)),
                ("enabled_sensor_info",),
            ],
        )

    def test_classify_force_state_returns_hold_for_low_volatility_window(self):
        state, average, hold_count = export_gui.classify_force_state(
            recent_forces=[0.42] * 10,
            previous_average=0.42,
            current_state="前进",
            hold_count=9,
        )

        self.assertEqual(state, "屏住呼吸")
        self.assertAlmostEqual(average, 0.42)
        self.assertEqual(hold_count, 10)

    def test_classify_force_state_returns_inhale_for_large_positive_change(self):
        state, average, hold_count = export_gui.classify_force_state(
            recent_forces=[0.2, 0.24, 0.29],
            previous_average=0.18,
            current_state=None,
            hold_count=4,
        )

        self.assertEqual(state, "前进")
        self.assertAlmostEqual(average, (0.2 + 0.24 + 0.29) / 3)
        self.assertEqual(hold_count, 0)

    def test_classify_force_state_prefers_hold_when_window_is_stable(self):
        stable_window = [
            13.21,
            13.18,
            13.15,
            13.12,
            13.10,
            13.06,
            13.09,
            13.16,
            13.20,
            13.16,
        ]

        state, average, hold_count = export_gui.classify_force_state(
            recent_forces=stable_window,
            previous_average=13.08,
            current_state="前进",
            hold_count=0,
        )

        self.assertEqual(state, "屏住呼吸")
        self.assertGreater(average, 13.0)
        self.assertEqual(hold_count, 1)

    def test_open_export_folder_uses_export_path_directory_when_available(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.export_path_var = mock.Mock()
        app.export_path_var.get.return_value = r"C:\data\result.xlsx"

        with mock.patch.object(export_gui.os.path, "exists", return_value=True):
            with mock.patch.object(export_gui.os, "startfile", create=True) as startfile:
                app._open_export_folder()

        startfile.assert_called_once_with(r"C:\data")

    def test_update_ui_draws_colored_phase_markers_when_toggle_enabled(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.state_var = mock.Mock()
        app.canvas = mock.Mock()
        app.line = mock.Mock()
        app.phase_scatter = mock.Mock()
        app.ax = mock.Mock()
        app.show_phase_colors_var = mock.Mock()
        app.show_phase_colors_var.get.return_value = True

        old_queue = export_gui.plot_queue
        export_gui.plot_queue = deque(
            [
                (0.0, 0.20, "前进"),
                (0.1, 0.25, "屏住呼吸"),
                (0.2, 0.18, "后退"),
            ],
            maxlen=export_gui.PLOT_MAX_POINTS,
        )
        export_gui.current_state = "屏住呼吸"

        try:
            app._update_ui()
        finally:
            export_gui.plot_queue = old_queue

        app.line.set_data.assert_called_once()
        app.phase_scatter.set_offsets.assert_called_once()
        app.phase_scatter.set_facecolors.assert_called_once()
        app.canvas.draw_idle.assert_called_once()

    def test_analyze_breathing_baseline_detects_stable_breathing(self):
        samples = []
        base_pattern = [8.0, 8.6, 9.3, 9.9, 10.4, 9.9, 9.2, 8.5]
        for _ in range(12):
            samples.extend(base_pattern)

        baseline = export_gui.analyze_breathing_baseline(samples)

        self.assertIsNotNone(baseline)
        self.assertGreater(baseline["median_amplitude"], 1.0)
        self.assertGreater(baseline["breathing_range"], 0.3)

    def test_calibration_session_completes_after_hold_and_resume(self):
        session = export_gui.PersonalCalibrationSession()
        base_pattern = [8.0, 8.6, 9.3, 9.9, 10.4, 9.9, 9.2, 8.5]
        for _ in range(12):
            for value in base_pattern:
                event = session.add_breathing_sample(value)

        self.assertEqual(event["type"], "breathing_ready")
        session.begin_hold_capture()

        result = None
        for value in [9.8, 9.82, 9.81, 9.79, 9.80, 9.82, 9.81, 9.80, 9.79, 9.81]:
            result = session.add_hold_sample(value)

        self.assertIsNone(result)

        for value in [10.1, 10.8, 11.4, 10.7, 9.8, 9.0, 8.5, 9.2, 10.0, 10.7]:
            result = session.add_hold_sample(value)
            if result is not None:
                break

        self.assertIsNotNone(result)
        self.assertEqual(result["type"], "calibration_complete")
        self.assertGreater(result["profile"].hold_range_threshold, 0.1)
        self.assertLessEqual(result["profile"].hold_diff_threshold, 0.10)

    def test_classify_force_state_uses_calibrated_thresholds(self):
        profile = export_gui.CalibrationProfile(
            hold_force_threshold=0.2,
            hold_range_threshold=0.45,
            hold_diff_threshold=0.2,
            breathing_range=0.7,
            hold_range=0.22,
            median_amplitude=1.6,
            source="personal",
        )

        state, average, hold_count = export_gui.classify_force_state(
            recent_forces=[13.21, 13.18, 13.15, 13.12, 13.10, 13.06, 13.09, 13.16, 13.20, 13.16],
            previous_average=13.08,
            current_state="前进",
            hold_count=0,
            calibration=profile,
        )

        self.assertEqual(state, "屏住呼吸")
        self.assertGreater(average, 13.0)
        self.assertEqual(hold_count, 1)

    def test_classify_force_state_returns_no_change_when_signal_is_small(self):
        state, average, hold_count = export_gui.classify_force_state(
            recent_forces=[13.00, 13.25, 13.40, 13.55, 13.30, 13.05, 12.85, 12.95, 13.05, 13.15],
            previous_average=13.05,
            current_state="后退",
            hold_count=0,
        )

        self.assertEqual(state, "屏住呼吸")
        self.assertGreater(average, 13.0)
        self.assertEqual(hold_count, 0)

    def test_classify_force_state_prefers_inhale_when_rise_is_clear(self):
        profile = export_gui.CalibrationProfile(
            hold_force_threshold=0.2,
            hold_range_threshold=0.40,
            hold_diff_threshold=0.08,
            breathing_range=2.4,
            hold_range=0.22,
            median_amplitude=1.6,
            source="personal",
        )

        state, average, hold_count = export_gui.classify_force_state(
            recent_forces=[13.05, 13.06, 13.07, 13.12, 13.18, 13.24, 13.31, 13.39, 13.48, 13.57],
            previous_average=13.18,
            current_state="屏住呼吸",
            hold_count=1,
            calibration=profile,
        )

        self.assertEqual(state, "前进")
        self.assertGreater(average, 13.4)
        self.assertEqual(hold_count, 0)

    def test_classify_force_state_defaults_to_hold_when_not_moving(self):
        state, average, hold_count = export_gui.classify_force_state(
            recent_forces=[8.10, 8.18, 8.22],
            previous_average=8.14,
            current_state=None,
            hold_count=0,
        )

        self.assertEqual(state, "屏住呼吸")
        self.assertGreater(average, 8.1)
        self.assertEqual(hold_count, 0)

    def test_smooth_force_samples_reduces_small_hold_jitter(self):
        smoothed = export_gui.smooth_force_samples([10.0, 10.12, 9.96, 10.08, 10.02])

        self.assertEqual(len(smoothed), 5)
        self.assertAlmostEqual(smoothed[-1], 10.036, places=3)

    def test_smooth_force_samples_preserves_clear_rising_trend(self):
        smoothed = export_gui.smooth_force_samples([8.0, 8.3, 8.7, 9.1, 9.6])

        self.assertGreater(smoothed[-1] - smoothed[-2], 0.2)

    def test_smoothing_slider_value_maps_to_window_size(self):
        self.assertEqual(export_gui.smoothing_window_from_level(0), 1)
        self.assertEqual(export_gui.smoothing_window_from_level(3), 3)
        self.assertEqual(export_gui.smoothing_window_from_level(5), 5)
        self.assertEqual(export_gui.smoothing_window_from_level(10), 9)

    def test_update_smoothing_level_applies_immediately(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.smoothing_var = mock.Mock()
        app.smoothing_var.get.return_value = 8
        app.smoothing_label_var = mock.Mock()

        export_gui.smoothing_level = 5
        export_gui.smoothing_window = 5

        app._update_smoothing_level()

        self.assertEqual(export_gui.smoothing_level, 8)
        self.assertEqual(export_gui.smoothing_window, 7)
        app.smoothing_label_var.set.assert_called_once()

    def test_acquisition_sends_start_after_device_start_and_stop_on_exit(self):
        class AcquisitionDevice:
            def __init__(self):
                self.calls = []

            def enabled_sensor_info(self):
                return ["Force (N)"]

            def start(self, period=None):
                self.calls.append(("start", period))

            def read(self):
                export_gui.running = False
                return None

            def stop(self):
                self.calls.append(("stop",))

        fake_device = AcquisitionDevice()
        fake_sock = mock.Mock()
        statuses = []
        errors = []
        done_paths = []

        export_gui.GDX_AVAILABLE = True
        export_gui.gdx_device = fake_device
        export_gui.sock = fake_sock
        export_gui.calibration_running = False
        export_gui.running = False

        class ImmediateThread:
            def __init__(self, target=None, daemon=None):
                self.target = target

            def start(self):
                if self.target:
                    self.target()

            def is_alive(self):
                return False

            def join(self, timeout=None):
                pass

        with mock.patch.object(export_gui.threading, "Thread", ImmediateThread):
            with mock.patch.object(export_gui, "process_data_thread", lambda: None):
                with mock.patch.object(export_gui, "send_udp_thread", lambda: None):
                    with mock.patch.object(export_gui, "export_data", return_value="export.xlsx"):
                        with mock.patch.object(export_gui.time, "sleep", lambda _: None):
                            export_gui.acquisition_thread(
                                "p01",
                                statuses.append,
                                errors.append,
                                done_paths.append,
                            )

        self.assertEqual(errors, [])
        self.assertEqual(done_paths, ["export.xlsx"])
        self.assertEqual(fake_device.calls, [("start", export_gui.SAMPLE_PERIOD_MS), ("stop",)])
        self.assertEqual(
            fake_sock.sendto.call_args_list,
            [
                mock.call(b"START", (export_gui.UDP_IP, export_gui.UDP_PORT)),
                mock.call(b"STOP", (export_gui.UDP_IP, export_gui.UDP_PORT)),
            ],
        )
    def test_start_calibration_resets_state_and_updates_status(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.btn_calibrate = mock.Mock()
        app.btn_start = mock.Mock()
        app.calibration_var = mock.Mock()
        app._append_log = mock.Mock()
        export_gui.calibration_session = None
        export_gui.calibration_profile = None

        app._start_calibration()

        self.assertIsNotNone(export_gui.calibration_session)
        self.assertEqual(export_gui.calibration_session.stage, "breathing")
        app.btn_calibrate.config.assert_called()
        app.btn_start.config.assert_called_with(state=export_gui.tk.DISABLED)
        app.calibration_var.set.assert_called()
        app._append_log.assert_called()

    def test_start_calibration_sends_udp_zero_once(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.btn_calibrate = mock.Mock()
        app.btn_start = mock.Mock()
        app.calibration_var = mock.Mock()
        app._append_log = mock.Mock()
        fake_sock = mock.Mock()

        export_gui.sock = fake_sock
        export_gui.calibration_session = None
        export_gui.calibration_profile = None

        app._start_calibration()

        fake_sock.sendto.assert_called_once_with(b"0", (export_gui.UDP_IP, export_gui.UDP_PORT))

    def test_shimmer_precheck_prefers_662e_stream_and_parses_channels(self):
        streams = [
            FakeLslStreamInfo("Other", labels=["A"]),
            FakeLslStreamInfo("Shimmer_662E", labels=["GSR", "PPG_A13"]),
        ]

        result = export_gui.precheck_shimmer_lsl(
            resolve_streams=lambda timeout: streams,
            inlet_factory=lambda info: FakeLslInlet(info, sample=[3.2, 4.5]),
        )

        self.assertTrue(result.ok)
        self.assertEqual(result.stream_name, "Shimmer_662E")
        self.assertEqual(result.channel_names, ["GSR", "PPG_A13"])
        self.assertEqual(result.sample, [3.2, 4.5])

    def test_shimmer_precheck_failure_does_not_mark_ready(self):
        result = export_gui.precheck_shimmer_lsl(resolve_streams=lambda timeout: [])

        self.assertFalse(result.ok)
        self.assertIn("No Shimmer LSL stream", result.message)

    def test_on_start_does_not_call_shimmer_precheck(self):
        app = export_gui.ExportApp.__new__(export_gui.ExportApp)
        app.participant_entry = mock.Mock()
        app.participant_entry.get.return_value = "P01"
        app.btn_start = mock.Mock()
        app.btn_stop = mock.Mock()
        app.btn_export = mock.Mock()
        app.btn_calibrate = mock.Mock()
        app.export_path_var = mock.Mock()
        app.root = mock.Mock()
        app.root.after.side_effect = lambda _delay, callback: callback()
        export_gui.gdx_device = object()
        export_gui.calibration_running = False
        export_gui.shimmer_precheck = None

        class NoStartThread:
            def __init__(self, target=None, args=None, daemon=None):
                self.target = target
                self.args = args

            def start(self):
                pass

        with mock.patch.object(export_gui.threading, "Thread", NoStartThread):
            with mock.patch.object(export_gui, "precheck_shimmer_lsl") as precheck:
                app._on_start()

        precheck.assert_not_called()

    def test_export_data_writes_godirect_and_shimmer_sheets(self):
        export_gui.participant_id = "P01"
        export_gui.data_log = [
            {
                "Timestamp": "2026-06-14 13:00:00.000",
                "Force (N)": 1.2,
                "State": "屏住呼吸",
                "State Duration (s)": None,
            }
        ]
        export_gui.shimmer_data_log = [
            {
                "Timestamp": "2026-06-14 13:00:00.100",
                "Elapsed (s)": 0.1,
                "GSR": 3.2,
                "PPG_A13": 4.5,
            }
        ]
        export_gui.shimmer_channel_names = ["GSR", "PPG_A13"]

        written = {}

        class FakeWriter:
            def __init__(self, path, engine=None):
                self.path = path
                self.engine = engine

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def fake_to_excel(self, writer, sheet_name=None, index=False):
            written[sheet_name] = list(self.columns)

        with mock.patch.object(export_gui.pd, "ExcelWriter", FakeWriter):
            with mock.patch.object(export_gui.pd.DataFrame, "to_excel", fake_to_excel):
                path = export_gui.export_data()

        self.assertTrue(path.endswith(".xlsx"))
        self.assertIn("GoDirect", written)
        self.assertIn("Shimmer", written)
        self.assertIn("GSR", written["Shimmer"])

    def test_export_data_writes_shimmer_status_when_no_samples(self):
        export_gui.participant_id = "P01"
        export_gui.data_log = []
        export_gui.shimmer_data_log = []
        export_gui.shimmer_channel_names = ["GSR"]
        export_gui.shimmer_status_message = "Shimmer 未收到数据"

        written = {}

        class FakeWriter:
            def __init__(self, path, engine=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def fake_to_excel(self, writer, sheet_name=None, index=False):
            written[sheet_name] = list(self.columns)

        with mock.patch.object(export_gui.pd, "ExcelWriter", FakeWriter):
            with mock.patch.object(export_gui.pd.DataFrame, "to_excel", fake_to_excel):
                path = export_gui.export_data()

        self.assertTrue(path.endswith(".xlsx"))
        self.assertEqual(written["Shimmer"], ["Status", "Channel"])


if __name__ == "__main__":
    unittest.main()
