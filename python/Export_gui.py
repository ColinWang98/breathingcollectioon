# -*- coding: utf-8 -*-

import asyncio
import os
import socket
import statistics
import threading
import time
import tkinter as tk
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from tkinter import messagebox, scrolledtext, ttk

import pandas as pd

try:
    from gdx import gdx

    GDX_AVAILABLE = True
except Exception:
    GDX_AVAILABLE = False
    gdx = None


UDP_IP = "127.0.0.1"
UDP_PORT = 5005
EXPORT_DIR = r"C:\Users\ROG\ForceData"
SAMPLE_PERIOD_MS = 50
PLOT_MAX_POINTS = 600
PLOT_UPDATE_MS = 80
SMOOTHING_WINDOW = 5
MIN_STATE_COUNT = 8
HOLD_FORCE_THRESHOLD = 0.2
HOLD_DIFF_THRESHOLD = 0.06
HOLD_RANGE_THRESHOLD = 0.30
HOLD_WINDOW_SAMPLES = max(3, int(0.5 * 1000 / SAMPLE_PERIOD_MS))
HOLD_MIN_COUNT = 1
BREATHING_CALIBRATION_MIN_SAMPLES = 64
CALIBRATION_PLOT_STATE = "屏住呼吸"
SHIMMER_TARGET_ID = "662E"
SHIMMER_PRECHECK_TIMEOUT = 2.0
SHIMMER_CONSENSYS_LIBLSL = r"D:\Consensys_v2.0.23\Consensys_lib"
SHIMMER_STATUS_NOT_CHECKED = "Shimmer 未校验"
SHIMMER_STATUS_NO_DATA = "Shimmer 未收到数据"

STATE_COLORS = {
    "前进": "#1f77b4",
    "后退": "#d62728",
    "屏住呼吸": "#2ca02c",
}


state_lock = threading.Lock()
participant_id = ""
gdx_device = None
sock = None
force_index = 0
running = False
device_ready = False
connected = False
calibration_running = False

force_values = []
data_log = []
shimmer_data_log = []
sensor_queue = deque(maxlen=100)
udp_queue = deque(maxlen=100)
plot_queue = deque(maxlen=PLOT_MAX_POINTS)
shimmer_plot_queue = deque(maxlen=PLOT_MAX_POINTS)

previous_average = None
current_state = None
state_start_time = None
state_count = 0
last_sent_state = None
hold_count = 0
session_start_time = None
shimmer_precheck = None
shimmer_channel_names = []
shimmer_status_message = SHIMMER_STATUS_NOT_CHECKED


@dataclass
class CalibrationProfile:
    hold_force_threshold: float
    hold_range_threshold: float
    hold_diff_threshold: float
    breathing_range: float
    hold_range: float
    median_amplitude: float
    source: str = "personal"


@dataclass
class ShimmerPrecheckResult:
    ok: bool
    message: str
    stream_name: str = ""
    channel_names: list = field(default_factory=list)
    sample: list | None = None
    sample_timestamp: float | None = None
    stream_info: object | None = None


@dataclass
class PersonalCalibrationSession:
    stage: str = "breathing"
    breathing_samples: list = field(default_factory=list)
    hold_samples: list = field(default_factory=list)
    baseline: dict | None = None
    entered_hold: bool = False

    def start(self):
        self.stage = "breathing"
        self.breathing_samples.clear()
        self.hold_samples.clear()
        self.baseline = None
        self.entered_hold = False

    def add_breathing_sample(self, force):
        if self.stage == "await_hold" and self.baseline is not None:
            return {"type": "breathing_ready", "baseline": self.baseline}
        if self.stage != "breathing":
            return None

        self.breathing_samples.append(force)
        baseline = analyze_breathing_baseline(self.breathing_samples)
        if baseline is None:
            return None

        self.baseline = baseline
        self.stage = "await_hold"
        return {"type": "breathing_ready", "baseline": baseline}

    def begin_hold_capture(self):
        if self.stage != "await_hold":
            raise RuntimeError("breathing_not_ready")
        self.stage = "holding"
        self.hold_samples.clear()
        self.entered_hold = False

    def add_hold_sample(self, force):
        if self.stage != "holding" or self.baseline is None:
            return None

        self.hold_samples.append(force)
        if len(self.hold_samples) < HOLD_WINDOW_SAMPLES:
            return None

        recent = self.hold_samples[-HOLD_WINDOW_SAMPLES:]
        recent_range = max(recent) - min(recent)

        if not self.entered_hold:
            if recent_range <= self.baseline["enter_hold_range"]:
                self.entered_hold = True
            return None

        if recent_range >= self.baseline["resume_range"]:
            profile = build_calibration_profile(self.breathing_samples, self.hold_samples, self.baseline)
            self.stage = "complete"
            return {"type": "calibration_complete", "profile": profile}

        return None


calibration_session = None
calibration_profile = None
smoothing_level = 5
smoothing_window = SMOOTHING_WINDOW


def safe_close(device):
    try:
        if device.devices and device.devices[0]._loop.is_running():
            asyncio.run_coroutine_threadsafe(
                device.devices[0]._async_disconnect(),
                device.devices[0]._loop,
            )
        else:
            device.close()
    except Exception as exc:
        print(f"Error while closing device: {exc}")


def ensure_thread_event_loop():
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


