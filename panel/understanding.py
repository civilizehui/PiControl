"""Product-specific intent resolution; no telemetry or robot side effects.

Rules match combinations of concepts, not whole evaluation questions. High-confidence
routes select reviewed evidence. Ambiguous/unmatched questions remain model-assisted.
"""
import re
import unicodedata


def normalize(text):
    text = unicodedata.normalize('NFKC', text).lower().strip()
    for before, after in [('预加裁','预加载'),('预加栽','预加载'),('健盘','键盘'),('建盘','键盘'),
                          ('帧绿','帧率'),('画质','清晰度'),('流畅度','帧率'),('卡顿','不流畅'),
                          ('胳膊','手臂'),('扭头','转头'),('扭过去','转头'),('计算板','主控'),
                          ('二十二','22'),('十二','12'),('update_action','updateaction')]:
        text = text.replace(before, after)
    return text


def has(text, pattern):
    return bool(re.search(pattern, text, re.I))


def split_questions(text):
    # Commas and "同时" also describe constraints: 480p同时保持30fps is ONE issue.
    parts = [x.strip(' ，,。\n') for x in re.split(r'[?？;；\n]+|(?:另外|顺便|还有一个问题|再问一个|and also|another question)[，,:： ]*|[，,]\s*(?:还有|以及|再问|also[, ]*)', text, flags=re.I) if x.strip(' ，,。\n')]
    return parts or [text]


def resolve_followup(question, history):
    q = normalize(question)
    subjects = r'摄像|相机|镜头|键盘|键位|按键|电池|电量|预加载|音乐|字体|字号|扫码|扫描|ssh|amp|\blr\b|urdf|imu|camera|binding|keyboard|battery|music|font|关节|手臂|动作编排|部署'
    if not has(q, subjects) and len(q) < 65 and has(q,r'^(那|这个|那个|然后|它|另一|还有呢|how about|then|what about|and |what if)'):
        prior = []
        for item in reversed(history):
            if item['role'] != 'user':
                continue
            prior.insert(0, item['content'])
            if has(normalize(item['content']), subjects) or route(item['content']):
                topics = {route(p) for p in split_questions(item['content'])} - {None}
                if len(topics) > 1:
                    return '指代不明：'+question
                break
        if prior:
            return ' '.join(prior)+'\n追问：'+question
    return question


def execution_request(q):
    q = normalize(q)
    if has(q, r'怎么|怎样|如何|教我|告诉我|how (can|do|to)|show me how'):
        return False
    return has(q, r'(替我|帮我|你来|你能|你可以|直接给我).{0,15}(切换|切成|开启|打开|关闭|启动|重启|连接|改成|调整|站|蹲|执行|停止)|^(请)?(站起来|蹲下|重启机器人)|(?:can|could|would) you (?:please )?(?:switch|start|stop|connect|restart|change|turn)|^(?:please )?(?:restart|connect to|switch to)')


def ambiguous(q):
    q=normalize(q).strip(' ?？。!！')
    return q.startswith('指代不明：') or has(q,r'^(怎么弄|咋弄|咋整|怎么办|怎么操作|不行|有问题|没反应|不动了|它不听话了|那还能用么|那能用吗|那怎么办|help|it does not work|it.s broken)$') or (has(q,r'模式|mode') and not has(q,r'amp|\blr\b|手柄|程序|保护|示教|default|protect|teach|gamepad|input') and has(q,r'切|改|换|switch|change'))


