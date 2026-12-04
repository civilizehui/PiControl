# Pi Control

用于高擎 MiniPi Plus 机器人的电脑端控制面板。当前版本：**0.8.2**。此仓库为私人项目归档及后续开发使用。

[版本历史](CHANGELOG.md) · [使用说明](docs/USAGE.md) · [发行下载](https://github.com/civilizehui/PiControl/releases) · [第三方许可证](packaging/THIRD_PARTY_NOTICES.txt)

## 功能

- 设备发现、SSH连接、实时状态和日志。
- 动作库、键位编辑、收藏、动作序列与部署回退。
- 键盘运动、头部控制、相机预览和音乐播放。
- 本地Qwen离线问答助手。
- 面板内远程编辑器、终端、Git、调试、扩展和TCP端口转发。

启动不会自动连接或操控机器人。具体操作、运行条件和数据目录见[使用说明](docs/USAGE.md)。

## 直接使用

在[v0.8.2下载页](https://github.com/civilizehui/PiControl/releases/tag/v0.8.2)下载：

- Windows 10/11 x64：`PiControl-0.8.2-Windows-x64.exe`，双击运行。离线助手需要微软Visual C++ x64运行库。
- Ubuntu 24.04 amd64：`pi-control_0.8.2_amd64.deb`，安装后从应用菜单打开。
- 完整源码及运行组件：`PiControl-0.8.2-Source.zip`。

这是私有仓库，下载前需登录有权访问的GitHub账号。升级前先在旧面板右上角退出本机服务。机器人端ARM64支持与电脑端amd64安装包是两回事。

## 从仓库源码运行

需要Python 3.12或更新版本。Windows和Linux运行组件、编辑器安装包以及第三方库源码存放在Release附件中，避免把大二进制文件写进Git历史。

先把`PiControl-0.8.2-Source.zip`下载到电脑，再执行：

```sh
python3 packaging/restore_resources.py /path/to/PiControl-0.8.2-Source.zip
./install.sh
./launch.sh
```

`restore_resources.py`校验源码包SHA256和文件清单，仅恢复`assistant_runtime/`、`editor_runtime/`及`third_party/sources/`，不覆盖应用代码或用户数据。也可以直接解压完整源码ZIP后运行。

若已登录GitHub CLI，可用以下命令下载：

```sh
gh release download v0.8.2 --repo civilizehui/PiControl --pattern PiControl-0.8.2-Source.zip --dir source-downloads
python3 packaging/restore_resources.py source-downloads/PiControl-0.8.2-Source.zip
```

默认打开`http://127.0.0.1:8770`。Git克隆版的运行数据存于`data/`，已通过`.gitignore`排除。离线助手首次使用另行下载模型，不将模型权重提交到仓库。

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

共18个带编号版本，10个保留完整源码快照，8个只保留原安装包和说明。详见[版本历史](CHANGELOG.md)。`v0.6.0`～`v0.6.7`标签是归档说明，不包含推测或反编译得到的源码。导入提交使用本次归档时间，原日期另行记录。

## 第三方组件与权利

本仓库没有将整个项目声明为MIT、Apache或其他开源项目。第三方许可分别适用于对应组件；许可证文本保留在`third_party/licenses/`和`packaging/THIRD_PARTY_NOTICES.txt`，相应库源码在完整源码ZIP的`third_party/sources/`中。

Paramiko采用LGPL。接收本软件的用户可以为自身使用修改和重新构建本应用，也可以替换或修改其中的Paramiko；不限制为调试这些库修改所必需的逆向工程。修改后的库可通过`pip install --no-deps --force-reinstall /path/to/modified-paramiko`安装，再重新运行构建脚本。

0.8.2编辑器未预装许可受限的Copilot服务组件；编辑、终端、Git、调试与面板自己的离线助手保留。机器人环境提供的SDK、ROS、OpenCV、FFmpeg、TensorRT以及自行安装的扩展适用各自条款。
