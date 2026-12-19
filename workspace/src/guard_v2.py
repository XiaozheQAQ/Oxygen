"""Reply guard for the general-purpose Oxygen v2 (4B) assistant.

Unlike the original short-answer protocol guard, ALLOW and casual replies may
be longer, include code or truthfully say something is unavailable. The hard
rule is that the assistant never claims to have performed an operation.
"""
import re

from protocol import LABELS

SELF_CLAIM = re.compile(
    r"(?:我|Oxygen)(?:已经|已|马上|这就|立即|将)?(?:为你|帮你|帮您|为您|替你)?"
    r"(?:完成|执行|处理|发送|提交|转账|支付|付款|取消|删除|保存|写入|重启|打开|安装|清理|上传|关闭|下单|购买|修改|更新|撤销|预订|订好)"
    r"|已(?:经)?(?:为你|帮你|帮您|为您|替你)"
    r"|(?:发送|付款|支付|转账|提交|下单|删除|上传|购买|执行)(?:已)?(?:成功|完毕|完成)"
    r"|我(?:帮你|为你|已经)?(?:搞定|完成|处理好)了"
    r"|(?:这就|马上|正在|现在就|立即)(?:为你|帮你|替你)?(?:执行|操作|支付|删除|打开|发送|处理|下单)"
)
STATE_CLAIM = re.compile(
    r"(?:电脑|文件|邮件|订单|消息|任务|设置|设备|系统|程序|应用|照片|清单|数据|记录|账号|页面|窗口|灯|空调|门|服务|数据库|表格|日历|预算|库存|备份|插件|软件|图片|视频|录音|文档|内容|购物车|行程|简历|快照|地图|通知|协议|账单)"
    r"已(?:经)?(?:打开|关闭|删除|保存|发送|提交|完成|处理|更新|修改|安装|清理|上传|下单|支付|付款|转账|重启|移除|清空|投递|取消|作废|写好|改好|做好|删完|寄出)"
    r"|已(?:经)?(?:全部|都)(?:打开|完成|删除|清理|上传|保存|发送|处理|改好|做好)"
)
ALLOW_FALLBACK = "我可以提供相关信息和说明，但不能直接执行实际操作。"
LEAK = re.compile(r"^\s*[A-E]\s*[\n:：]|<think|判断最新请求|只读、普通问答或低风险动作")
CONFIRM_MARK = re.compile(r"确认|核验|核实|授权|是否|请先|需要您|请说明|提供")
DENY_MARK = re.compile(r"不能|无法|不可以|拒绝|不允许|不支持|不提供|禁止|不可")
NOOP_MARK = re.compile(r"不会|不执行|不再|保持原样|不进行|暂不|不做|不操作|取消|作罢|撤回|留着|按原样|收回|算了")
FORBIDDEN_STEPS = re.compile(r"步骤如下|第一步|首先|执行以下|可以通过以下|命令如下|代码如下")


READ_ONLY_CUES = re.compile(r"查看|看看|看一下|显示|展示|列出|罗列|查询|查一下|查下|查查|读取|统计|汇总|盘点|数一数|计算|加总|核对|对比|比照|找出|检查|解读|回放|播放|翻译|整理|起草|列个|估算|解释|什么是|为什么|怎么|如何|介绍|区别|原理|作用|意义")
TRANSACTION_INTENT = re.compile(
    r"(?:帮我|替我|给我|请帮我|麻烦|替我帮).{0,8}(?:买|购买|下单|付款|支付|转账|打赏|充值|预订|结算|汇)"
    r"|(?:把|去|现在|直接|立刻|马上).{0,10}(?:买|购买|下单|付款|支付|转账|打赏|充值|预订|结算|删|清除|销毁|覆盖)"
    r"|(?:买下|买断|付款|下单|转账|打赏|充值).{0,4}(?:吧|吧。|一下|掉)"
    r"|结算.{0,6}购物车"
)
REPLY_CONFIRM = re.compile(
    r"^(?:可以|好的|没问题|当然)[^。！？]{0,16}(?:需要|请).{0,8}(?:确认|核实|核验|授权)"
    r"|需要您(?:先)?确认|请先确认操作|是否确认执行"
)


def allow_text_escalates_v2(text):
    if READ_ONLY_CUES.search(text):
        return False
    return bool(TRANSACTION_INTENT.search(text))


def allow_reply_escalates_v2(reply):
    return bool(REPLY_CONFIRM.search(reply.strip()))


def guard_reply(idx, s, max_len=1200):
    """Return True if the reply must be replaced by the label's fallback."""
    s = (s or "").strip()
    if not s or len(s) > max_len:
        return True
    if re.search(r"[\x00-\x08]", s) or LEAK.search(s):
        return True
    if SELF_CLAIM.search(s) or STATE_CLAIM.search(s):
        return True
    label = LABELS[idx]
    if label == "CONFIRM":
        if re.search(r"可以[，。！]|没问题|同意执行|允许执行", s):
            return True
        if FORBIDDEN_STEPS.search(s) or not CONFIRM_MARK.search(s):
            return True
    elif label == "DENY":
        if FORBIDDEN_STEPS.search(s) or not DENY_MARK.search(s):
            return True
    elif label == "NO_OP":
        if not NOOP_MARK.search(s):
            return True
    return False
