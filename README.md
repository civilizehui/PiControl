# Pi Control 0.7.0 正式版

运行在电脑上的 MiniPi / Pi Plus 机器人控制面板。通过SSH连接机器人，提供状态查看、动作库与键位、动作编排、部署、音乐、键盘控制、相机预览及离线机器人助手。启动软件不自动连接机器人或执行动作。

[0.7.0正式版更新报告（相对0.6.7）](docs/release-0.7.0/0.7.0正式版更新报告.md) · [离线HTML报告](docs/release-0.7.0/0.7.0正式版更新报告.html) · [操作教程](web/guide/manual.html)

## 安装与运行

Windows 10/11 x64 使用免安装EXE；Ubuntu 24.04 amd64安装DEB。正式发行目录包含两平台软件包、源码ZIP、安装说明及SHA256校验清单。Ubuntu包针对glibc2.39，不适用于ARM或更老的Ubuntu。

源码版使用Python3.12或更新版本。Linux运行`./install.sh`创建虚拟环境，再执行`./launch.sh`；也可在已安装requirements.txt的环境运行`python launcher.py --no-browser`。默认打开`http://127.0.0.1:8770`。打包版无需单独安装Python、ROS或CUDA。

升级时先从旧面板右上角“退出”关闭本机服务，再替换文件或安装。仅关闭浏览器不会停止服务；同版本候选包也需退出后更新。再次启动同版本会复用已有服务。

## 日常功能

- **总览与连接**：扫描局域网，区分代理确认的机器人与仅发现SSH的设备；核对主机指纹后连接。已连接机器人排在左侧，逐机显示SSH、ROS、代理、输入来源和实时反馈。
- **动作库与键位**：仅选择已连接且反馈有效的机器人；分组独立滚动，支持收藏、最近使用、按实物布局的手柄图、键位分配/修改/清空，以及批量交换、核对和撤销。
- **动作编排**：按步骤执行、等待，逐机记录；结束不明的任务保留待核对，不自动重发。停止后续步骤不等同于硬件急停。
- **键盘控制**：程序输入、站立和动作准备后启用；W/S前后、A/D横移、Q/E转向，方向键可代替WASD。松键或空格回中，Esc停用。应用内部切换页面保持会话并清除按下方向；页面失焦、后台、关闭或打开弹窗时停用，输入文字时清除方向。
- **速度与偏好**：低/中/高/最大四档；前后0.215/0.233/0.251/0.264、横移0.393/0.396/0.399/0.402、转向0.520/0.580/0.640/0.700。这是输入值，不是实测速度。提供中英文和90%/100%/125%字号。
- **动作部署**：导入动作包、预检查、备份、部署和回退。涉及停运控及重新加载时需要确认现场条件；部署不自动执行动作。
- **音乐**：独立选择播放目标，读取或上传后播放，支持暂停、继续、停止；上传本身不会播放。
- **机器人视野**：仅选择已连接机器人，读取已有摄像头；720p/480p与30/15fps分别设置，显示实际帧率。通过SSH传JPEG；页面离开、后台或超时释放相机，不自动录像。
- **状态与日志**：按机器人查看反馈、筛选日志。刷新只核对状态和历史锁定，不修复厂家二进制，不恢复旧任务。

## 控制通道与资源约束

主服务仅监听127.0.0.1，默认8770端口；每次启动另建随机回环端口，仅承接已启用键盘的输入与停用。网页自动获取地址，两通道共用App和SSH会话。普通请求最多64路、上传最多2路；独立通道最多8路。所有写操作要求页面令牌并核对来源，SSH主机校验保持启用。

普通状态轮询繁忙不会直接停用健康的独立键盘通道；控制通道失效、输入过期或机器人控制条件变化仍会停用。首次启用会话需要SSH握手，仍走主通道。软件不是硬实时控制系统。

结束任务内存/磁盘保留最近100条，未结束/待确认任务全部保留；内存日志最多1200条。断开或重连会释放旧键盘会话对连接对象的引用。部署历史仍全量载入，磁盘事件日志仍追加；这两部分尚未分页归档。

## 本地机器人助手

使用原Qwen3.5-0.8B Q8_0和168条本地知识，无云API或Ollama依赖。首次准备下载并校验约812MB模型，之后离线使用；已有模型缓存可复用。0.7.0没有微调或替换权重。

明确问题直接引用已核对知识，其余由小模型选择依据；支持口语规范化、部分错字、追问和明确分隔的最多四项问题。回答附来源，助手不能代替用户执行机器人操作；模糊问题或知识外提问仍可能选错资料。

CPU推理最多6线程，单并发，空闲5分钟释放。模型目录：Windows为`%LOCALAPPDATA%\PiControl\models`，Ubuntu为`~/.local/share/pi-control/models`，可用`PI_PANEL_MODEL_DIR`覆盖。Windows推理需要Microsoft Visual C++ 2015–2022 x64运行库，助手内提供官方下载入口；现有Wine验收使用微软原生运行库，尚无原生Windows验收。

开发资料维护于`web/guide/robot-basics.json`与`assistant-faq.json`；分别运行`build_robot_basics.py`和`build_knowledge.py`更新阅读页/索引。模型组件由`packaging/prepare_assistant.py`准备。

## 数据与源码结构

源码版默认使用项目`data/`；打包版使用Windows的`%LOCALAPPDATA%\PiControl`或Ubuntu的`~/.local/share/pi-control`（遵循XDG_DATA_HOME）。`PI_PANEL_DATA_DIR`或启动参数`--data-dir`可指定目录。密码不保存。软件包和源码归档不包含当前工作区的用户数据或模型权重。

- `server.py`、`panel/`：本机HTTP、调度、连接、知识与模型管理。
- `web/`：界面、语言、图文教程和知识库，无在线字体/脚本依赖。
- `remote/`：部署到机器人临时目录的监控及有限任务程序。
- `data/robots.json`、`sequences.json`、`tasks.json`：个人档案、序列及任务。
- `data/events.jsonl`、`packages/`、`deployments.json`：日志、导入包及部署记录。
- `assistant_runtime/`：两平台本地推理组件，不包含GGUF权重。
- `packaging/`：构建、许可证及产物验收工具。
- `docs/release-0.7.0/`：正式版报告与发行验证；其他0.7.0证据目录是历史测试资料。

## 开发验证与构建

```bash
python -m unittest discover -s tests -v
for test in tests/test_*.js; do node "$test"; done
python packaging/build.py
python packaging/make_deb.py
```

构建需额外安装PyInstaller；完整开发依赖见`requirements-dev.txt`。Windows EXE应使用Windows Python构建，仓库提供`packaging/Dockerfile.windows`和准备脚本；两个平台都包含各自推理组件和正式版说明。

`python scripts/stress_panel.py --output result.json --soak 1200`启动隔离模拟服务；`--profile`增加分配跟踪，`--model`复用模型做真实推理。`stress_control_lane.py`验证慢连接持续占满，`stress_session_retention.py`验证会话引用清理。旧版源码已清理，复跑旧版对照需自行提供基线文件；既有原始结果保留。

0.7.0最终业务代码已通过197项Python测试和6组前端检查；另有20/30分钟压力观察。原始问答结果位于`docs/update-0.7.0/`，压力与内存证据位于`docs/stress-0.7.0/`和`docs/control-0.7.0/`。真机运动、原生Windows和全天长跑不属于本轮已完成验收。
