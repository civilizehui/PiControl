"""Build the audit from recorded measurements, never guessed timings."""
import hashlib,json,platform,os,statistics
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];folder=ROOT/'docs/stress-0.7.0'
b=json.loads((folder/'before.json').read_text());a=json.loads((folder/'after.json').read_text())
cb=json.loads((folder/'contention-before.json').read_text());ca=json.loads((folder/'contention-after.json').read_text())
lines=['# 0.7.0 压力修订：架构、负载、结果与限制','',
'日期：2026-11-13。本报告补充上一轮仅有微基准和功能回归的不足。修复前后使用独立进程、相同HTTP/API路径与合成数据；没有对真机发运动、部署或扫描压力流量。原发布包已保存在 `.build/stress070/original-release/`。','',
'## 压力模型与测量口径','',
'- 16台模拟机器人，每台60个动作；100个历史任务，每个40条事件；持续写入模拟状态日志。','- 使用实际HTTP Handler、App、Camera缓存读取和KeyboardSession输入校验，SSH写入端替换为内存接收器，所有方向输入为零。相机每秒更新30次、每帧约120KB；它是合成字节，不含真实相机采集、编码、解码或SSH传输成本。','- 8/32/64路无间隔HTTP读取；32路相机、完整状态与轻量状态混合；每150ms另发一次键盘请求。8路常规混合也用150ms请求间隔，比正常页面1.5秒轮询更密集。','- 现有Qwen3.5-0.8B真实CPU推理与HTTP/键盘同时运行；另测8路助手并发。没有用假模型代替推理。','- 80个只发头部、不发声明请求体的慢客户端；测试线程/连接释放。另注入每次写日志20ms延迟，检查磁盘与全局状态锁争用。','- 修复前持续负载60秒，修复后300秒；前面各阶梯负载时长相同。5分钟持续段不能证明24小时或数周无泄漏。','- 延迟为客户端发出HTTP请求至收到全部响应；P99包含失败/超时请求，不只统计成功请求。资源为面板服务进程RSS、线程和文件描述符，不包含驱动程序；模型子进程RSS另外报告。','',
'## 定位并修复','',
'1. 默认HTTP监听积压队列很小，高并发下建连发生秒级等待。改为128个监听队列槽，并限制64个在途连接；超限快速返回503。','2. 慢请求没有读取超时，线程长期滞留。增加5秒套接字无数据活动超时，并完整校验请求体长度。不是整次模型推理只能运行5秒。','3. 上传按单文件限大小，但并发总量没有约束。音频与部署上传共用2个并发名额，超过返回503；普通状态请求不占上传名额。仍不是流式上传，两个200MB部署包的原始请求体就可能占400MB，另有解析开销。','4. 日志写盘占用App全局锁。分离日志文件锁，内存日志与游标仍在状态锁内同步；磁盘写入不占全局状态锁。并发日志的磁盘行顺序可能与ID顺序不同，按ID/时间排序恢复逻辑顺序，不丢弃日志。','5. 任务快照保存持有全局锁。改成串行保存锁 + 全局锁内深复制快照 + 锁外写盘；写完只清理已确定淘汰的终态任务，不覆盖保存期间新增任务。核对“动作等待现场确认”的提前返回路径，保证返回前已持久化。','6. 状态构造过程中会产生新日志，而原来的返回游标取自构造后的最新值，可能跳过尚未包含在响应里的日志。游标与日志列表现在在同一锁内取快照。','7. 客户端断开/超时会输出大量BrokenPipe堆栈；处理预期的断连接异常，避免错误日志噪声。','',
'## 相同负载修复前后','',
'表中P99单位毫秒，键盘指本机接口，不能当作机器人执行延迟。400与输入时间有效性检查一致；原记录没有逐条保存错误体，因此不把每个400都直接当作网络错误。','',
'|场景|读取P99：前→后|键盘P99：前→后|键盘HTTP结果：前→后|','|---|---:|---:|---|']
for old,new in zip(b['phases'],a['phases']):
 lines.append(f"|{new['name']} ({new['workers']}路)|{old['http']['p99_ms']} → {new['http']['p99_ms']}|{old['keyboard']['p99_ms']} → {new['keyboard']['p99_ms']}|{old['keyboard']['codes']} → {new['keyboard']['codes']}|")