def connect_ble_device(log_callback=None, connect_timeout=5.0, poll_interval=0.2):
    def emit(message):
        if log_callback:
            log_callback(message)

    if gdx is None:
        raise RuntimeError("未找到 gdx 模块，无法连接设备。")

    ensure_thread_event_loop()
    dev = gdx.gdx()
    emit("Starting BLE scan...")
    try:
        discovered = dev.discover_ble_devices()
    except Exception as exc:
        emit(f"BLE scan failed: {exc}")
    else:
        if discovered:
            summary = ", ".join(f"{name} (RSSI {rssi})" for name, rssi in discovered)
            emit(f"Discovered {len(discovered)} BLE device(s): {summary}")
        else:
            emit("Discovered 0 BLE device(s).")

    emit("Opening BLE device...")
    dev.open(connection="ble")
    if not getattr(dev, "devices", None):
        emit("Waiting for BLE device to report connected state...")
        deadline = time.monotonic() + connect_timeout
        while time.monotonic() < deadline:
            if getattr(dev, "devices", None):
                break
            time.sleep(poll_interval)

    emit("Selecting Force sensor (channel 1)...")
    dev.select_sensors([1])

    headers = dev.enabled_sensor_info()
    if not getattr(dev, "devices", None):
        raise RuntimeError("未检测到可连接的蓝牙设备。请确认设备已开机且蓝牙可用。")
    if not headers or "Force (N)" not in headers:
        raise RuntimeError("设备已打开，但未找到 Force (N) 传感器通道。")

    emit(f"Connected sensor channels: {', '.join(headers)}")
    return dev, headers.index("Force (N)")


def rolling_ranges(samples, window_size):
    if len(samples) < window_size:
        return []
    return [
        max(samples[index : index + window_size]) - min(samples[index : index + window_size])
        for index in range(len(samples) - window_size + 1)
    ]


def moving_average(samples, window_size):
    if len(samples) < window_size:
        return list(samples)
    return [
        sum(samples[index : index + window_size]) / window_size
        for index in range(len(samples) - window_size + 1)
    ]


def extract_extrema(samples, epsilon=0.01):
    smoothed = moving_average(samples, 3)
    if len(smoothed) < 3:
        return []

    extrema = []
    previous_sign = 0
    for index in range(1, len(smoothed)):
        diff = smoothed[index] - smoothed[index - 1]
        sign = 1 if diff > epsilon else (-1 if diff < -epsilon else 0)
        if sign == 0:
            continue
        if previous_sign and sign != previous_sign:
            extrema.append(smoothed[index - 1])
        previous_sign = sign
    return extrema


def analyze_breathing_baseline(samples):
    if len(samples) < BREATHING_CALIBRATION_MIN_SAMPLES:
        return None

    extrema = extract_extrema(samples)
    if len(extrema) < 6:
        return None

    amplitudes = [abs(extrema[index] - extrema[index - 1]) for index in range(1, len(extrema))]
    recent_amplitudes = amplitudes[-6:]
    if not recent_amplitudes:
        return None

    median_amplitude = statistics.median(recent_amplitudes)
    if median_amplitude < 1.0:
        return None

    amplitude_mean = statistics.mean(recent_amplitudes)
    amplitude_pstdev = statistics.pstdev(recent_amplitudes) if len(recent_amplitudes) > 1 else 0.0
    if amplitude_mean and (amplitude_pstdev / amplitude_mean) > 0.45:
        return None

    window_ranges = rolling_ranges(samples[-max(40, HOLD_WINDOW_SAMPLES * 4) :], HOLD_WINDOW_SAMPLES)
    if not window_ranges:
        return None

    breathing_range = statistics.median(window_ranges)
    if breathing_range < 0.3:
        return None

    return {
        "median_amplitude": median_amplitude,
        "breathing_range": breathing_range,
        "enter_hold_range": max(0.10, breathing_range * 0.45),
        "resume_range": max(0.25, breathing_range * 0.80),
        "hold_diff_threshold": max(HOLD_DIFF_THRESHOLD, median_amplitude * 0.08),
    }


def build_calibration_profile(breathing_samples, hold_samples, baseline):
    breathing_ranges = rolling_ranges(breathing_samples, HOLD_WINDOW_SAMPLES) or [baseline["breathing_range"]]
    hold_ranges = rolling_ranges(hold_samples, HOLD_WINDOW_SAMPLES) or [max(hold_samples) - min(hold_samples)]

    breathing_range = statistics.median(breathing_ranges)
    hold_range = statistics.quantiles(hold_ranges, n=4)[2] if len(hold_ranges) >= 4 else max(hold_ranges)
    hold_range_threshold = min(breathing_range * 0.70, max(hold_range + 0.05, hold_range * 1.35))
    hold_force_threshold = max(
        0.10,
        statistics.quantiles(hold_samples, n=4)[0] * 0.40 if len(hold_samples) >= 4 else min(hold_samples) * 0.40,
    )

    return CalibrationProfile(
        hold_force_threshold=hold_force_threshold,
        hold_range_threshold=hold_range_threshold,
        hold_diff_threshold=min(0.10, max(HOLD_DIFF_THRESHOLD, baseline["hold_diff_threshold"])),
        breathing_range=breathing_range,
        hold_range=hold_range,
        median_amplitude=baseline["median_amplitude"],
        source="personal",
    )


def format_calibration_summary(profile):
    return (
        f"已校准: 屏气波动≤{profile.hold_range_threshold:.2f}N, "
        f"变化阈值={profile.hold_diff_threshold:.2f}N"
    )


def _safe_stream_text(stream_info):
    parts = []
    for attr_name in ("name", "type", "source_id", "hostname"):
        attr = getattr(stream_info, attr_name, None)
        if not attr:
            continue
        try:
            value = attr()
        except Exception:
            value = ""
        if value:
            parts.append(str(value))
    return " ".join(parts)


def _score_shimmer_stream(stream_info):
    text = _safe_stream_text(stream_info).lower()
    if "shimmer_662e" in text:
        return 30
    if "662e" in text and "shimmer" in text:
        return 25
    if "662e" in text:
        return 20
    if "shimmer" in text:
        return 10
    return 0


def select_shimmer_stream(streams):
    candidates = [(stream, _score_shimmer_stream(stream)) for stream in streams]
    candidates = [candidate for candidate in candidates if candidate[1] > 0]
    if not candidates:
        return None
    return max(candidates, key=lambda candidate: candidate[1])[0]


def _node_is_empty(node):
    empty = getattr(node, "empty", None)
    if empty is None:
        return False
    try:
        return bool(empty())
    except Exception:
        return False