def route(question):
    """Return a stable reviewed document suffix only for strong concept matches."""
    q=normalize(question)
    policy=has(q,r'(?<![a-z])(amp|lr)(?![a-z])')
    camera=has(q,r'摄像|相机|镜头|画面|图像|camera|image|stereo|zed')
    if has(q,r'motoroutput|updateaction|target_q|24.{0,4}(条|次|个)'):
        return 'robot-switch-errors'
    if has(q,r'预加载|参考.{0,5}(数据|加载|未知)|preload|reference data'):
        return 'robot-preload'
    if has(q,r'关节|电机|自由度|dof|joint|手臂|头部') and has(q,r'几个|多少|12|22|20|数量|转动方向|how many|outputs?') and not has(q,r'urdf|顺序|映射'):
        return 'robot-body'
    if has(q,r'urdf|l_wrist|电机.{0,6}(顺序|映射)|joint.{0,6}order') and not has(q,r'tf'):
        return 'robot-urdf'
    if has(q,r'cmd_vel|ros.{0,8}(节点|话题)|ros topic|topic.{0,10}node'):
        return 'robot-ros'
    if has(q,r'坐标|光心|\btf\b|转头|头.{0,6}(转|扭)|coordinates?|image.{0,12}(right|left)|画面.{0,8}(右|左|中间)|图像.{0,8}(右|左)'):
        return 'robot-coordinates'
    if has(q,r'手柄|程序|输入来源|gamepad|input source|program input') and has(q,r'amp|\blr\b|default|protect|保护|系统模式|同一个|一回事|区别|difference'):
        return 'robot-layers'
    if has(q,r'default|teach|示教'):
        return 'robot-layers'
    if policy and has(q,r'开机|启动|通电|做完|踢.{0,5}(后|成)|boot|startup|power.on'):
        return 'robot-amp-startup'
    if policy:
        return 'robot-lr-amp'
    if (camera and has(q,r'稳住|平衡|防摔|balance')) or has(q,r'imu|陀螺仪|惯性|gyroscope'):
        return 'robot-imu'
    if has(q,r'动作准备|直立|站.{0,5}(还|却|不走)|prepare|preparation'):
        return 'robot-prepare'
    if has(q,r'(低档|低速|30%|50%|小档).{0,15}(不动|不走|没反应)|死区|deadband'):
        return 'robot-deadband'
    if has(q,r'速度|档位|转向|steer|speed|gear') and has(q,r'数值|多少|0\.7|0\.52|最高|最大|限速|度|档|maximum|value|degree'):
        return 'faq-speed-values'
    if has(q,r'按键|键位|绑定|换键|改键|binding|shortcut|button') and has(q,r'分配|释放|腾|空|换|改|取消|占|交换|挪|assign|release|bind|swap|unassign|free'):
        return 'faq-binding'
    if has(q,r'键盘|keyboard') and has(q,r'切.{0,8}(页|音乐|界面)|换.{0,4}页|别的页|离开|失焦|switch.{0,12}(page|tab)|navigation|another page'):
        return 'faq-keyboard-navigation'
    if has(q,r'键盘|keyboard') and has(q,r'启用|开启|打开|怎么|如何|咋|去哪|开着走|start|enable|how'):
        return 'faq-keyboard-start'
    if has(q,r'刷新|解锁|refresh|unlock'):
        return 'faq-refresh'
    if has(q,r'选不到|选不了|下拉.{0,6}(空|没有)|列表.{0,5}(空|没)|不在.{0,5}列表|没有可选|selector|dropdown|not.{0,8}(listed|selectable)'):
        return 'faq-robot-selector'
    if has(q,r'扫描|搜到|扫到|搜出来|搜出来|scan|discover') and has(q,r'机器人|设备|ssh|ip|robot|device'):
        return 'faq-discovery'
    if has(q,r'ssh') and has(q,r'一定|确定|证明|enough|prove'):
        return 'faq-discovery'
    if has(q,r'robot_\d|地址结尾|ip|编号|代理.{0,5}叫') and has(q,r'编号|标识|139|104|identity|robot_|address'):
        return 'robot-identity'
    if has(q,r'ssh|ros|代理|绿灯|亮绿') and has(q,r'在线|连接|亮绿|绿灯|执行|online|connect|green'):
        return 'robot-connection'
    if has(q,r'电池|电量|battery|voltage'):
        return 'robot-battery'
    if camera and has(q,r'占用|占着|打不开|没画面|没有画面|黑屏|出图|busy|occupied|no (image|picture)|black screen'):
        return 'robot-camera-ownership'
    if has(q,r'源码|源代码|程序目录|文件.{0,6}(哪里|在哪)|source code'):
        return 'robot-files'
    if has(q,r'主控|芯片|算力|orin|hardware') or (camera and has(q,r'型号|什么牌|具体是什么|which|hardware')):
        return 'robot-hardware'
    if has(q,r'自主|自己.{0,8}(找球|避障|绕|踢球)|自动.{0,8}(找球|避障|绕|踢球)|autonom|obstacle'):
        return 'robot-autonomy'
    if camera and has(q,r'深度|测距|多远|远近|distance|depth'):
        return 'robot-camera-depth'
    if has(q,r'30|720') and has(q,r'15|一半|half') and has(q,r'只有|实际|为什么|为何|怎么.{0,3}才|why|only|actual|received'):
        return 'robot-camera-rate'
    if has(q,r'帧率|清晰度|分辨率|流畅|480|720|fps|resolution') and has(q,r'改|调|换|降|选|设置|保持|how|change|set|keep'):
        return 'faq-camera-settings'
    if has(q,r'字体|字号|字.{0,3}(大|小)|英文|中文|font|language|english|chinese'):
        return 'faq-font'
    if has(q,r'源码|源代码|sdk|程序目录|文件.{0,6}(哪里|在哪)|source code'):
        return 'robot-files'
    if has(q,r'站立|站起|蹲下|蹲姿|crouch|stand up'):
        return 'faq-stand'
    return None
