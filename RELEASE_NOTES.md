# Pi Control 0.6.0 架构审查与发布验收

审查时间：2026-11-11 至 2026-11-12。范围：本机启动器、HTTP/API、前端所有工作面板、SSH 会话、机器人端辅助程序、任务与部署持久化、键盘、媒体、发现服务、跨平台发布。当前源码目录保留原有名称 `Pi_Control_v0.5.1_source/robot_control_panel`，软件版本已升为 0.6.0。

## 结论

现有“浏览器界面 + 本地 Python 服务 + SSH + 机器人原厂运控”的分层适合当前规模。主要开销来自重复处理历史任务、整文件哈希和相机前端重复编码；跨平台障碍主要是硬编码路径、可写数据位置和 Linux 专用网卡查询。已针对这些问题修正，无需为了打包引入 Electron、数据库服务或重写成另一套前端框架。

交付真实 Windows x64 PE 可执行文件及 Ubuntu 24.04 amd64 DEB。Windows 使用 Windows CPython 和 Windows PyInstaller 在 Wine 中构建，未把 Linux 程序改后缀；Ubuntu 使用 Linux PyInstaller 构建。源码和安装版共用业务代码。

本次完成静态审查、自动化回归、浏览器巡检、跨平台产物冒烟、干净 Ubuntu 安装/卸载及机器人只读联调。不能将其理解为所有实体动作或厂家闭源运控已经全面验收。

## 架构及边界

```mermaid
flowchart LR
    UI[浏览器界面与离线教程] -->|本机 HTTP / CSRF| API[server.py]
    Launch[桌面启动器 launcher.py] --> API
    API --> App[App 状态与任务协调]
    App --> Store[用户数据 JSON / 事件日志]
    App --> SSH[Paramiko SSH 会话]
    App --> Discovery[私有 IPv4 网络发现]
    SSH --> Monitor[机器人只读监控]
    SSH --> Worker[机器人任务 / 键盘 / 部署 / 相机辅助程序]
    Monitor --> ROS[ROS 与原厂代理]
    Worker --> ROS
    ROS --> Native[原厂 FSM / AMP / LR / 电机与传感器]
```

| 层 / 文件 | 职责 | 运行位置与约束 |
| --- | --- | --- |
| `launcher.py` | 检查已有服务、后台启动、打开浏览器、日志和参数 | 电脑；启动不连接机器人；校验应用身份与版本 |
| `panel/paths.py`、`version.py` | 资源路径、可写用户目录、统一版本 | 安装资源只读，状态存储独立 |
| `server.py` | 静态资源、JSON API、相机 JPEG、来源与令牌检查 | 仅监听 127.0.0.1；线程化请求处理 |
| `panel/app.py` | 机器人状态、控制占用、序列与任务、刷新历史故障 | 电脑；维持多机状态隔离及运行前核对 |
| `panel/transport.py` | SSH 主机指纹、辅助程序传输、状态流与远程命令 | 单机连接独立；监控持锁时不获取 App 锁 |
| `panel/model.py` | 档案、步骤、输入值与文件名验证，JSON 原子替换 | 不存密码；序列有长度、时长与动作类型边界 |
| `panel/keyboard.py` | 输入会话、序号、失效时间、停止 | 与机器人端输入回中逻辑配合 |
| `panel/camera.py` | 预览会话、最新帧、超时、停止释放 | SSH 传输 JPEG；不打开机器人 HTTP 摄像头服务 |
| `panel/packages.py` | ZIP/本地动作包检查、路径约束、校验和 | 不执行上传的 Python/pickle；限制体积与数量 |
| `panel/deployment.py` | 部署状态、远程任务跟随、重启后核对 | 任务在机器人端继续；不会因本机重启自动重做 |
| `panel/discovery.py` | 枚举网卡，UDP 代理探测和 SSH banner | 最大当前 /24；不登录、不尝试密码、不发运动指令 |
| `web/app.js` | 总览、动作、编排、音乐、日志、轻量状态更新 | 原生 JS，无外部脚本、字体或云服务依赖 |
| `web/keyboard.js` / `camera.js` | 键盘、速度档位、粒子、相机显示生命周期 | 后台/离开时停止对应会话；不能绕过服务端验证 |
| `web/preferences.js` / `guide.js` | 语言、字号、离线操作文档 | 偏好在浏览器本地；动作自定义名称和日志保持原文 |
| `remote/monitor.py` | ROS/代理/BMS/策略日志与配置采集 | 机器人端；不创建运动发布者 |
| `remote/worker.py` / `control_core.py` / `trajectory.py` | 有限任务、动作反馈、停止后续及状态核对 | 使用原厂接口，不能代替硬件急停 |
| `remote/keyboard_control.py` / `walking.py` | 有期限的轴输入、原厂死区映射与停止 | Python 3.8 语法兼容；沿用已校准的数值 |
| `remote/deployment.py` / `deploy_core.py` | 模型检查、TensorRT 构建、备份、安装、回退 | NumPy、ONNX、CUDA/TensorRT 属机器人环境依赖 |
| `remote/recovery.py` / `fault_ack.py` / `policy_readiness.py` / `system_modes.py` | 故障证据、稳定反馈、加载状态、有限模式切换 | 缺少预加载完成日志不再统一拦截；真实失败仍显示 |