def extract_lsl_channel_names(stream_info):
    try:
        channel_count = int(stream_info.channel_count())
    except Exception:
        channel_count = 0

    labels = []
    try:
        channel = stream_info.desc().child("channels").child("channel")
        while channel is not None and not _node_is_empty(channel):
            label = channel.child_value("label")
            labels.append(label.strip() if label else "")
            channel = channel.next_sibling()
    except Exception:
        labels = []

    names = []
    for index in range(channel_count):
        label = labels[index] if index < len(labels) else ""
        names.append(label or f"Channel_{index + 1}")
    return names


def load_pylsl_api():
    if os.name == "nt" and os.path.isdir(SHIMMER_CONSENSYS_LIBLSL):
        try:
            os.add_dll_directory(SHIMMER_CONSENSYS_LIBLSL)
        except (AttributeError, OSError):
            pass
    import pylsl

    return pylsl


def precheck_shimmer_lsl(resolve_streams=None, inlet_factory=None, timeout=SHIMMER_PRECHECK_TIMEOUT):
    try:
        pylsl = None
        if resolve_streams is None:
            pylsl = load_pylsl_api()
            resolve_streams = lambda wait: pylsl.resolve_streams(wait_time=wait)

        streams = resolve_streams(timeout)
        stream_info = select_shimmer_stream(streams)
        if stream_info is None:
            return ShimmerPrecheckResult(False, "No Shimmer LSL stream found.")

        if inlet_factory is None:
            pylsl = pylsl or load_pylsl_api()
            inlet_factory = pylsl.StreamInlet

        inlet = inlet_factory(stream_info)
        sample, sample_timestamp = inlet.pull_sample(timeout=timeout)
        if sample is None:
            name = _safe_stream_text(stream_info) or "Shimmer stream"
            return ShimmerPrecheckResult(False, f"{name}: no sample received.", stream_info=stream_info)

        channel_names = extract_lsl_channel_names(stream_info)
        stream_name = getattr(stream_info, "name", lambda: "Shimmer")()
        return ShimmerPrecheckResult(
            ok=True,
            message=f"Shimmer stream ready: {stream_name}",
            stream_name=stream_name,
            channel_names=channel_names,
            sample=list(sample),
            sample_timestamp=sample_timestamp,
            stream_info=stream_info,
        )
    except Exception as exc:
        return ShimmerPrecheckResult(False, f"Shimmer precheck failed: {exc}")


def send_udp_signal(signal):
    if sock:
        try:
            sock.sendto(str(signal).encode(), (UDP_IP, UDP_PORT))
        except Exception:
            pass


def smoothing_window_from_level(level):
    level = max(0, min(10, int(level)))
    if level == 0:
        return 1
    if level <= 3:
        return 3
    if level <= 6:
        return 5
    if level <= 8:
        return 7
    return 9


def smooth_force_samples(samples, window_size=None):
    if window_size is None:
        window_size = smoothing_window
    smoothed = []
    for index in range(len(samples)):
        start = max(0, index - window_size + 1)
        window = samples[start : index + 1]
        smoothed.append(sum(window) / len(window))
    return smoothed


def export_data():
    with state_lock:
        pid = participant_id
        log = list(data_log)
        shimmer_log = list(shimmer_data_log)
        shimmer_channels = list(shimmer_channel_names)
        shimmer_status = shimmer_status_message
        state = current_state
        start_time = state_start_time

    if not log and not shimmer_log and shimmer_status == SHIMMER_STATUS_NOT_CHECKED:
        return None

    if state and start_time:
        state_duration = (datetime.now() - start_time).total_seconds()
        for entry in reversed(log):
            if entry["State"] == state and entry["State Duration (s)"] is None:
                entry["State Duration (s)"] = state_duration
            elif entry["State"] != state:
                break

    os.makedirs(EXPORT_DIR, exist_ok=True)
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    excel_file = os.path.join(EXPORT_DIR, f"force_data_{pid}_{timestamp_str}.xlsx")
    godirect_columns = [
        f"Participant_{pid}_Timestamp",
        f"Participant_{pid}_Force (N)",
        f"Participant_{pid}_State",
        f"Participant_{pid}_State Duration (s)",
    ]
    godirect_df = pd.DataFrame(log)
    if log:
        godirect_df.columns = godirect_columns
    else:
        godirect_df = pd.DataFrame(columns=godirect_columns)

    if shimmer_log:
        shimmer_df = pd.DataFrame(shimmer_log)
    else:
        channels = shimmer_channels or [""]
        shimmer_df = pd.DataFrame(
            [{"Status": shimmer_status or SHIMMER_STATUS_NO_DATA, "Channel": channel} for channel in channels]
        )

    with pd.ExcelWriter(excel_file, engine="openpyxl") as writer:
        godirect_df.to_excel(writer, sheet_name="GoDirect", index=False)
        shimmer_df.to_excel(writer, sheet_name="Shimmer", index=False)
    return excel_file


def classify_force_state(recent_forces, previous_average, current_state, hold_count, calibration=None):
    active_profile = calibration or calibration_profile
    hold_force_threshold = active_profile.hold_force_threshold if active_profile else HOLD_FORCE_THRESHOLD
    hold_range_threshold = active_profile.hold_range_threshold if active_profile else HOLD_RANGE_THRESHOLD
    hold_diff_threshold = active_profile.hold_diff_threshold if active_profile else HOLD_DIFF_THRESHOLD

    if len(recent_forces) < 3:
        return current_state or "屏住呼吸", previous_average, hold_count

    current_average = sum(recent_forces[-3:]) / 3
    if previous_average is None:
        return current_state or "屏住呼吸", current_average, hold_count

    difference = current_average - previous_average
    if len(recent_forces) >= HOLD_WINDOW_SAMPLES:
        hold_window = recent_forces[-HOLD_WINDOW_SAMPLES:]
        window_range = max(hold_window) - min(hold_window)
        if (
            current_average >= hold_force_threshold
            and window_range <= hold_range_threshold
            and abs(difference) <= max(0.10, hold_diff_threshold * 1.25)
        ):
            hold_count += 1
            if hold_count >= HOLD_MIN_COUNT:
                return "屏住呼吸", current_average, hold_count
            return current_state or "屏住呼吸", current_average, hold_count

    if difference > hold_diff_threshold:
        return "前进", current_average, 0
    if difference < -hold_diff_threshold:
        return "后退", current_average, 0

    return "屏住呼吸", current_average, 0


