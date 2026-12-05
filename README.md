# Pi Control

用于高擎 MiniPi Plus 机器人的电脑端控制面板。当前版本 **0.9.0**。

[版本历史](CHANGELOG.md) · [使用说明](docs/USAGE.md) · [发行下载](https://github.com/civilizehui/PiControl/releases) · [第三方许可证](packaging/THIRD_PARTY_NOTICES.txt)

## 功能

- 设备发现、SSH连接、实时状态和日志。
- 动作库、键位编辑、收藏、动作序列与部署回退。
- 键盘运动、头部控制、相机预览和音乐播放。
- 独立桌面窗口，支持在相机画面叠加本机视觉模型的目标框、类别与置信度。
- 本地Qwen离线问答助手。
- 面板内远程编辑器、终端、Git、调试、扩展和TCP端口转发。

启动不会自动连接或操控机器人。具体操作、运行条件和数据目录见[使用说明](docs/USAGE.md)。

## 直接使用

在 [PiControl 0.9.0 发行页](https://github.com/civilizehui/PiControl/releases/tag/v0.9.0)选择适合你的下载。

- Ubuntu 24.04 amd64 安装包 `pi-control_0.9.0_amd64.deb`，安装后从应用菜单打开。
- 完整源码 ZIP `PiControl-0.9.0-Source.zip`，包含离线助手运行组件、远程编辑器安装包和对应的第三方库源码。
- 轻量源码 ZIP `PiControl-0.9.0-Source-Lite.zip`，适合体积受限的场合。离线助手和首次安装远程编辑器需要从完整源码包补齐组件。

升级前先在旧面板右上角退出本机服务。

## 从仓库源码运行

需要 Python 3.12 或 3.13。在 Linux 解压源码 ZIP 后进入项目目录，运行以下命令。

```sh
./install.sh
./launch.sh
```

从 Git 克隆或使用轻量源码 ZIP 时，可从同版本完整源码 ZIP 补齐 `assistant_runtime/`、`editor_runtime/` 和 `third_party/sources/`。在 Windows，可安装 `requirements.txt` 中的依赖后运行 `python launcher.py`。离线助手需要 Microsoft Visual C++ x64 运行库。

源码版默认打开独立 Pi Control 桌面窗口。运行数据存于 `data/`，可使用 `--data-dir` 指定已有数据目录。离线助手首次使用另行下载模型，视觉模型在「机器人视野」中导入。

## 构建与检查

恢复上述运行组件后，安装`requirements-dev.txt`：

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
for test in tests/test_*.js; do node "$test"; done
python packaging/collect_notices.py
python packaging/build.py
```

Ubuntu DEB通过`python packaging/make_deb.py`生成。Windows EXE需要Windows Python；Linux/Wine构建入口为`packaging/build_windows.sh`。

0.8.2已有237项Python检查和9组界面检查记录，并验证了编辑器编辑、终端、Git和调试。Windows包是在Wine配合微软原生VC运行库下检查，不能视作原生Windows或机器人实机验收。

## 历史版本

详见[版本历史](CHANGELOG.md)。`v0.6.0`～`v0.6.7`标签为原安装包和说明的归档。导入提交使用归档时间，原日期另行记录。

## 第三方组件与权利

本仓库没有将整个项目声明为MIT、Apache或其他开源项目。第三方许可分别适用于对应组件；许可证文本保留在`third_party/licenses/`和`packaging/THIRD_PARTY_NOTICES.txt`，相应库源码在完整源码ZIP的`third_party/sources/`中。

Paramiko采用LGPL。接收本软件的用户可以为自身使用修改和重新构建本应用，也可以替换或修改其中的Paramiko；不限制为调试这些库修改所必需的逆向工程。修改后的库可通过`pip install --no-deps --force-reinstall /path/to/modified-paramiko`安装，再重新运行构建脚本。

0.8.2编辑器未预装许可受限的Copilot服务组件；编辑、终端、Git、调试与面板自己的离线助手保留。机器人环境提供的SDK、ROS、OpenCV、FFmpeg、TensorRT以及自行安装的扩展适用各自条款。