### 关键数据流

浏览器首次读取 bootstrap/完整状态，后续通过 `/api/live` 读取轻量状态和增量日志。SSH 监控持续返回状态，元数据使用版本标记；多台机器人不会共用一个全局执行状态。任务计划与执行事件留在机器人本地，本机重启后只核对原任务结果。

键盘链路为浏览器按键→固定档位输入→本机验证→SSH 输入流→机器人检查序号与有效期→原厂代理。松键、停用及失去续传仍执行回中；本次没有删除这些机制，也没有更改速度表。

相机只保留最新 JPEG，通过现有 SSH 会话到本机，再由浏览器读取。机器人端 JSON/base64 封装仍保留，本次消除的是浏览器收到 JPEG 后的第二次 base64 转换。

## 已修正的问题

| 问题 | 修正 | 实际作用 |
| --- | --- | --- |
| 状态刷新先复制所有任务，再过滤可见记录，并逐机器人重复扫描任务 | 先选最近 100 条终态记录和所有非终态任务；一次计算活动机器人集合 | 历史任务很多时减少重复遍历和对象分配 |
| 大动作文件 `read_bytes()` 后哈希 | 1 MiB 分块增量 SHA-256 | 校验内存不再随模型大小线性增长；摘要不变 |
| 每帧 JPEG 转数组、字符串、base64/data URL | Blob object URL；换帧和停止时释放旧 URL | 删除浏览器重复编码及额外字符串副本 |
| 静态文件每次整文件读入并发送 | ETag 条件请求、304、64 KiB 流式传输 | 重复加载复用缓存，大文件不整块读入内存 |
| SSH 日志去重集合一直增长 | 集合与有界队列保留最近 2,048 个 ID | 长连接去重缓存有确定上限；机器人日志窗口为 160 条 |
| 本机部署包列表读取全部清单后才取 50 条 | 先截取最近 50 条路径再解析 JSON | 减少无用文件解析 |
| 网卡查询仅支持 Linux `ip` 命令 | psutil 网卡枚举 | Windows/Linux 共用逻辑；仍排除常见虚拟/回环/点对点接口 |
| 数据与安装目录混放，桌面入口写死个人路径 | 独立用户目录，资源通过 `_MEIPASS` 定位，通用桌面入口 | 普通用户可运行安装版；升级不会覆盖状态数据 |
| 隐式本地编码影响 Windows 中文数据 | 本地 JSON/YAML 显式 UTF-8；服务输出使用 UTF-8 | 中文档案、序列、路径可往返保存 |
| ZIP 的 POSIX 检查不能覆盖 Windows 盘符、设备名与别名 | 拒绝盘符/冒号、保留设备名、尾空格/点、大小写重复与越界路径 | 同一动作包在两平台上遵守相同路径约束 |
| 打包启动检查意外初始化 HTTPS 上下文 | 直接 `HTTPConnection` 检查 127.0.0.1 | 本机启动不依赖代理或证书目录 |
| 关服务后立即重启可能被临时端口探测占用/TIME_WAIT 阻挡 | 用连接检查代替临时 bind 探测 | 已验证连续退出和重开 |
| Windows GUI EXE 没有标准输出，异常可能不可见 | 后台服务输出写入用户目录日志；错误对话框显示启动失败 | 可以定位打包环境错误 |
| `hidden` 属性被组件的 display 样式覆盖 | 统一 `[hidden]{display:none!important}` | 无内容的加载提示条真正隐藏，预览和教程遵守可见状态 |
| 已有关闭服务逻辑缺少可见入口 | 右上角增加“退出”按钮，使用现有任务检查和关闭逻辑 | 桌面发行版可正常退出服务 |