def process_data_thread():
    global previous_average, current_state, state_start_time
    global state_count, last_sent_state, hold_count

    raw_force_values = []

    while running:
        if not sensor_queue:
            time.sleep(0.001)
            continue

        force, timestamp_str, elapsed_time = sensor_queue.popleft()
        raw_force_values.append(force)
        if len(raw_force_values) > max(HOLD_WINDOW_SAMPLES, smoothing_window):
            raw_force_values.pop(0)

        smoothed_force = smooth_force_samples(raw_force_values, window_size=smoothing_window)[-1]
        force_values.append(smoothed_force)
        if len(force_values) > HOLD_WINDOW_SAMPLES:
            force_values.pop(0)

        signal_str = current_state or "屏住呼吸"
        if len(force_values) >= 3:
            signal_str, previous_average, hold_count = classify_force_state(
                recent_forces=force_values,
                previous_average=previous_average,
                current_state=current_state,
                hold_count=hold_count,
            )

            if signal_str != current_state:
                state_start_time = datetime.now()
                current_state = signal_str
                state_count = 0
            else:
                state_count += 1

            signal = 1 if signal_str == "前进" else (-1 if signal_str == "后退" else 0)
            if state_count >= MIN_STATE_COUNT and current_state != last_sent_state:
                udp_queue.append(signal)
                last_sent_state = current_state

        data_log.append(
            {
                "Timestamp": timestamp_str,
                "Force (N)": force,
                "State": current_state or "屏住呼吸",
                "State Duration (s)": None,
            }
        )
        plot_queue.append((elapsed_time, smoothed_force, signal_str))


def send_udp_thread():
    while running:
        if not udp_queue:
            time.sleep(0.001)
            continue

        signal = udp_queue.popleft()
        send_udp_signal(signal)


def append_shimmer_sample(sample, timestamp_str, elapsed_time, channel_names):
    row = {"Timestamp": timestamp_str, "Elapsed (s)": elapsed_time}
    for index, value in enumerate(sample):
        channel = channel_names[index] if index < len(channel_names) else f"Channel_{index + 1}"
        row[channel] = value
    shimmer_data_log.append(row)
    shimmer_plot_queue.append((elapsed_time, row))


def shimmer_acquisition_thread(precheck_result, start_monotonic):
    global shimmer_status_message

    if not precheck_result or not precheck_result.ok or precheck_result.stream_info is None:
        return

    try:
        pylsl = load_pylsl_api()
        inlet = pylsl.StreamInlet(precheck_result.stream_info)
        channel_names = precheck_result.channel_names or extract_lsl_channel_names(precheck_result.stream_info)
        shimmer_status_message = f"Shimmer 采集中: {precheck_result.stream_name}"
        while running:
            sample, _sample_timestamp = inlet.pull_sample(timeout=0.05)
            if sample is None:
                continue
            timestamp_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            append_shimmer_sample(list(sample), timestamp_str, time.time() - start_monotonic, channel_names)
    except Exception as exc:
        shimmer_status_message = f"Shimmer 采集中断: {exc}"


def acquisition_thread(participant_id_value, status_callback, error_callback, done_callback, shimmer_result=None):
    global participant_id, running, device_ready, sock, force_index
    global previous_average, current_state, state_start_time
    global state_count, last_sent_state, hold_count
    global session_start_time, shimmer_status_message

    participant_id = participant_id_value or "unknown"
    running = True
    device_ready = False
    force_values.clear()
    data_log.clear()
    shimmer_data_log.clear()
    previous_average = None
    current_state = None
    state_start_time = None
    state_count = 0
    last_sent_state = None
    hold_count = 0
    sensor_queue.clear()
    udp_queue.clear()
    plot_queue.clear()
    shimmer_plot_queue.clear()

    processor = sender = shimmer_worker = None
    collection_started = False
    try:
        if not GDX_AVAILABLE or gdx_device is None:
            raise RuntimeError("设备未连接，请先点击“连接设备”。")
        if calibration_running:
            raise RuntimeError("校准进行中，请先完成校准。")

        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        headers = gdx_device.enabled_sensor_info()
        if headers and "Force (N)" in headers:
            force_index = headers.index("Force (N)")
        else:
            force_index = 0

        gdx_device.start(period=SAMPLE_PERIOD_MS)
        send_udp_signal("START")
        collection_started = True
        device_ready = True
        session_start_time = datetime.now()
        status_callback("采集中...")

        processor = threading.Thread(target=process_data_thread, daemon=True)
        sender = threading.Thread(target=send_udp_thread, daemon=True)
        processor.start()
        sender.start()

        t0 = time.time()
        if shimmer_result and shimmer_result.ok and shimmer_result.stream_info is not None:
            shimmer_worker = threading.Thread(target=shimmer_acquisition_thread, args=(shimmer_result, t0), daemon=True)
            shimmer_worker.start()
        elif shimmer_result and shimmer_result.ok:
            shimmer_status_message = "Shimmer 已校验，但缺少 stream 信息，本次未启用"
        else:
            shimmer_status_message = "Shimmer 未启用，本次仅采集 Go Direct"

        while running and gdx_device:
            measurements = gdx_device.read()
            if measurements and measurements[force_index] != "NAN":
                force = max(0, min(float(measurements[force_index]), 50))
                timestamp_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                sensor_queue.append((force, timestamp_str, time.time() - t0))
            else:
                time.sleep(0.01)
    except Exception as exc:
        error_callback(str(exc))
    finally:
        device_ready = False
        running = False
        if collection_started:
            send_udp_signal("STOP")
        time.sleep(0.15)
        if processor and processor.is_alive():
            processor.join(timeout=1)
        if sender and sender.is_alive():
            sender.join(timeout=1)
        if shimmer_worker and shimmer_worker.is_alive():
            shimmer_worker.join(timeout=1)
        if gdx_device:
            try:
                gdx_device.stop()
            except Exception:
                pass
        done_callback(export_data())


