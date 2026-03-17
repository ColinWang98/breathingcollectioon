# Godirect 力传感器采集

从 `godirect-examples` 迁移的力传感器采集项目，支持命令行采集与图形界面实时显示。

## 环境

- Python 3.x
- 安装依赖：`pip install -r python/requirements.txt`
- 需安装 [godirect](https://github.com/vernierst/godirect-py)（若使用系统 Python，可 `pip install godirect`）；本项目自带 `python/gdx` 封装。

## 运行方式

### 方式一：直接运行 exe（无需安装 Python）

双击或运行：

```
python\dist\Export_gui.exe
```

首次运行会稍慢（解压内嵌依赖）。数据导出路径：`C:\Users\ROG\ForceData`。

### 方式二：图形界面（源码运行）

```bash
cd python
python Export_gui.py
```

- 输入参与者 ID，点击 **开始采集** 连接蓝牙设备并开始采集。
- 界面实时显示力值曲线和当前状态（前进 / 后退 / 屏住呼吸）。
- 点击 **停止采集** 后自动导出 Excel 到 `C:\Users\ROG\ForceData`。
- 停止后也可点击 **导出 Excel** 再次导出。

### 命令行采集（无界面）

```bash
cd python
python Export.py
```

按提示输入参与者 ID，Ctrl+C 停止后自动导出。

## 目录说明

- `python/gdx`：GDX 设备封装（基于 godirect）
- `python/Export.py`：命令行采集脚本
- `python/Export_gui.py`：带实时曲线的图形界面采集
- `python/requirements.txt`：Python 依赖
- `python/dist/Export_gui.exe`：打包好的单文件 exe（需先执行打包命令生成）

### 重新打包 exe

```bash
cd python
pip install pyinstaller godirect pandas openpyxl matplotlib
pyinstaller --noconfirm Export_gui.spec
```

生成文件：`python/dist/Export_gui.exe`（约 90–100 MB，单文件无控制台窗口）。
