import time
from gdx import gdx
import socket
import pandas as pd
from datetime import datetime
import os
from collections import deque
import threading
import asyncio

# 安全关闭设备函数
def safe_close(device):
    try:
        if device.devices and device.devices[0]._loop.is_running():
            asyncio.run_coroutine_threadsafe(device.devices[0]._async_disconnect(), device.devices[0]._loop)
        else:
            device.close()
    except Exception as e:
        print(f"Error while closing device: {e}")

# 导出数据函数
def export_data():
    if data_log:
        # 计算最后一次状态的持续时间
        if current_state and state_start_time:
            state_duration = (datetime.now() - state_start_time).total_seconds()
            for entry in reversed(data_log):
                if entry["State"] == current_state and entry["State Duration (s)"] is None:
                    entry["State Duration (s)"] = state_duration
                elif entry["State"] != current_state:
                    break

        # 生成文件名，基于当前时间和参与者 ID
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        excel_file = os.path.join(EXPORT_DIR, f"force_data_{participant_id}_{timestamp_str}.xlsx")

        # 使用 pandas 创建 DataFrame 并保存
        df = pd.DataFrame(data_log)
        df.columns = [
            f"Participant_{participant_id}_Timestamp",
            f"Participant_{participant_id}_Force (N)",
            f"Participant_{participant_id}_State",
            f"Participant_{participant_id}_State Duration (s)"
        ]
        df.to_excel(excel_file, index=False)
        print(f"Data exported to: {excel_file}")
    else:
        print("No data to export.")

# 初始化 GDX 设备
gdx_device = gdx.gdx()
gdx_device.open(connection='ble')
gdx_device.select_sensors([1])  # 只选择通道 1：Force (N)
gdx_device.start(period=50)     # 采样周期 50ms

# UDP 设置
UDP_IP = "127.0.0.1"
UDP_PORT = 5005
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

# 获取列头信息
column_headers = gdx_device.enabled_sensor_info()
print("Column headers:", column_headers)
force_index = column_headers.index("Force (N)")

# 获取参与者 ID
participant_id = input("Please enter participant ID: ")

# 存储数据
force_values = []  # 用于计算平均值的最近三个力值
data_log = []      # 存储所有带时间戳、状态和持续时间的数据
previous_average = None
current_state = None  # 跟踪当前状态
state_start_time = None  # 当前状态的开始时间
state_count = 0  # 状态持续计数器
MIN_STATE_COUNT = 8  # 状态必须持续的最小50ms周期数（这里设置为3，表示150ms）
last_sent_state = None  # 上次发送的状态

# 屏气检测相关参数
hold_count = 0  # 连续满足“屏气条件”的计数
HOLD_FORCE_THRESHOLD = 0.3  # 认为在屏气区间的最小力值，可根据实验调整
HOLD_DIFF_THRESHOLD = 0.01  # 认为斜率接近 0 的阈值
HOLD_MIN_COUNT = 10  # 连续多少个周期满足条件才判定为屏气（10×50ms≈0.5s）

# 指定导出文件夹
EXPORT_DIR = r"C:\Users\ROG\ForceData"
os.makedirs(EXPORT_DIR, exist_ok=True)

# 打印间隔设置
PRINT_INTERVAL = 1  # 每秒打印一次
last_print_time = time.time()

# 初始化队列
sensor_queue = deque(maxlen=100)  # 缓存传感器数据
udp_queue = deque(maxlen=100)     # 缓存待发送的 UDP 数据

# 线程控制标志
running = True