### 剔除与保留

发行运行依赖只保留 Paramiko、PyYAML、psutil 及其必要间接依赖。NumPy、ONNX 仅在机器人端模型检查或开发测试使用，从电脑运行依赖和二进制分发中排除；开发环境仍通过 `requirements-dev.txt` 提供。

发布白名单包含网页、教程、机器人辅助脚本与离线参考目录，不包含 `data/`、私钥、已保存机器人、任务、运行日志、测试缓存、`.venv` 或历史修复证据。源码中的旧版本和历史证据保留，方便追溯，不把它们当冗余直接删除。

没有把本机与机器人端重复验证合并掉：两侧执行位置与断网失效条件不同，属于不同边界的检查。

## 性能测量

测试使用本机相同 Python 环境及合成数据，结果用于比较具体实现，不代表 50 台实体机器人联调吞吐。

| 场景 | 优化前 | 优化后 | 说明 |
| --- | ---: | ---: | --- |
| 50 个档案、5,000 条已结束任务，30 次轻量状态整理平均 | 5.80 ms | 0.25 ms | 约减少 96%，只计算状态整理，不含 SSH/网络 |
| 64 MiB 文件 SHA-256，Python 跟踪分配峰值 | 64.00 MiB | 2.00 MiB | 约减少 97%；不等同于整个进程 RSS |
| 同一 64 MiB 文件 SHA-256 单次耗时 | 54.7 ms | 33.3 ms | 非严格统计基准，受文件缓存影响；摘要一致 |
| 静态资源有匹配 ETag 时 | 重发完整内容 | HTTP 304、响应体 0 字节 | 保留重新验证，更新资源不会被长期缓存遮蔽 |
| 机器人日志去重缓存 | 无界增长 | 最多 2,048 个 ID | 超出窗口的 ID 被淘汰 |

摄像头 object URL 变更只声称减少编码步骤和中间副本；没有声称或测得实际帧率翻倍。实际帧率仍受机器人编码、SSH 及网络影响。

原始数据见 `audit-0.6.0/baseline-performance.json` 和 `optimized-performance.json`。可运行 `PYTHONPATH=. .venv/bin/python scripts/benchmark.py` 重测当前状态整理和流式哈希。

## 测试与证据

| 项目 | 结果 / 边界 |
| --- | --- |
| Python 回归 | 原有 102 项通过；新增跨平台路径、ZIP、哈希内存、任务过滤、缓存与启动器测试后 112 项全部通过 |
| 前端逻辑 | 3 组 Node 测试通过：速度档位与方向/页面保持、相机连接选择与过期响应、帧 URL 生命周期 |
| 浏览器巡检 | 总览、动作库（含键盘）、部署、编排、音乐、日志、机器人视野、教程全部访问；英文和 125% 字号检查；未观察到控制台报错 |
| 动作列表 | 两列各独立滚动，DOM 几何检查每列完整可见 8 张卡片 |
| 本机 API | 来源与令牌拒绝、资源 MIME、条件缓存、序列保存、离线执行拒绝、退出和端口释放 |
| Linux 打包产物 | 新安装为空档案、中文路径、重复启动复用、保存/重启/退出通过 |
| Windows EXE | 在 Wine 9 中执行真实 x64 PE；上述启动/持久化/API 检查通过；尚未原生 Windows 实测 |
| Ubuntu 安装包 | 干净 Ubuntu 24.04 容器中安装，普通用户运行，再卸载；用户数据保留 |
| 机器人只读连接 | Linux 与 Windows 产物均连接 ROBOT_IP，SSH/实时状态有效，读取 58 条动作、FSM 5 与 AMP；任务数 0、键盘未启用 |
| 相机 | 新版源码服务读取 ZED-M `/dev/video0`，收到有效 JPEG（17,786 字节），随后 stop 成功；不保存现场图像 |
| 音乐 | 只读音乐文件查询通过；本次未执行播放、上传或扬声器听感测试 |
| 发布内容 | Linux 资源树与 Windows 归档检查通过，未打包用户档案/known_hosts/任务/缓存/NumPy/ONNX |
| 机器人运行兼容 | 全部 remote 辅助脚本通过 Python 3.8 语法解析 |