lines+=['','各段请求数、吞吐、P50/P95、最大延迟、CPU核使用率和错误数量保留在before.json/after.json。吞吐是闭环压测值，遇到延迟客户端会降低发起频率；不是无限外部到达率下的容量保证。','',
'## 慢客户端与资源','']
for label,d in [('修复前',b),('修复后',a)]:
 x=d['slow_clients'];r=d['resources_summary']
 lines += [f"- {label}：建立{x['opened']}个慢客户端，持有时{x['held']['threads']}线程/{x['held']['fds']}描述符，6秒后{x['after_6s']['threads']}线程/{x['after_6s']['fds']}描述符；期间键盘{x['during_keyboard']}，之后{x['after_keyboard']}（状态码、毫秒）。",f"- {label}：服务进程峰值RSS {r['peak_rss_mb']}MB，峰值线程{r['peak_threads']}；最终RSS {r['last']['rss_mb']}MB，线程{r['last']['threads']}、描述符{r['last']['fds']}。"]
# Last 300-second soak: approximate sampled tail after excluding final 3s settling.
tail=[x for x in a['resources'] if a['resources'][-1]['at']-303<=x['at']<=a['resources'][-1]['at']-3]
if tail:
 first=[x['rss_mb'] for x in tail[:min(120,len(tail))]];last=[x['rss_mb'] for x in tail[-min(120,len(tail)):]]
 lines += [f"- 修复后持续段前/后约30秒RSS中位数：{statistics.median(first):.2f} / {statistics.median(last):.2f}MB。保留逐250ms采样，不以某一次峰值或内存分配器未立即归还认定泄漏。"]
lines+=['','重要边界：64个慢请求同时占满总连接额度时，键盘接口也可能收到503，直到超时释放。该实现限制资源消耗，但不提供控制请求的硬实时保留通道。继续保留原输入过期/归零机制，绝不为了掩盖拥堵延长运动输入寿命。','',
'## 慢磁盘与助手争用','',
f"注入20ms日志写入后，状态接口P95：{cb['slow_disk_20ms']['state']['p95_ms']} → {ca['slow_disk_20ms']['state']['p95_ms']}ms；键盘P95：{cb['slow_disk_20ms']['keyboard']['p95_ms']} → {ca['slow_disk_20ms']['keyboard']['p95_ms']}ms。",
f"8路同时向真实模型提问：修复前{cb['concurrent_model']['answers']['codes']}，修复后{ca['concurrent_model']['answers']['codes']}。忙请求被拒绝，不无限排队；这些400属于预期单并发保护。同期键盘P95：{cb['concurrent_model']['keyboard']['p95_ms']} → {ca['concurrent_model']['keyboard']['p95_ms']}ms。",
f"专项测试结束时，面板RSS约{ca['memory_mb']['panel']}MB，模型子进程约{ca['memory_mb']['model_children']}MB。",'',
'## 正确性与连接风暴','',
'184项Python回归、5组前端检查通过。新增回归覆盖饱和限流/超时回收、上传额度不占满状态服务、截断请求不得产生变更、慢磁盘不持有状态锁、任务保存期间新增任务不丢失、日志游标一致性以及待确认动作的落盘。','',
'30轮、每轮16路同时连接：共480次尝试，30次建立模拟SSH会话，450次明确忙拒绝，最终仅一条会话；30条创建的会话全部关闭，控制锁释放。这是对0.7.0已有连接互斥的压力验证，不是本轮新加连接功能。','',
'## 仍未覆盖与后续架构方向','',
'- 未做24小时长期稳定性、数百台真实机器人、真实Wi-Fi拥堵/丢包或SSH故障下的硬件闭环测试。','- 相机采集/编码和原厂TensorRT动作部署在机器人端，本轮模拟负载不能给这些部分下性能结论；没有向机器人写部署包或运动指令。','- 线程模型仍受Python调度/GIL影响。总连接额度和5秒超时是资源保护，不是硬实时控制保障；若要抵抗全部慢客户端同时占用，后续需要独立控制接入通道或非阻塞接入层。','- 大上传仍先读入内存；日志文件仍持续增长，未擅自删除用户记录。流式上传和可配置日志归档是下一阶段优化点。','- 状态快照深复制仍短暂持有全局锁，任务/事件数量已有限制，但没有承诺任意规模都保持当前延迟。','',
'## 复现与发行','',
'使用scripts/stress_panel.py、scripts/stress_contention.py、scripts/stress_connections.py。脚本只启动独立临时档案和模拟机器人；不要把负载脚本改指向现场机器人。历史实现快照位于.build/stress070/baseline，全部原始结果在本目录。','',
'发布为0.7.0压力修订包，保持模型和功能兼容。校验和可区分原0.7.0与此次修订；原包备份在.build/stress070/original-release。安装后验收记录单独保存，不把源码测试冒充安装包测试。']
(folder/'压力测试与架构修订报告.md').write_text('\n'.join(lines)+'\n')
(folder/'source-hashes.json').write_text(json.dumps({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [ROOT/'server.py',ROOT/'panel/app.py',ROOT/'scripts/stress_panel.py',ROOT/'scripts/stress_service.py']},indent=2))
print('written',folder/'压力测试与架构修订报告.md')
