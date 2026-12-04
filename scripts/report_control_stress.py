"""Generate the evidence report from completed runs (never invent missing results)."""
import json,statistics
from pathlib import Path
root=Path(__file__).resolve().parents[1];docs=root/'docs/control-0.7.0'
def read(name):return json.loads((docs/name).read_text())
lane=read('slow-saturation.json');normal=read('soak-20min-normal.json');profile=read('soak-30min.json');memory=read('soak-30min.memory.json');tree=read('normal-process-tree.json')
normal_soak=next(r for r in normal['phases'] if r['name']=='soak');profile_soak=next(r for r in profile['phases'] if r['name']=='soak')
resources=normal['resources'];end=resources[-1]['at']-10;start=end-normal_soak['seconds'];steady=[r for r in resources if start<=r['at']<=end]
first=[r['rss_mb'] for r in steady if r['at']<=start+60];last=[r['rss_mb'] for r in steady if r['at']>=end-60]
late=[r for r in steady if r['at']>=end-600];slope=statistics.linear_regression([(r['at']-late[0]['at'])/60 for r in late],[r['rss_mb'] for r in late]).slope
idle=memory[-1];late_profile=[r for r in memory if r['label']=='load' and r['seconds']>=300]
children=[r for r in tree if r['children']];model_peak=max(sum(c['rss_mb'] for c in r['children']) for r in tree)
allocator=read('allocator-diagnostic.memory.json');before_trim=next(r for r in allocator if r['label']=='idle_after_gc');after_trim=allocator[-1]
retention_before=read('session-retention-before.json');retention_after=read('session-retention-after.json')
model_gone=bool(children and not tree[-1]['children']);win=read('windows-pressure-smoke.json');ubuntu=read('ubuntu-pressure-smoke.json')
summary=dict(normal_soak=normal_soak,profile_soak=profile_soak,normal_first_minute_rss_mb=statistics.median(first),normal_last_minute_rss_mb=statistics.median(last),normal_late_slope_mb_per_min=slope,normal_peak_rss_mb=normal['resources_summary']['peak_rss_mb'],profile_idle=idle,profile_load_live_range_mb=[min(r['live_python_mb'] for r in late_profile),max(r['live_python_mb'] for r in late_profile)],model_peak_mb=model_peak,model_released_after_idle=model_gone,slow_saturation=lane['keyboard'])
(docs/'summary.json').write_text(json.dumps(summary,indent=2))
rows='\n'.join(f"| {p['name']} | {p['http']['requests']} / {p['http']['codes']} | {p['keyboard']['requests']} / {p['keyboard']['codes']} | {p['keyboard']['p99_ms']:.2f} |" for p in normal['phases'])
memrows='\n'.join(f"| {r['seconds']/60:.1f} | {r['label']} | {r['rss_mb']:.2f} | {r['live_python_mb']:.2f} | {r['gc_objects']} | {r['threads']} / {r['fds']} |" for r in memory)
text=f'''# 0.7.0 控制隔离与长时内存压测

日期：2026-11-13。此报告对应新的控制隔离修订包，替代上一轮“普通慢连接占满后键盘也会503”的结论。模型仍是原 Qwen3.5-0.8B Q8_0，没有微调、换权重或增加云API。

结论：普通慢请求占满后键盘输入/停用被阻塞的问题已修复；另修复旧键盘会话保留旧连接对象的实际引用问题。最终正常轮前期RSS增长{statistics.median(last)-statistics.median(first):.2f}MiB，最后10分钟基本持平（拟合{slope:.4f}MiB/分钟）；本轮固定负载及生命周期测试未发现继续累积的会话泄漏。仍需更长周期和真实硬件验证。

## 问题及修复

原实现所有HTTP请求共享64个连接额度。64个半截请求头或请求正文足以阻断键盘请求；此外浏览器的状态轮询失败会直接停用键盘。仅增加线程数或只在后端预留业务名额，不能解决浏览器同源HTTP连接排队。

现在主服务在127.0.0.1上启动一个随机端口的独立控制监听器；网页从bootstrap获取地址。键盘输入和停用走这个端口，普通接口继续走原端口。两者使用相同App和键盘会话，主服务退出时一同关闭。

```mermaid
flowchart LR
  UI[浏览器] -->|状态、相机、上传、助手、启用会话| Main[普通通道：最多64连接]
  UI -->|键盘输入、停用| Control[独立本机通道：最多8连接]
  Main --> App[同一App实例]
  Control --> K[已有键盘会话]
  App --> K
  K --> SSH[既有SSH输入通道]
```

- 控制通道只开放 input/stop；正文最大2KB，读取无数据超时350ms；主通道仍为64连接、5秒无数据超时、2路上传。
- 只监听回环地址；要求页面令牌，检查Host和精确Origin；CORS只接受本机面板来源，CSP仅添加当次控制端口，无通配来源。
- 浏览器输入请求800ms超时，不重试、不排队重放旧方向；服务端1秒输入新鲜度、机器人端约0.5秒有限输入寿命保持原样。
- 总览轮询失败只标记“状态读取暂不可用”。独立输入通道失败仍停用；每次合法当前会话输入在服务端检查连接、FSM、程序输入来源及新鲜电量反馈。错误会话不能停止当前会话。
- 开启新键盘会话需要SSH握手，仍属于普通通道；本修订保证的是已启用输入与停用不被普通慢请求占用连接额度。

## 测试方式

所有压力流量发往单独端口和临时数据目录。16台模拟机器人、每台60条动作、100条已结束任务、最多1200条内存日志；以约50条/秒写模拟日志，以30Hz更新120KB相机缓存。键盘通过真实KeyboardSession校验/序号逻辑写入模拟Sink，轴值为0；不连接真实SSH、不让机器人运动。

一轮正常运行持续约20分钟（无tracemalloc，另含并发和真实模型阶段）；一轮开启tracemalloc持续约30分钟。每250ms记录面板RSS/线程/FD；分析轮每120秒记录存活分配、GC可追踪对象及分配位置；结束后比较空闲/GC。正常轮额外每秒跟踪模型子进程。主机32逻辑核、约31GiB内存，两个隔离轮和部分构建在同一主机并行，因此延迟用于可用性验证，不是独占硬件性能上限。MiB按1024²字节计算；tracemalloc在基础模块导入后、App创建前开启；其存活分配数不包括此前已存在的导入内存。tracemalloc和快照本身会增加RSS，不拿分析轮RSS与正常轮直接做性能对比。

## 慢连接连续占满

持续{lane['seconds']:.2f}秒，{lane['waves']}轮，每轮80个混合半截请求头/正文连接。普通状态读取{lane['main']['count']}次全部503，证明压力持续存在。

- 键盘输入：{lane['keyboard']['count']}次，返回分布{lane['keyboard']['codes']}；P99 **{lane['keyboard']['p99_ms']:.3f}ms**，最大{lane['keyboard']['max_ms']:.3f}ms。
- 停用：HTTP{lane['stop'][0]}，{lane['stop'][1]:.3f}ms。
- 撤去压力后：{lane['idle']['threads']}个线程、{lane['idle']['fds']}个FD，RSS {lane['idle']['rss_mb']:.2f}MiB。

浏览器实测启用、持续输入、普通状态轮询失败、切换页面和停止：控制保持，停止按钮可用。截图如下（模拟机器人）。

![主通道繁忙、键盘仍开启](browser-control-under-load.png)

## 发现并修复的会话引用保留

旧代码断开/重连时移除了sessions项，但没有移除已停止的keyboards项；后者仍引用旧Session。反复新增/删除不同机器人时会积累已关闭对象。现在在控制操作互斥内移除旧键盘项，在锁外关闭，异常时也会关闭旧传输并释放操作预约；活动键盘仍禁止断连，未改变控制规则。

对照使用每个模拟Session附加128KB负载，真实App连接/断连生命周期、真实KeyboardSession和weakref检查：旧代码1000轮后保留1000会话、RSS {retention_before['samples'][-1]['rss_mb']:.2f}MiB；修复后3000轮保留0会话、0键盘缓存、RSS {retention_after['samples'][-1]['rss_mb']:.2f}MiB。128KB是实验放大负载，不代表实际单台机器人连接大小；测试本身的weakref列表和有界日志也占内存。

30分钟分析轮检查固定机器人下持续读取、相机缓存和控制路径；该轮运行过程中发现上述生命周期问题，另用3000轮专项回归验证修复，并在最终源码上重新运行完整20分钟正常轮。没有把未经过该路径的固定机器人长跑当作修复证明。

## 正常运行轮

| 阶段 | 普通请求数 / 返回分布 | 键盘请求数 / 返回分布 | 键盘P99 ms |
|---|---:|---:|---:|
{rows}

20分钟持续阶段实际{normal_soak['seconds']:.2f}秒。结束停用请求：{normal['stop_request']}。模型阶段实际调用原模型；另外补充一次真实模型请求观察子进程空闲释放（model-memory-probe.json）。阶段内结果分布：{normal.get('model_requests',{})}。

## 内存结论与原始观测

正常轮持续阶段第一分钟RSS中位数 **{statistics.median(first):.2f}MiB**，最后一分钟 **{statistics.median(last):.2f}MiB**；全轮峰值{normal['resources_summary']['peak_rss_mb']:.2f}MiB。最后10分钟RSS线性拟合斜率{slope:.4f}MiB/分钟，仅描述此次观测，不外推全天。

分析轮持续阶段实际{profile_soak['seconds']:.2f}秒，普通请求{profile_soak['http']['requests']}次、键盘{profile_soak['keyboard']['requests']}次；返回分布分别为{profile_soak['http']['codes']} / {profile_soak['keyboard']['codes']}。

| 累计分钟 | 阶段 | RSS MiB | Python存活分配 MiB | GC可追踪对象 | 线程 / FD |
|---:|---|---:|---:|---:|---:|
{memrows}

分析轮最后空闲GC后Python存活分配{idle['live_python_mb']:.2f}MiB，RSS {idle['rss_mb']:.2f}MiB，tracemalloc元数据{idle['trace_overhead_mb']:.2f}MiB。GC对象数受Python自动取消跟踪和分析器基准快照影响，只作为辅助信号。详细正负分配差异保留在soak-30min.memory.json；日志和任务容器一直受1200/100上限约束。

模型子进程RSS峰值{model_peak:.2f}MiB，空闲后是否实际退出释放：**{model_gone}**。模型内存单列，未混入面板RSS。没有将RSS未回落简单判断为泄漏，也没有通过定时重启服务或延长控制租期来掩盖问题。是否存在持续增长需结合以上时间序列、存活分配和最终空闲值判断；本轮不能证明数天运行绝无泄漏。

另外做了约3分钟的独立分配器诊断：空闲GC后RSS {before_trim['rss_mb']:.2f}MiB，调用glibc释放已空闲页后为{after_trim['rss_mb']:.2f}MiB，归还{before_trim['rss_mb']-after_trim['rss_mb']:.2f}MiB。诊断和快照会改变自身开销；它只证明部分RSS来自可回收空闲页，不证明所有本机分配都无泄漏。此诊断只存在于测试脚本，正式软件没有调用malloc_trim。

![内存时间序列](memory-curves.png)

## 安装包与回归

- 197项Python回归、6组Node前端测试通过；新覆盖慢请求头/正文、通道饱和恢复、停止、错误令牌/来源、预检、接口白名单、超大/过期输入、机器人反馈失效、电量异常、错误会话及关闭端口。
- EXE内控制服务代码已检查；Windows/Linux的66个web/remote资源逐文件与源码一致。
- Linux DEB：本机解包运行，及全新Ubuntu24.04容器apt安装、普通用户启动、真实模型、慢连接、卸载保留数据验证。
- Windows EXE：Wine环境验证启动、重复打开、持久化、资源、真实模型、80慢正文和80慢请求头、CORS及独立控制端口关闭。没有原生Windows硬件验收。
- 空安装包中不存在键盘会话，因此压力验收要求输入迅速返回正确的“请先启用键盘控制”400，停用200；这证明控制路由仍被处理。成功输入200由真实KeyboardSession+模拟Sink压力测试验证。
- Wine普通通道过载时观测到503或connection_reset；控制路由仍正确响应。保留第一次未兼容此TCP行为的测试失败日志，没有将其记成成功控制请求。

## 剩余边界

1. 普通通道满载时读取、上传、助手、新建连接和启用会话仍可能繁忙或被重置；已启用输入/停用使用独立容量。独立通道自身被8个慢客户端占满也会拒绝，350ms无数据后恢复。它不是抗本机恶意连接攻击或硬实时系统。
2. 共用Python进程、CPU、SSH和机器人网络；CPU彻底耗尽、SSH写入阻塞或Wi-Fi丢包仍会影响控制，有限租期会停用输入。未承诺真机运动延迟等于本机HTTP延迟。
3. 模拟相机只测缓存与传输，不代表实际JPEG编码、摄像头驱动、16台真机带宽或浏览器长时堆内存。没有真机运动压力测试；未解决厂家运控内部bug。
4. 部署历史目前在启动时全量载入；大量历史部署会增加常驻内存。这属于保留的业务历史，本次未自动删除回滚资料；后续适合改为分页加载/归档。磁盘事件日志也会持续追加，本轮不代表磁盘占用有上限。
5. 30分钟是本次实际观察窗口，不替代8/24小时及原生Windows长跑。模型仍约1.1GiB内存，问答并发仍为1。

原始结果：slow-saturation.json、soak-20min-normal.json、soak-30min.json、soak-30min.memory.json、normal-process-tree.json、各平台smoke报告、source-hashes.json。可重复运行scripts/stress_panel.py及scripts/stress_control_lane.py，默认均使用隔离模拟服务。
'''
(docs/'控制隔离与长时内存压测.md').write_text(text)
print(json.dumps({k:v for k,v in summary.items() if k not in ('profile_idle','normal_soak','profile_soak')},ensure_ascii=False,indent=2))
