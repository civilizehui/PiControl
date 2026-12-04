"""Small, versioned offline retrieval index. Built at release, never per question."""
import collections
import json
import math
import re

from .paths import ROOT
from .understanding import normalize

# Product vocabulary bridges everyday questions to the actual control labels.
ALIASES = [
    ('lr amp 平衡 补偿 防摔 两种状态 两种模式 balance', 'LR AMP 策略'),
    ('预加载 预加裁 加载完成 preload', '预加载 参考数据'),
    ('motoroutput updateaction update_action 维数 报24次', 'motorOutput updateAction 策略 切换'),
    ('自由度 几个关节 多少关节 几个电机 dof joints', '关节 22 双腿 双臂 头部'),
    ('测距 远近 深度 depth distance stereo', '双目 深度 测距'),
    ('转头 抬头 低头 坐标 光心 tf coordinates', '相机 机身 坐标 头部'),
    ('开机 启动 startup boot', '启动 配置 默认'),
    ('走不动 不走 没反应 起步 deadband', '动作准备 输入 死区'),
    ('选不到 找不到机器人 下拉框 没有机器人 不显示机器人 下拉列表 robot selector dropdown', '选择 机器人 已连接 反馈 有效'),
    ('连接 添加机器人 ssh connect', '连接 SSH ROS 代理 反馈'),
    ('扫描 搜索机器人 找机器人 discover scan wifi network', '扫描 局域网 身份'),
    ('按键 键位 绑定 分配 释放 取消键位 换键 改键 交换 binding bind assign unassign shortcut', '批量 分配 交换 清空 撤销 键位'),
    ('摄像头 相机 镜头 画面 图像 清晰度 帧率 流畅 分辨率 模糊 camera video fps resolution preview', '摄像头 视野 清晰度 帧率 预览'),
    ('键盘 行走 移动 转向 前进 后退 横移 wasd keyboard walk move steering speed', '键盘 控制 速度 档位'),
    ('锁定 解锁 刷新 灰色 禁用 不能执行 不能动 refresh unlock locked disabled', '刷新 状态 解除 锁定 条件'),
    ('编排 连续 顺序 任务 暂停 sequence task schedule pause', '动作 编排 任务'),
    ('部署 安装动作 上传动作 模型 deploy deployment install model', '动作 部署'),
    ('声音 音量 播放 歌 音乐 music volume audio', '音乐 音量 播放'),
    ('报错 错误 日志 error log motoroutput updateaction', '运行 日志 报错 故障'),
    ('字体 字号 大小 英文 中文 language font english chinese', '语言 字体 设置'),
    ('招手 挥手 wave', '招手 风险'),
    ('站起 站立 蹲下 蹲姿 stand crouch', '站立 蹲下 系统 模式'),
]


def terms(text):
    text = text.lower()
    words = re.findall(r'[a-z0-9_]+|[\u4e00-\u9fff]+', text)
    result = []
    for word in words:
        if re.match(r'[\u4e00-\u9fff]', word):
            result.extend(word[i:i+2] for i in range(len(word)-1))
            if len(word) == 1:
                result.append(word)
        else:
            result.append(word)
    stop = {'如何','怎么','怎样','什么','一个','这个','那个','一下','可以','是否','为什么','为什','么会','能不','不能',
            'the','a','an','is','are','do','does','how','what','why','to','i','my','in','of','for','can','it','this','that','and'}
    return [term for term in result if term not in stop]


class Knowledge:
    def __init__(self, path=None):
        data = json.loads((path or ROOT/'web/guide/knowledge.json').read_text(encoding='utf-8'))
        self.version = data['version']
        self.entries = data['entries']
        self.frequencies = collections.defaultdict(collections.Counter)
        self.counts = collections.Counter(e['language'] for e in self.entries)
        lengths = collections.Counter()
        self.postings = collections.defaultdict(set)
        self.lengths = {}
        for index, entry in enumerate(self.entries):
            self.lengths[entry['id']] = sum(entry['terms'].values())
            for term in entry['terms']:
                self.postings[(entry['language'], term)].add(index)
            # Document frequency: one occurrence per document, NOT term frequency.
            self.frequencies[entry['language']].update(entry['terms'].keys())
            lengths[entry['language']] += sum(entry['terms'].values())
        self.average = {lang: lengths[lang]/count for lang,count in self.counts.items()}

    def search(self, question, language='zh', limit=3):
        question = normalize(question)
        for word, replacement in [('预加裁','预加载'),('update_action','updateaction'),('计算板','主控'),('两个镜头','双目摄像头'),('胳膊','手臂'),('扭过去','转头'),('二十二','22'),('十二','12')]:
            question = question.replace(word,replacement)
        if re.search(r'多远|离.{0,8}远近|距离',question) and re.search(r'球|相机|镜头|双目|摄像',question):
            question += ' 双目测距 深度'
        if 'target_q' in question:
            question += ' motorOutput 维数不一致'
        tokens = collections.Counter(terms(question))
        for aliases, expansion in ALIASES:
            if '帧率' in expansion and re.search(r'(?<![a-z])(amp|lr)(?![a-z])',question):
                continue  # A policy/perception question is not a request for FPS settings.
            if any(word in question.lower() for word in aliases.split()):
                for token in terms(expansion) if language == 'zh' else []:
                    tokens[token] = max(tokens[token], .45)
        ranked = []
        candidates = set().union(*(self.postings.get((language,t),set()) for t in tokens))
        for index in sorted(candidates):
            entry = self.entries[index]
            length = self.lengths[entry['id']]
            score = 0
            for term, weight in tokens.items():
                count = entry['terms'].get(term, 0)
                if count:
                    frequency = self.frequencies[language][term]
                    idf = math.log(1+(self.counts[language]-frequency+.5)/(frequency+.5))
                    score += min(weight,2)*idf*count*2.2/(count+1.2*(.25+.75*length/self.average[language]))
            if entry.get('curated'):
                score *= 1.3
            if score > 1.5:
                ranked.append((score, entry))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        return [dict(entry, score=round(score, 3)) for score, entry in ranked[:limit]]

    def candidates(self, question, language='zh', limit=3):
        # Preserve evidence for both halves instead of letting the longer half dominate.
        clauses = [s.strip() for s in re.split(r'[？?；;]|另外|还有|以及|同时|and also|also,',question,flags=re.I) if len(s.strip())>3]
        if len(clauses)<2:
            return self.search(question,language,limit)
        selected = []
        for clause in clauses[:3]:
            for entry in self.search(clause,language,1):
                if entry['id'] not in {e['id'] for e in selected}:selected.append(entry)
        for entry in self.search(question,language,limit):
            if entry['id'] not in {e['id'] for e in selected}:selected.append(entry)
        return selected[:limit]