def calibration_thread(status_callback, breathing_ready_callback, complete_callback, error_callback):
    global calibration_running

    try:
        if not GDX_AVAILABLE or gdx_device is None:
            raise RuntimeError("设备未连接，请先点击“连接设备”。")
        if calibration_session is None:
            raise RuntimeError("校准会话未初始化。")

        headers = gdx_device.enabled_sensor_info()
        local_force_index = headers.index("Force (N)") if headers and "Force (N)" in headers else 0

        gdx_device.start(period=SAMPLE_PERIOD_MS)
        status_callback("校准中：请自然呼吸，系统会自动判断。")
        t0 = time.time()
        while calibration_running and gdx_device:
            measurements = gdx_device.read()
            if not measurements or measurements[local_force_index] == "NAN":
                time.sleep(0.01)
                continue

            force = max(0, min(float(measurements[local_force_index]), 50))
            elapsed = time.time() - t0
            plot_queue.append((elapsed, force, CALIBRATION_PLOT_STATE))

            if calibration_session.stage == "breathing":
                event = calibration_session.add_breathing_sample(force)
                if event:
                    breathing_ready_callback(event["baseline"])
            elif calibration_session.stage == "holding":
                event = calibration_session.add_hold_sample(force)
                if event:
                    calibration_running = False
                    complete_callback(event["profile"])
                    break
            else:
                time.sleep(0.01)
    except Exception as exc:
        calibration_running = False
        error_callback(str(exc))
    finally:
        calibration_running = False
        if gdx_device:
            try:
                gdx_device.stop()
            except Exception:
                pass


class ExportApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("力传感器实时采集")
        self.root.minsize(820, 660)
        self.acq_thread = None
        self.connect_thread = None
        self.calibration_thread = None
        self.shimmer_precheck_thread = None
        self.after_id = None

        if not GDX_AVAILABLE:
            messagebox.showerror("错误", "未找到 gdx 模块，请检查 godirect 环境。")
            self.root.destroy()
            return

        self._build_ui()
        self._schedule_update()

    def _build_ui(self):
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill=tk.X)

        self.btn_connect = ttk.Button(top, text="连接设备", command=self._on_connect)
        self.btn_connect.pack(side=tk.LEFT, padx=4)
        self.btn_disconnect = ttk.Button(top, text="断开设备", command=self._on_disconnect, state=tk.DISABLED)
        self.btn_disconnect.pack(side=tk.LEFT, padx=4)

        ttk.Label(top, text="参与者 ID:").pack(side=tk.LEFT, padx=(12, 4))
        self.participant_entry = ttk.Entry(top, width=12)
        self.participant_entry.pack(side=tk.LEFT, padx=(0, 8))
        self.participant_entry.insert(0, "P01")

        self.btn_start = ttk.Button(top, text="开始采集", command=self._on_start)
        self.btn_start.pack(side=tk.LEFT, padx=4)
        self.btn_stop = ttk.Button(top, text="停止采集", command=self._on_stop, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=4)
        self.btn_export = ttk.Button(top, text="导出 Excel", command=self._on_export, state=tk.DISABLED)
        self.btn_export.pack(side=tk.LEFT, padx=4)
        self.btn_open_folder = ttk.Button(top, text="打开数据文件夹", command=self._open_export_folder)
        self.btn_open_folder.pack(side=tk.LEFT, padx=4)
        self.btn_calibrate = ttk.Button(top, text="校准阈值", command=self._on_calibrate)
        self.btn_calibrate.pack(side=tk.LEFT, padx=4)
        self.btn_check_shimmer = ttk.Button(top, text="校验 Shimmer", command=self._on_check_shimmer)
        self.btn_check_shimmer.pack(side=tk.LEFT, padx=4)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(top, textvariable=self.status_var).pack(side=tk.LEFT, padx=(16, 0))

        smoothing_frame = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        smoothing_frame.pack(fill=tk.X)
        ttk.Label(smoothing_frame, text="滤波强度:").pack(side=tk.LEFT)
        self.smoothing_var = tk.IntVar(value=smoothing_level)
        self.smoothing_scale = tk.Scale(
            smoothing_frame,
            from_=0,
            to=10,
            orient=tk.HORIZONTAL,
            showvalue=False,
            variable=self.smoothing_var,
            command=lambda _value: self._update_smoothing_level(),
            length=180,
        )
        self.smoothing_scale.pack(side=tk.LEFT, padx=(6, 8))
        self.smoothing_label_var = tk.StringVar()
        ttk.Label(smoothing_frame, textvariable=self.smoothing_label_var).pack(side=tk.LEFT)
        self._update_smoothing_level()

        state_frame = ttk.Frame(self.root, padding=8)
        state_frame.pack(fill=tk.X)
        ttk.Label(state_frame, text="当前状态:").pack(side=tk.LEFT, padx=(0, 8))
        self.state_var = tk.StringVar(value="--")
        self.state_label = ttk.Label(state_frame, textvariable=self.state_var, font=("Segoe UI", 16, "bold"))
        self.state_label.pack(side=tk.LEFT)

        self.show_phase_colors_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(state_frame, text="阶段着色", variable=self.show_phase_colors_var).pack(side=tk.RIGHT)

        self.export_path_var = tk.StringVar(value="")
        self.calibration_var = tk.StringVar(value="未校准，使用默认阈值")
        ttk.Label(state_frame, textvariable=self.calibration_var).pack(side=tk.RIGHT, padx=(0, 12))

        shimmer_frame = ttk.LabelFrame(self.root, text="Shimmer3 662E", padding=8)
        shimmer_frame.pack(fill=tk.BOTH, expand=False, padx=8, pady=(0, 8))
        self.shimmer_status_var = tk.StringVar(value=SHIMMER_STATUS_NOT_CHECKED)
        ttk.Label(shimmer_frame, textvariable=self.shimmer_status_var).pack(anchor=tk.W)
        self.shimmer_channel_listbox = tk.Listbox(
            shimmer_frame,
            selectmode=tk.MULTIPLE,
            height=4,
            exportselection=False,
        )
        self.shimmer_channel_listbox.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 8), pady=(8, 0))

        try:
            import matplotlib

            matplotlib.use("TkAgg")
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            from matplotlib.figure import Figure
        except ImportError:
            self.fig = self.ax = self.canvas = self.line = self.phase_scatter = None
            ttk.Label(self.root, text="未安装 matplotlib，无法显示实时曲线。").pack(pady=20)
        else:
            self.fig = Figure(figsize=(6, 3), dpi=100)
            self.ax = self.fig.add_subplot(111)
            self.ax.set_xlabel("Time (s)")
            self.ax.set_ylabel("Force (N)")
            self.ax.set_title("Live Force")
            self.ax.grid(True, alpha=0.3)
            (self.line,) = self.ax.plot([], [], color="#3a3a3a", linewidth=1.3)
            self.phase_scatter = self.ax.scatter([], [], s=18, alpha=0.85, zorder=3)
            self.phase_scatter.set_visible(True)
            self.ax.set_xlim(0, 30)
            self.ax.set_ylim(0, 50)
            self.canvas = FigureCanvasTkAgg(self.fig, master=self.root)
            self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

            self.shimmer_fig = Figure(figsize=(6, 2), dpi=100)
            self.shimmer_ax = self.shimmer_fig.add_subplot(111)
            self.shimmer_ax.set_xlabel("Time (s)")
            self.shimmer_ax.set_title("Shimmer Live")
            self.shimmer_ax.grid(True, alpha=0.3)
            self.shimmer_lines = {}
            self.shimmer_canvas = FigureCanvasTkAgg(self.shimmer_fig, master=shimmer_frame)
            self.shimmer_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, pady=(8, 0))

        log_frame = ttk.LabelFrame(self.root, text="BLE Log", padding=8)
        log_frame.pack(fill=tk.BOTH, expand=False, padx=8, pady=(0, 8))
        self.log_text = scrolledtext.ScrolledText(log_frame, height=8, state=tk.DISABLED, wrap=tk.WORD)
        self.log_text.pack(fill=tk.BOTH, expand=True)

    def _append_log(self, message):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.config(state=tk.NORMAL)
        self.log_text.insert(tk.END, f"[{timestamp}] {message}\n")
        self.log_text.see(tk.END)
        self.log_text.config(state=tk.DISABLED)

    def _update_smoothing_level(self):
        global smoothing_level, smoothing_window

        smoothing_level = int(self.smoothing_var.get())
        smoothing_window = smoothing_window_from_level(smoothing_level)
        self.smoothing_label_var.set(f"{smoothing_level} / 10  (窗口 {smoothing_window})")

    def _clear_log(self):
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.config(state=tk.DISABLED)

    def _on_check_shimmer(self):
        if running:
            messagebox.showwarning("提示", "采集中无法校验 Shimmer，请先停止采集。")
            return
        if self.shimmer_precheck_thread and self.shimmer_precheck_thread.is_alive():
            messagebox.showinfo("提示", "Shimmer 校验正在进行。")
            return

        self.shimmer_status_var.set("正在校验 Shimmer...")
        self.btn_check_shimmer.config(state=tk.DISABLED)
        self._append_log("Shimmer precheck requested.")
        self.shimmer_precheck_thread = threading.Thread(target=self._shimmer_precheck_worker, daemon=True)
        self.shimmer_precheck_thread.start()

    def _shimmer_precheck_worker(self):
        result = precheck_shimmer_lsl()
        self.root.after(0, lambda: self._finalize_shimmer_precheck(result))

    def _populate_shimmer_channels(self, channels):
        self.shimmer_channel_listbox.delete(0, tk.END)
        for channel in channels:
            self.shimmer_channel_listbox.insert(tk.END, channel)
        for index in range(min(4, len(channels))):
            self.shimmer_channel_listbox.selection_set(index)

    def _finalize_shimmer_precheck(self, result):
        global shimmer_precheck, shimmer_channel_names, shimmer_status_message

        shimmer_precheck = result
        shimmer_channel_names = list(result.channel_names)
        if result.ok:
            shimmer_status_message = (
                f"Shimmer ready: {result.stream_name}, {len(result.channel_names)} channel(s)"
            )
            self.shimmer_status_var.set(shimmer_status_message)
            self._populate_shimmer_channels(result.channel_names)
            self._append_log(shimmer_status_message)
        else:
            shimmer_status_message = SHIMMER_STATUS_NO_DATA
            self.shimmer_status_var.set(f"{SHIMMER_STATUS_NO_DATA}: {result.message}")
            self._populate_shimmer_channels([])
            self._append_log(f"Shimmer precheck failed: {result.message}")
        self.btn_check_shimmer.config(state=tk.NORMAL)

    def _on_connect(self):
        global connected

        if not GDX_AVAILABLE:
            messagebox.showerror("错误", "未找到 gdx 模块，无法连接设备。")
            return
        if gdx_device is not None or (self.connect_thread and self.connect_thread.is_alive()):
            messagebox.showinfo("提示", "设备已连接。")
            return

        connected = False
        self._clear_log()
        self._append_log("Connect requested from GUI.")
        self.status_var.set("正在连接设备...")
        self.btn_connect.config(state=tk.DISABLED)
        self.btn_disconnect.config(state=tk.DISABLED)
        self.connect_thread = threading.Thread(target=self._connect_worker, daemon=True)
        self.connect_thread.start()

    def _connect_worker(self):
        try:
            device, detected_force_index = connect_ble_device(log_callback=self._queue_log, connect_timeout=12.0)
            self.root.after(0, lambda: self._finalize_connect_success(device, detected_force_index))
        except Exception as exc:
            self.root.after(0, lambda: self._finalize_connect_failure(exc))

    def _queue_log(self, message):
        self.root.after(0, lambda: self._append_log(message))

    def _finalize_connect_success(self, device, detected_force_index):
        global gdx_device, sock, force_index, connected

        gdx_device = device
        force_index = detected_force_index
        if sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        connected = True
        self._append_log("BLE connection established.")
        self.btn_connect.config(state=tk.DISABLED)
        self.btn_disconnect.config(state=tk.NORMAL)
        self.status_var.set("设备已连接")
        messagebox.showinfo("连接成功", "蓝牙设备连接成功，可以开始采集。")

    def _finalize_connect_failure(self, exc):
        global gdx_device, connected

        gdx_device = None
        connected = False
        self._append_log(f"Connection failed: {exc}")
        self.btn_connect.config(state=tk.NORMAL)
        self.btn_disconnect.config(state=tk.DISABLED)
        self.status_var.set("连接失败")
        messagebox.showerror("连接失败", str(exc))

    def _on_disconnect(self):
        global gdx_device, sock, running, connected, calibration_running

        if gdx_device is None:
            messagebox.showinfo("提示", "当前没有连接的设备。")
            return

        running = False
        calibration_running = False
        try:
            gdx_device.stop()
        except Exception:
            pass
        try:
            safe_close(gdx_device)
        except Exception:
            pass
        gdx_device = None
        if sock:
            try:
                sock.close()
            except Exception:
                pass
            sock = None
        connected = False
        self.btn_connect.config(state=tk.NORMAL)
        self.btn_disconnect.config(state=tk.DISABLED)
        self.btn_calibrate.config(text="校准阈值", state=tk.NORMAL)
        self._append_log("Device disconnected.")
        self.status_var.set("已断开设备")

    def _on_calibrate(self):
        if gdx_device is None:
            messagebox.showwarning("提示", "请先连接设备。")
            return
        if running:
            messagebox.showwarning("提示", "采集中无法校准，请先停止采集。")
            return

        if calibration_running and calibration_session and calibration_session.stage == "await_hold":
            self._begin_hold_capture()
            return
        if calibration_running:
            messagebox.showinfo("提示", "校准进行中，请按提示操作。")
            return

        self._start_calibration()

    def _start_calibration(self):
        global calibration_profile, calibration_session, calibration_running

        calibration_profile = None
        calibration_session = PersonalCalibrationSession()
        calibration_session.start()
        calibration_running = True
        plot_queue.clear()

        self.btn_start.config(state=tk.DISABLED)
        self.btn_calibrate.config(text="自然呼吸中...", state=tk.DISABLED)
        self.calibration_var.set("校准中：请自然呼吸，系统自动判断完成")
        if hasattr(self, "status_var"):
            self.status_var.set("校准中...")
        self._append_log("Calibration started: collecting natural breathing.")
        send_udp_signal(0)

        if hasattr(self, "root"):
            self.calibration_thread = threading.Thread(target=self._calibration_worker, daemon=True)
            self.calibration_thread.start()

    def _begin_hold_capture(self):
        calibration_session.begin_hold_capture()
        self.btn_calibrate.config(text="屏气中...", state=tk.DISABLED)
        self.calibration_var.set("校准中：请开始屏气，恢复呼吸后自动结束")
        self.status_var.set("校准中：屏气")
        self._append_log("Calibration breathing baseline accepted. Hold capture started.")

    def _calibration_worker(self):
        calibration_thread(
            status_callback=lambda message: self.root.after(0, lambda: self.status_var.set(message)),
            breathing_ready_callback=lambda baseline: self.root.after(
                0, lambda: self._on_calibration_breathing_ready(baseline)
            ),
            complete_callback=lambda profile: self.root.after(0, lambda: self._on_calibration_complete(profile)),
            error_callback=lambda message: self.root.after(0, lambda: self._on_calibration_error(message)),
        )

    def _on_calibration_breathing_ready(self, baseline):
        self.btn_calibrate.config(text="开始屏气", state=tk.NORMAL)
        self.calibration_var.set(
            f"自然呼吸已识别: 振幅≈{baseline['median_amplitude']:.2f}N，点击开始屏气"
        )
        self.status_var.set("校准中：等待开始屏气")
        self._append_log("Natural breathing baseline captured. Waiting for hold start.")

    def _on_calibration_complete(self, profile):
        global calibration_profile

        calibration_profile = profile
        self.btn_calibrate.config(text="重新校准", state=tk.NORMAL)
        self.btn_start.config(state=tk.NORMAL)
        self.calibration_var.set(format_calibration_summary(profile))
        self.status_var.set("校准完成")
        self._append_log(f"Calibration completed. {format_calibration_summary(profile)}")
        messagebox.showinfo("校准完成", format_calibration_summary(profile))

    def _on_calibration_error(self, message):
        global calibration_running

        calibration_running = False
        self.btn_calibrate.config(text="校准阈值", state=tk.NORMAL)
        self.btn_start.config(state=tk.NORMAL)
        self.calibration_var.set("校准失败，使用默认阈值")
        self.status_var.set("校准失败")
        self._append_log(f"Calibration failed: {message}")
        messagebox.showerror("校准失败", message)

    def _on_start(self):
        pid = self.participant_entry.get().strip()
        if not pid:
            messagebox.showwarning("提示", "请输入参与者 ID。")
            return
        if gdx_device is None:
            messagebox.showwarning("提示", "请先点击“连接设备”。")
            return
        if calibration_running:
            messagebox.showwarning("提示", "校准进行中，请先完成校准。")
            return

        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        self.btn_export.config(state=tk.DISABLED)
        self.btn_calibrate.config(state=tk.DISABLED)
        self.export_path_var.set("")

        active_shimmer = shimmer_precheck if shimmer_precheck and shimmer_precheck.ok else None
        if hasattr(self, "log_text"):
            if active_shimmer:
                self._append_log(f"Shimmer enabled for this session: {active_shimmer.stream_name}")
            else:
                self._append_log("Shimmer not enabled for this session; collecting Go Direct only.")

        def status(message):
            self.status_var.set(message)

        def on_error(message):
            self.root.after(0, lambda: self._acq_done(None, error=message))

        def on_done(path):
            self.root.after(0, lambda: self._acq_done(path))

        self.acq_thread = threading.Thread(
            target=acquisition_thread,
            args=(pid, status, on_error, on_done, active_shimmer),
            daemon=True,
        )
        self.acq_thread.start()

    def _on_stop(self):
        global running

        running = False
        self.status_var.set("正在停止...")

    def _acq_done(self, export_path, error=None):
        self.btn_start.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self.btn_export.config(state=tk.NORMAL)
        if hasattr(self, "btn_check_shimmer"):
            self.btn_check_shimmer.config(state=tk.NORMAL)
        if hasattr(self, "shimmer_status_var"):
            self.shimmer_status_var.set(shimmer_status_message)
        self.btn_calibrate.config(text="重新校准" if calibration_profile else "校准阈值", state=tk.NORMAL)
        if error:
            self.status_var.set("错误")
            messagebox.showerror("采集错误", error)
            return

        self.status_var.set("已停止")
        if export_path:
            self.export_path_var.set(export_path)
            messagebox.showinfo("导出完成", f"数据已导出至:\n{export_path}")

    def _on_export(self):
        path = export_data()
        if path:
            self.export_path_var.set(path)
            messagebox.showinfo("导出完成", f"数据已导出至:\n{path}")
        else:
            messagebox.showinfo("提示", "当前无数据可导出。")

    def _open_export_folder(self):
        export_path = self.export_path_var.get().strip()
        target_dir = os.path.dirname(export_path) if export_path else EXPORT_DIR
        if not target_dir:
            target_dir = EXPORT_DIR

        if not os.path.exists(target_dir):
            try:
                os.makedirs(target_dir, exist_ok=True)
            except OSError as exc:
                messagebox.showerror("打开失败", str(exc))
                return

        try:
            os.startfile(target_dir)
        except AttributeError:
            messagebox.showerror("打开失败", "当前系统不支持直接打开文件夹。")
        except OSError as exc:
            messagebox.showerror("打开失败", str(exc))

    def _schedule_update(self):
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self._update_ui()
        self.after_id = self.root.after(PLOT_UPDATE_MS, self._schedule_update)

    def _selected_shimmer_channels(self):
        channels = list(shimmer_channel_names)
        listbox = getattr(self, "shimmer_channel_listbox", None)
        if not listbox or not channels:
            return channels[:4]

        selected = [channels[index] for index in listbox.curselection() if index < len(channels)]
        return selected or channels[:4]

    def _update_shimmer_ui(self):
        if hasattr(self, "shimmer_status_var"):
            self.shimmer_status_var.set(shimmer_status_message)

        canvas = getattr(self, "shimmer_canvas", None)
        shimmer_ax = getattr(self, "shimmer_ax", None)
        shimmer_lines = getattr(self, "shimmer_lines", None)
        if not canvas or not shimmer_ax or shimmer_lines is None:
            return

        points = list(shimmer_plot_queue)
        selected_channels = self._selected_shimmer_channels()
        for channel, line in shimmer_lines.items():
            if channel not in selected_channels:
                line.set_data([], [])

        if not points or not selected_channels:
            canvas.draw_idle()
            return

        t_values = [point[0] for point, _row in points]
        for channel in selected_channels:
            if channel not in shimmer_lines:
                (shimmer_lines[channel],) = shimmer_ax.plot([], [], linewidth=1.1, label=channel)
            y_values = [row.get(channel) for _elapsed, row in points]
            valid_points = [(x, y) for x, y in zip(t_values, y_values) if isinstance(y, (int, float))]
            if not valid_points:
                shimmer_lines[channel].set_data([], [])
                continue
            x_data, y_data = zip(*valid_points)
            shimmer_lines[channel].set_data(x_data, y_data)

        t_max = max(t_values)
        shimmer_ax.set_xlim(max(0, t_max - 30), t_max + 0.5)
        shimmer_ax.relim()
        shimmer_ax.autoscale_view(scalex=False, scaley=True)
        shimmer_ax.legend(loc="upper right", fontsize=8)
        canvas.draw_idle()

    def _update_ui(self):
        with state_lock:
            state = current_state or "--"
            points = list(plot_queue)

        self.state_var.set(state)
        if self.canvas and points:
            t_values = [point[0] for point in points]
            f_values = [point[1] for point in points]
            self.line.set_data(t_values, f_values)

            if self.show_phase_colors_var.get() and self.phase_scatter:
                offsets = [(point[0], point[1]) for point in points]
                colors = [STATE_COLORS.get(point[2], STATE_COLORS["屏住呼吸"]) for point in points]
                self.phase_scatter.set_offsets(offsets)
                self.phase_scatter.set_facecolors(colors)
                if hasattr(self.phase_scatter, "set_visible"):
                    self.phase_scatter.set_visible(True)
            elif self.phase_scatter:
                self.phase_scatter.set_offsets([])
                if hasattr(self.phase_scatter, "set_visible"):
                    self.phase_scatter.set_visible(False)

            t_max = max(t_values)
            self.ax.set_xlim(max(0, t_max - 30), t_max + 0.5)
            self.canvas.draw_idle()
        self._update_shimmer_ui()

    def run(self):
        if not GDX_AVAILABLE:
            return
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.mainloop()

    def _on_close(self):
        global running, calibration_running

        running = False
        calibration_running = False
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self.root.destroy()


if __name__ == "__main__":
    app = ExportApp()
    app.run()