# 数据处理线程函数
def process_data():
    global force_values, previous_average, current_state, state_start_time, state_count, last_sent_state, hold_count
    
    while running:
        if len(sensor_queue) > 0:
            # 从队列获取数据
            force, timestamp_str = sensor_queue.popleft()
            
            # 添加新的力值并保持最多三个值
            force_values.append(force)
            if len(force_values) > 3:
                force_values.pop(0)
                
            # 计算平均值并处理信号
            if len(force_values) == 3:
                current_average = sum(force_values) / len(force_values)
                
                # 比较前后平均值
                if previous_average is not None:
                    forward_threshold = 0.06  # 前进阈值
                    backward_threshold = -0.06  # 后退阈值
                    
                    difference = current_average - previous_average

                    if difference > forward_threshold:
                        # 明显前进，重置屏气计数
                        signal, signal_str = 1, "前进"
                        hold_count = 0
                    elif difference < backward_threshold:
                        # 明显后退，重置屏气计数
                        signal, signal_str = -1, "后退"
                        hold_count = 0
                    else:
                        # 处于前进/后退阈值之间，考虑是否进入屏气
                        if current_average >= HOLD_FORCE_THRESHOLD and abs(difference) <= HOLD_DIFF_THRESHOLD:
                            # 力值较高且斜率接近 0，认为在屏气平台附近
                            hold_count += 1
                            if hold_count >= HOLD_MIN_COUNT:
                                signal, signal_str = 0, "屏住呼吸"
                            else:
                                # 尚未达到稳定时间前，保持上一状态，减少抖动
                                if current_state == "前进":
                                    signal, signal_str = 1, "前进"
                                elif current_state == "后退":
                                    signal, signal_str = -1, "后退"
                                else:
                                    signal, signal_str = 0, "屏住呼吸"
                        else:
                            # 不满足屏气条件，清零计数并保持当前状态
                            hold_count = 0
                            if current_state == "前进":
                                signal, signal_str = 1, "前进"
                            elif current_state == "后退":
                                signal, signal_str = -1, "后退"
                            else:
                                signal, signal_str = 0, "屏住呼吸"
                        
                    # 检查状态是否切换
                    if signal_str != current_state:
                        if current_state is not None:
                            # 计算前一状态的持续时间
                            state_duration = (datetime.now() - state_start_time).total_seconds()
                            print(f"State changed from {current_state} to {signal_str}, Duration: {state_duration:.6f} s")
                            
                        # 更新新状态的开始时间
                        state_start_time = datetime.now()
                        current_state = signal_str
                        state_count = 0  # 重置状态计数器
                    else:
                        state_count += 1  # 相同状态计数加1
                        
                    # 只有当状态持续足够长且与上次发送的状态不同时才发送
                    if state_count >= MIN_STATE_COUNT and current_state != last_sent_state:
                        udp_queue.append(signal)
                        last_sent_state = current_state
                        print(f"Sending state change after {state_count * 0.05:.6f} seconds")
                    
                # 更新前一个平均值
                previous_average = current_average
                
            # 添加带时间戳的数据到日志
            data_log.append({
                "Timestamp": timestamp_str,
                "Force (N)": force,
                "State": current_state or "无变化",
                "State Duration (s)": None
            })
        else:
            time.sleep(0.001)  # 短暂休眠以避免CPU过度使用

# UDP发送线程函数
def send_udp():
    while running:
        if len(udp_queue) > 0:
            signal = udp_queue.popleft()
            sock.sendto(str(signal).encode(), (UDP_IP, UDP_PORT))
        else:
            time.sleep(0.001)

try:
    # 启动数据处理线程
    data_process_thread = threading.Thread(target=process_data, daemon=True)
    data_process_thread.start()
    
    # 启动UDP发送线程
    udp_thread = threading.Thread(target=send_udp, daemon=True)
    udp_thread.start()
    
    while True:
        # 处理传感器数据
        measurements = gdx_device.read()
        if measurements and measurements[force_index] != "NAN":
            force = max(0, min(measurements[force_index], 50))  # 限制 0-50N
            timestamp_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            
            # 将数据添加到传感器队列
            sensor_queue.append((force, timestamp_str))
            
            # 控制打印频率
            if time.time() - last_print_time >= PRINT_INTERVAL:
                if data_log:
                    latest_entry = data_log[-1]
                    print(f"Timestamp: {latest_entry['Timestamp']}, Force: {latest_entry['Force (N)']:.4f} N, State: {latest_entry['State']}")
                last_print_time = time.time()

except KeyboardInterrupt:
    print("\n程序被用户中断")

finally:
    # 设置线程结束标志
    running = False
    
    # 等待线程结束
    data_process_thread.join(timeout=1)
    udp_thread.join(timeout=1)
    
    # 停止并关闭设备
    gdx_device.stop()
    safe_close(gdx_device)
    sock.close()
    
    # 导出数据
    export_data()
    print("程序已停止。")