代码语句覆盖率：本机服务/启动器/面板模块约 **60%**；包含机器人端辅助代码约 **51%**。这些覆盖率包括模拟测试，不是 100% 路径覆盖。远程运控、部署重载等分支需要硬件条件，不能因为单元测试通过就宣称已经实机验证。

本轮没有执行站立、蹲下、招手、行走、转向、策略部署或原厂运控重启。以前用户授权的动作验收记录属于历史证据，不冒充本轮测试。

### 界面证据





## 尚存在的限制与后续优先级

1. **原厂 LR→AMP 输出维数异常仍是上游问题。** 本次没有厂家完整源码，没有改写原厂二进制。警示、稳定反馈核对和历史故障确认继续保留；它们不能修复原厂策略切换。
2. **Windows 原生环境仍需一次最终实机验收。** Wine 已覆盖 Windows Python、PE、路径、网卡、SSH 和 HTTP 链路，但不能替代 Windows 默认浏览器、防火墙策略、签名信誉与实际网卡驱动测试。当前 EXE 无 Authenticode 签名。
3. **Ubuntu 包仅目标 24.04 amd64。** 未制作 ARM64/Ubuntu 20.04/22.04 包；如需这些平台应在对应基线重建并测试，不能改包名冒充兼容。
4. **内存中的完整任务历史及磁盘事件日志仍可长期增长。** 本次优化了刷新路径和去重缓存，未删除用户历史。后续适合增加显式归档/保留策略；大量历史或多进程共享数据时，再评估 SQLite。
5. **大上传仍会在 HTTP 层持有请求体。** 已有 200 MiB ZIP / 50 MiB 音频限制，文件哈希已分块；如经常同时上传多个大包，下一步应做流式上传或并发额度，而非提高上传上限。
6. **线程模型适合当前少量机器人。** 50 个档案的合成基准不代表同时连接 50 台。大规模部署需测 SSH 线程数、带宽和监控频率；当前没有证据支持为了性能全面改为异步框架。
7. **前端仍有较集中的 app.js 与全局状态。** 更大功能迭代时可按机器人卡片、动作库、编排、音乐拆分；本次只做有测试支撑的热点修正，避免同时改动成熟动作链路。
8. **扫描结果是分级证据。** SSH banner 只能证明存在 SSH；代理响应增加识别依据但不是密码学设备证明。连接后仍校验 SSH 指纹和机器人真实 ID。

## 发布与复现

产物和用户安装说明在 `release/`，校验和在 `release/SHA256SUMS.txt`。新安装不预置本机机器人，不自动连接、不自动改变控制来源。

```bash
# 开发测试环境
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests
node tests/test_ui_logic.js
node tests/test_camera_ui.js
node tests/test_camera_frames.js

# Ubuntu 24.04 x64 上构建
.venv/bin/python packaging/collect_notices.py
.venv/bin/python packaging/build.py
.venv/bin/python packaging/make_deb.py

# Linux 上用隔离的 Wine + Windows CPython 构建 Windows PE
packaging/build_windows.sh
```

`packaging/smoke.py` 用独立数据目录测试产物，不连接机器人。`packaging/requirements-runtime-lock.txt` 固定直接/间接运行依赖。Windows CPython 固定为 3.13.12，PyInstaller 为 6.22.3；Linux 构建 Python 为 3.12.14。构建不依赖用户机器人的密码。

构建方法参考：[PyInstaller 文档](https://www.pyinstaller.org/en/stable/)、[Python 3.13.12 官方发布页](https://www.python.org/downloads/release/python-31312/)、[psutil 网卡接口文档](https://psutil.readthedocs.io/stable/)。
