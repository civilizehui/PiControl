# Pi Control 0.9.0

用于高擎 MiniPi Plus 机器人的电脑端控制面板，支持 Windows 10/11 x64 和 Ubuntu 24.04 amd64。

## 功能

- 设备发现、SSH连接、状态监控和日志查询。
- 动作库、收藏、键位配置与动作序列编排。
- 键盘运动控制、头部控制、相机预览和音乐播放。
- 动作包校验、部署、备份和回退。
- 本地离线问答助手。
- 内嵌远程编辑器，支持文件编辑、终端、Git、调试、Open VSX扩展和最多8路TCP端口转发。

## 安装与使用

Windows 发行版从 Pi Control 程序文件直接启动。如果系统提示缺少 VC 运行库，安装微软 Visual C++ 2015–2022 x64 运行库。

Ubuntu 安装 DEB 后，从应用菜单启动 Pi Control，也可运行 `pi-control`。

升级前，从旧面板右上角退出本机服务，再运行新版。安装版沿用原用户数据目录。仅关闭桌面窗口会保留本机服务和已有任务，如需结束服务，可使用面板右上角的退出按钮。

启动后直接打开 Pi Control 桌面窗口。添加设备后，核对 SSH 主机指纹并连接。操作步骤见面板内“操作教程”。

动作执行前需确认机器人支撑、周边空间、控制来源和实时反馈。停止编排不等于硬件急停。部署动作包后仍需按机器人的要求加载配置。

## 相机视觉识别

1. 打开「机器人视野」，选择「导入 ONNX 模型」。模型保存在本机，再次启动可继续使用。重新导入会替换当前模型。
2. 连接机器人，读取摄像头并开启预览，然后点击「开启识别」。画面会显示目标框、类别和置信度。
3. 用「置信度」滑块调整结果。每个框对应正在显示的那一帧，显示帧率随本机 CPU 推理速度变化。关闭识别可恢复普通预览。

支持 YOLOv8 / YOLO11 目标检测导出的单文件 ONNX，大小上限 160 MiB。模型输入为 FP32 RGB，输出为未内置 NMS 的检测张量。原始 `.pt` 权重可通过 `yolo export model=best.pt format=onnx imgsz=640 half=False nms=False` 导出。识别在电脑端运行，仅用于画面显示。

## 远程开发

支持远端 Linux x86_64 / ARM64、Python 3.8+，并需要满足编辑器的系统库要求。首次使用勾选“安装开发环境”，面板会通过SSH上传随附安装包；远端建议预留2GB空间。编辑器无需从GitHub下载，扩展安装仍需要远端网络。

新版编辑器保留文件、终端、Git、调试和扩展功能，不预装Copilot服务组件。语言补全、调试需要对应扩展及工具链。面板中的本地问答助手独立运行。

切换面板页面保留开发会话；停止开发或退出面板服务会结束该会话的终端与任务。请先保存文件。所有面板页面关闭30分钟后自动释放会话，SSH中断后远端开始清理子进程。

## 离线助手

首次准备时下载约812MB的Qwen3.5-0.8B Q8_0模型，之后可离线使用。已下载模型可继续复用。助手用于查询操作说明，不执行机器人动作。

Windows模型目录为 `%LOCALAPPDATA%\PiControl\models`，Linux为 `~/.local/share/pi-control/models`。可通过 `PI_PANEL_MODEL_DIR`指定其他目录。

## 源码运行与构建

使用 Python 3.12 或 3.13。Linux 运行 `./install.sh` 后从应用菜单打开 Pi Control，或执行 `./launch.sh`。安装 `requirements.txt` 后也可直接运行 `python launcher.py`。无桌面环境可用 `--no-window` 仅运行本机服务。

构建环境安装 `requirements-dev.txt`，运行：

```sh
python packaging/collect_notices.py
python packaging/build.py
python packaging/make_deb.py
```

Windows EXE需使用Windows Python运行 `packaging/build.py`。随附的Linux/Wine构建脚本为 `packaging/build_windows.sh`。两平台构建都需要源码包内的 `assistant_runtime` 和 `editor_runtime`。

运行检查：

```sh
python -m unittest discover -s tests -v
for test in tests/test_*.js; do node "$test"; done
```

## 第三方组件

第三方版权及许可证见 `THIRD_PARTY_NOTICES.txt`（源码内位于 `packaging/`），完整文本与对应库源码位于源码包的 `third_party/`。这些许可分别适用于对应组件，不表示整个控制面板采用同一许可证。

Paramiko采用LGPL。接收本软件的用户可以为自身使用修改和重新构建本应用，也可以替换或修改其中的Paramiko；不限制为调试这些库修改所必需的逆向工程。修改库时，在构建环境安装修改后的Paramiko源码，再按上述步骤重新打包即可。提供的 `third_party/sources/paramiko-4.0.0.tar.gz`为对应库源码，构建脚本及应用源码一并提供。

例如，在解压并修改Paramiko源码后：

```sh
python -m pip install --no-deps --force-reinstall /path/to/modified-paramiko
python packaging/build.py
```

使用的机器人SDK、ROS、OpenCV、FFmpeg和TensorRT由机器人环境提供，需遵循相应组件许可。自行安装的编辑器扩展也适用各自条款。

## 目录

- `server.py`、`launcher.py`：本机服务和启动入口。
- `panel/`：电脑端业务逻辑。
- `remote/`：通过SSH运行的设备端辅助程序。
- `web/`：界面和操作教程。
- `resources/`：内置动作参考数据。
- `assistant_runtime/`、`editor_runtime/`：推理及编辑器组件。
- `packaging/`：构建脚本。
- `third_party/`：第三方许可及库源码。
- `tests/`：功能检查。

源码版数据默认保存在 `data/`；安装版使用Windows的 `%LOCALAPPDATA%\PiControl`或Linux的 `~/.local/share/pi-control`。可用 `--data-dir`或 `PI_PANEL_DATA_DIR`指定数据目录。
