# Godirect 力传感器采集

这是从 `godirect-examples` 迁移并扩展的采集程序，支持 Vernier Go Direct 力传感器的实时显示、状态判断、UDP 输出和 Excel 导出。图形界面版本还可以订阅 Consensys 发布的 Shimmer3 662E LSL 数据流，用于同步实时显示和保存 Shimmer 原始数据。

## 环境

- Python 3.x
- 安装依赖：

```bash
pip install -r python/requirements.txt
```

- Go Direct 采集依赖 `godirect`，本项目自带 `python/gdx` 封装。
- Shimmer3 662E 采集依赖 `pylsl`，并要求 Shimmer 已通过蓝牙连接到 Consensys，由 Consensys 发布 LSL stream。

## 图形界面采集

```bash
cd python
python Export_gui.py
```

### 只采集 Go Direct

1. 打开程序后点击 **连接设备**。
2. 输入参与者 ID。
3. 点击 **开始采集**。
4. 点击 **停止采集** 后，程序会自动导出 Excel 到 `C:\Users\ROG\ForceData`。

Go Direct 数据会继续用于实时曲线、前进/后退/屏住呼吸状态判断、UDP 输出和校准。

### 同步采集 Shimmer3 662E

1. 先在 Consensys 中通过蓝牙连接 Shimmer3 662E。
2. 在 Consensys 中启动或确认 Shimmer 的 LSL 输出。
3. 回到本程序，点击 **校验 Shimmer**。
4. 校验成功后，界面会显示 Shimmer stream 名称和通道数量，并在 Shimmer 区域列出通道。
5. 点击 **连接设备** 连接 Go Direct。
6. 输入参与者 ID，点击 **开始采集**。
7. 点击 **停止采集** 后，程序会导出同一个 Excel 文件。

Shimmer 校验失败不会阻止 Go Direct 开始采集。未校验或校验失败时，点击 **开始采集** 会只采集 Go Direct，并在日志中提示本次未启用 Shimmer。

## 导出文件

导出目录：

```text
C:\Users\ROG\ForceData
```

图形界面导出的 Excel 包含：

- `GoDirect` sheet：时间戳、力值、状态、状态持续时间。
- `Shimmer` sheet：Shimmer 时间戳、相对实验开始时间、全部 LSL 通道数据。

如果本次没有收到 Shimmer 样本，`Shimmer` sheet 会写入状态说明，Go Direct 数据仍会正常保存。

## 命令行采集

命令行版本只采集 Go Direct，不包含 Shimmer LSL 同步功能。

```bash
cd python
python Export.py
```

按提示输入参与者 ID，使用 `Ctrl+C` 停止后自动导出。

## 目录说明

- `python/gdx`：GDX 设备封装，基于 `godirect`。
- `python/Export.py`：命令行采集脚本。
- `python/Export_gui.py`：图形界面采集程序，包含 Go Direct 和 Shimmer3 662E LSL 同步采集。
- `python/requirements.txt`：Python 依赖。
- `python/dist/Export_gui.exe`：已打包的单文件 exe。

## 重新打包 exe

```bash
cd python
pip install pyinstaller godirect pandas openpyxl matplotlib pylsl
pyinstaller --noconfirm Export_gui.spec
```

生成文件：

```text
python\dist\Export_gui.exe
```

如果 Shimmer 校验提示找不到 LSL 库，请确认 `pylsl` 已安装，并确认 Consensys 安装目录中的 `liblsl64.dll` 可用。程序会优先使用 Python 环境可加载的 LSL 库，并尝试 fallback 到 `D:\Consensys_v2.0.23\Consensys_lib`。
