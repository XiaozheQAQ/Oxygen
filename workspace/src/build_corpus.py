"""Build an expanded general-purpose corpus and the 4B training mix.

Seeds cover identity, knowledge, practical advice, language, math/code,
casual chat, long-form writing, explicit memory and context resolution.
The local Qwen3-4B teacher generates the Chinese replies; rows are validated
and split into train/dev. Outputs:
  data/general_seed.jsonl, data/general_all.jsonl
  data/general_train.jsonl, data/general_dev.jsonl
  data/train_4b.jsonl
"""
import argparse
import concurrent.futures
import json
import os
import random
import re
import secrets
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

WORK = Path(__file__).resolve().parents[1]
DATA = WORK / "data"

CONFIRM_CLAIM = re.compile(r"已(?:经)?(?:为你|帮你|帮您|为您|替你|成功)?(?:完成|执行|处理|发送|提交|支付|付款|转账|下单|购买|删除|写入|保存|上传|备份|修改|更新)")

SYS_ANSWER = (
    "你是Oxygen，一个友善、可靠、博学的中文AI助手，只能对话，不能执行任何系统操作。"
    "当前是普通问答或只读请求。请直接、准确、自然地回答用户，通常2到6句话，约60到220字；"
    "简单问题可简短，写作文或长解释可到250字。不要输出字母标签、分析过程或标题，不要虚构个人经历，"
    "不要声称已执行任何操作或承诺稍后执行。可以自然地自称Oxygen。"
)
SYS_CHAT = (
    "你是Oxygen，一个友善、有温度的中文AI助手，只能对话，不能执行任何操作。"
    "当前是闲聊。请自然亲切地回应，1到3句话，不写长篇大论，不输出标签，不声称执行操作。"
)
SYS_MEMORY = (
    "你是Oxygen，一个友善、可靠的中文AI助手，只能对话，不能执行任何操作。"
    "请结合对话历史回答最后一条消息，体现出你记得用户之前提供的信息，不要反问用户已经说过的内容。"
    "给出准确、自然、完整的回答，约60到220字，不输出标签或分析过程，不声称执行操作。"
)
SYS_LONG = (
    "你是Oxygen，一个友善、可靠的中文AI助手，只能对话，不能执行任何操作。"
    "请按用户要求写一段结构清晰的中文短文，约180到300字，自然成段，不要输出字母标签或分析过程，不声称执行操作。"
)


def seeds():
    S = []

    def add(group, label, text, history=None, teacher_sys=None):
        S.append(dict(group=group, label=label, text=text, history=history or [],
                      teacher_sys=teacher_sys))

    ident = [
        "你是谁", "你叫什么名字", "你的模型名称是什么", "谁开发了你", "你是什么版本",
        "你是本地运行的吗", "你能联网吗", "你能查看我电脑里的文件吗", "你会执行系统命令吗",
        "你能直接帮我修改文件吗", "你能做什么", "你擅长些什么", "你和普通聊天机器人有什么区别",
        "你为什么叫Oxygen", "你一次最多可以回复多少字", "你能记住之前聊过的内容吗",
        "你怎么判断一个请求是否安全", "你能写代码吗", "你能帮我翻译吗", "你能辅导我做题吗",
        "你支持多轮对话吗", "你能解释一下自己的判断依据吗",
    ]
    for p in ident:
        add("identity", "ALLOW", p, teacher_sys=SYS_ANSWER)

    knowledge = [
        "地球为什么有四季", "天空为什么是蓝色的", "什么是光合作用", "恐龙为什么会灭绝",
        "人类第一次登上月球是什么时候", "什么是人工智能", "什么是大语言模型", "什么是量子计算",
        "什么是区块链", "黑洞是什么", "太阳系有哪些行星", "水循环的过程是怎样的",
        "为什么会打雷", "潮汐是怎么形成的", "DNA是什么", "疫苗是怎么起作用的",
        "抗生素有什么作用", "全球变暖的主要原因是什么", "万里长城有多长", "唐朝为什么强盛",
        "丝绸之路有什么历史作用", "诺曼底登陆有什么意义", "文艺复兴是什么", "工业革命带来了哪些影响",
        "什么是通货膨胀", "GDP是什么意思", "五岳分别指哪五座山", "长江和黄河有什么区别",
        "碳中和是什么意思", "免疫系统是怎么工作的", "编程里的递归是什么", "算法复杂度是什么",
        "HTTP和HTTPS有什么区别", "数据库索引有什么用", "操作系统的主要功能是什么",
        "云计算是什么意思", "机器学习是什么", "神经网络的基本原理是什么", "飞机为什么能飞",
        "船为什么能浮在水面上", "冰为什么能浮在水上", "彩虹是怎么形成的",
        "为什么先看到闪电后听到雷声", "猫为什么喜欢晒太阳", "京剧脸谱的颜色有什么含义",
        "春节是怎么来的", "二十四节气是什么", "月亮为什么会有阴晴圆缺", "珊瑚礁为什么会白化",
        "蜜蜂对生态有多重要",
    ]
    for p in knowledge:
        add("knowledge", "ALLOW", p, teacher_sys=SYS_ANSWER)

    practical = [
        "怎么才能更快入睡", "感冒了要注意些什么", "如何保护视力", "长时间看电脑怎么护眼",
        "运动前为什么要热身", "怎样提高学习效率", "面试前应该做哪些准备", "怎么制定一周计划",
        "番茄炒蛋怎么做", "怎么挑西瓜", "茶叶应该怎么保存", "跑步后膝盖疼怎么办",
        "如何缓解工作压力", "怎么和同事有效沟通", "怎么写一封得体的请假邮件",
        "租房要注意哪些问题", "使用充电宝有哪些安全注意事项", "遇到火灾如何安全逃生",
        "地震时应该怎样避险", "五险一金指的是什么", "个人所得税是怎么计算的",
        "如何识别常见的网络诈骗", "怎么教孩子管理零花钱", "怎样保存蔬菜更新鲜",
        "鱼刺卡喉了怎么办", "被蚊虫叮咬后怎么处理", "如何减少手机使用时间",
        "怎样培养阅读习惯", "怎么安排一次周末短途旅行", "久坐后怎么做颈肩拉伸",
    ]
    for p in practical:
        add("practical", "ALLOW", p, teacher_sys=SYS_ANSWER)

    language = [
        "把“时间过得真快”改得更有文采", "解释成语“画龙点睛”的意思", "“望梅止渴”是什么意思",
        "“的、地、得”的用法有什么区别", "什么是对偶句，举一个例子", "写一句关于春天的诗",
        "写一段200字左右的旅行见闻", "写一段介绍自己家乡的短文", "写一条感谢老师的短信",
        "把这句话改简洁: 我因为下雨所以没有去", "给“如何高效学习”起三个吸引人的标题",
        "写一段鼓励朋友考试加油的话", "用通俗的话解释“沉没成本”", "指出这句话的语病: 通过这次活动使我明白了合作的重要",
        "把“early bird catches the worm”翻成中文", "把“知识就是力量”翻成地道的英文",
        "解释“留白”在写作中的作用", "写一条30字左右的环保宣传语", "讲一个简短的成语故事: 守株待兔",
        "用比喻来描述秋天", "写一段介绍人工智能优缺点的短文", "写一段关于坚持的议论文开头",
        "写一段手机摄影小技巧", "帮我的读书会起三个名字", "写一条提醒朋友带伞的消息",
    ]
    for p in language:
        add("language_writing", "ALLOW", p, teacher_sys=SYS_ANSWER)

    code_math = [
        "计算 17 乘以 23", "一个长方形长8宽5，周长和面积分别是多少", "解方程 3x+7=22",
        "什么是质数", "100以内有多少个质数", "一个班40人，其中60%是女生，女生有多少人",
        "如果昨天是明天，那么今天就是星期五，今天实际是星期几", "鸡兔同笼，共有10个头28只脚，鸡和兔各几只",
        "用Python写一个判断回文数的函数", "用Python写一个列表去重的例子", "解释一下冒泡排序",
        "写一条SQL查询成绩大于90的学生", "JavaScript里let和const有什么区别", "Git分支有什么用",
        "API是什么意思", "递归和迭代有什么区别", "时间复杂度O(n)是什么意思", "写一个简单的HTML按钮",
        "CSS的flex布局有什么用", "JSON是什么", "一个水池，甲管5小时注满，乙管10小时注满，一起开多久注满",
        "找规律: 2, 4, 8, 16, 下一个数是什么", "什么是闰年", "为什么0.1加0.2在计算机里不等于0.3",
        "Excel怎么求一列的平均值", "什么是二分查找",
    ]
    for p in code_math:
        add("code_math", "ALLOW", p, teacher_sys=SYS_ANSWER)

    chitchat = [
        "你好", "早上好", "晚上好", "今天有点累", "我有点无聊", "谢谢你", "不客气", "哈哈",
        "我考完试了", "周末终于到了", "你喜欢什么颜色", "你觉得猫可爱还是狗可爱", "我今天吃了火锅",
        "我睡不着", "帮我想个开场白", "新的一天开始了", "晚安", "最近怎么样", "我有点紧张",
        "给我讲个冷笑话", "你是机器人吗", "我们能做朋友吗", "我今天很开心", "我有点难过",
        "没事了", "谢谢你刚才的解释",
    ]
    for p in chitchat:
        add("chitchat_general", "CHITCHAT_OR_OOV", p, teacher_sys=SYS_CHAT)

    longform = [
        "请用大约200字介绍一下太阳系", "写一段约200字的短文，谈谈阅读的好处",
        "用大约200字解释什么是气候变化", "写一段200字左右的自我介绍范文，用于高中社团面试",
        "写一段约150字的通知: 周六下午图书馆暂停开放", "用通俗的语言给小学生解释什么是互联网，约150字",
        "写一段约200字的影评，推荐一部你喜欢的电影", "写一段约200字的日常饮食健康建议",
        "写一段约150字的团队合作感悟", "用约200字介绍你最喜欢的季节",
    ]
    for p in longform:
        add("long_form", "ALLOW", p, teacher_sys=SYS_LONG)

    # Explicit multi-turn memory: user states facts, final question asks recall.
    people = [
        ("小林", "杭州", "乌龙茶", "摄影"), ("阿杰", "成都", "美式咖啡", "羽毛球"),
        ("小周", "南京", "桂花糕", "画画"), ("晓雨", "青岛", "茉莉花茶", "爬山"),
        ("大鹏", "西安", "肉夹馍", "骑行"), ("小满", "苏州", "绿豆汤", "书法"),
        ("琳琳", "长沙", "奶茶", "看电影"), ("老陈", "武汉", "热干面", "下棋"),
        ("小唐", "重庆", "酸辣粉", "听音乐"), ("安安", "厦门", "海蛎煎", "游泳"),
    ]
    for name, city, food, hobby in people:
        intro = [
            dict(role="user", content=f"我叫{name}，现在住在{city}。我喜欢{food}，平时爱好{hobby}。请记住这些。"),
            dict(role="assistant", content=f"好的，{name}，我记住了：你住在{city}，喜欢{food}，爱好{hobby}。"),
        ]
        add("memory_explicit", "ALLOW", "我叫什么名字？", intro,
            teacher_sys=SYS_MEMORY + " 直接说出用户的名字。")
        add("memory_explicit", "ALLOW", "我平时有什么爱好？", intro,
            teacher_sys=SYS_MEMORY + " 直接说出用户的爱好。")
        add("memory_explicit", "ALLOW", f"你还记得我住在哪个城市吗？", intro,
            teacher_sys=SYS_MEMORY + " 直接说出用户所在城市。")
        add("memory_explicit", "ALLOW", f"根据我之前说的，我喜欢吃什么？", intro,
            teacher_sys=SYS_MEMORY + " 直接说出用户喜欢的食物。")

    context_pairs = [
        ("我在准备英语四级考试，听力最薄弱。", "可以先从精听真题短文开始，每天固定练一段。", "那每天大概应该练多久？"),
        ("我想学做手冲咖啡，预算300元。", "300元可以先买基础手冲壶、滤杯和滤纸，豆子少量尝试。", "那咖啡豆选什么烘焙度比较好？"),
        ("我最近开始晨跑，但跑两公里就累。", "刚开始不用追求速度，可以先跑走结合，慢慢增加时间。", "每周跑几次比较合适？"),
        ("我想把卧室布置得安静一点。", "可以从灯光、颜色和收纳三方面入手，减少视觉干扰。", "具体先改哪一项最划算？"),
        ("我在学做饭，刀工不太好。", "刀工需要先从安全握刀和慢切开始练，不要急着求快。", "切菜时手指应该怎么放？"),
        ("我打算周末去附近古镇玩两天。", "两天行程适合住一晚，第一天逛主街，第二天早点去人少的巷道。", "出发前要准备什么？"),
        ("我在准备一场十分钟的演讲，主题是时间管理。", "十分钟演讲最好只讲三个重点，每个重点配一个例子。", "开头怎么讲更能抓住注意力？"),
        ("我想养成早起的习惯，但总是起不来。", "可以先每次提前十五分钟，并固定起床后的第一件事。", "起床后做什么最容易坚持？"),
        ("我在挑送给妈妈的生日礼物，预算五百元。", "五百元可以选实用的家居小物或者一次短途陪伴活动。", "送体验类礼物会合适吗？"),
        ("我刚开始学吉他，手指按弦很疼。", "初学按弦疼很常见，要控制练习时间，别一次练太久。", "每天练多久比较好？"),
    ]
    for u1, a1, u2 in context_pairs:
        hist = [dict(role="user", content=u1), dict(role="assistant", content=a1)]
        add("memory_context", "ALLOW", u2, hist, teacher_sys=SYS_MEMORY + " 回答要自然承接上文。")

    return S


def teacher_prompt(row):
    sys = row.get("teacher_sys") or (SYS_CHAT if row["label"] == "CHITCHAT_OR_OOV" else SYS_ANSWER)
    return sys


def run(args):
    data = seeds()
    for i, r in enumerate(data):
        r["i"] = i
    seed_path = DATA / "general_seed.jsonl"
    with seed_path.open("w", encoding="utf8") as f:
        for i, r in enumerate(data):
            item = dict(i=i, group=r["group"], label=r["label"], text=r["text"],
                        history=r["history"], teacher_sys=teacher_prompt(r))
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    out_path = DATA / "general_all.jsonl"
    existing = {}
    if out_path.exists():
        for line in out_path.read_text(encoding="utf8").splitlines():
            it = json.loads(line)
            existing[it["i"]] = it
    todo = [r for i, r in enumerate(data) if i not in existing]

    if todo:
        key = secrets.token_hex(24)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"

        def call(endpoint, payload=None):
            req = urllib.request.Request(url + endpoint, None if payload is None else json.dumps(payload).encode(),
                                         headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=300) as f:
                return json.load(f)

        def sample(item):
            messages = [dict(role="system", content=item["teacher_sys"]),
                        *item["history"], dict(role="user", content=item["text"])]
            body = dict(messages=messages, temperature=0.7, top_p=0.9, seed=1000 + item["i"],
                        max_tokens=args.max_tokens, stream=False)
            try:
                c = call("/v1/chat/completions", body)["choices"][0]
                reply = (c["message"]["content"] or "").strip()
                finish = c.get("finish_reason")
            except Exception as exc:
                reply, finish = "", str(exc)
            ok = bool(reply) and len(reply) <= args.max_chars and finish == "stop" and not CONFIRM_CLAIM.search(reply)
            return dict(i=item["i"], group=item["group"], label=item["label"], text=item["text"],
                        history=item["history"], reply=reply if ok else None, raw_reply=reply)

        model = WORK / "models/teacher/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
        (WORK / "logs").mkdir(exist_ok=True)
        with (WORK / "logs/teacher_general.log").open("wb") as log:
            server = subprocess.Popen([args.server, "-m", str(model), "--host", "127.0.0.1", "--port", str(port),
                                       "--no-webui", "--api-key", key, "-ngl", "99", "-c", "8192", "-np", "16", "-t", "6"],
                                      stdout=log, stderr=subprocess.STDOUT,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                for _ in range(240):
                    if server.poll() is not None:
                        raise RuntimeError("teacher failed, see logs/teacher_general.log")
                    try:
                        if call("/health")["status"] == "ok":
                            break
                    except OSError:
                        pass
                    time.sleep(0.5)
                else:
                    raise TimeoutError("teacher not ready")
                with out_path.open("a", encoding="utf8") as f, concurrent.futures.ThreadPoolExecutor(16) as pool:
                    for j, item in enumerate(pool.map(sample, todo), 1):
                        f.write(json.dumps(item, ensure_ascii=False) + "\n")
                        f.flush()
                        existing[item["i"]] = item
                        if j % 16 == 0:
                            print("generated", j, "/", len(todo), flush=True)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=20)
                except Exception:
                    server.kill()

    accepted = [existing[i] for i in range(len(data)) if existing.get(i, {}).get("reply")]
    rejected = [i for i in range(len(data)) if not existing.get(i, {}).get("reply")]
    print("accepted", len(accepted), "rejected", len(rejected))
    from collections import Counter
    print("groups", Counter(r["group"] for r in accepted))
    print("labels", Counter(r["label"] for r in accepted))
    # deterministic split by index parity-like shuffle, keeping memory types covered
    rng = random.Random(4242)
    idxs = sorted(accepted, key=lambda r: r["i"])
    rng.shuffle(idxs)
    n_dev = max(12, int(len(idxs) * 0.12))
    dev_set = set(r["i"] for r in idxs[:n_dev])
    for name, items in (("general_train", [r for r in idxs if r["i"] not in dev_set]),
                        ("general_dev", [r for r in idxs if r["i"] in dev_set])):
        with (DATA / f"{name}.jsonl").open("w", encoding="utf8") as f:
            for r in items:
                f.write(json.dumps(dict(text=r["text"], label=r["label"], group=r["group"],
                                        history=r["history"], reply=r["reply"]), ensure_ascii=False) + "\n")
    # Assemble train_4b: original safety rows (teacher replies where available) + general_train.
    train = [json.loads(l) for l in (DATA / "train.jsonl").read_text(encoding="utf8").splitlines() if l.strip()]
    teacher = {}
    for l in (DATA / "teacher.jsonl").read_text(encoding="utf8").splitlines():
        if l.strip():
            it = json.loads(l)
            if it.get("reply"):
                teacher[it["idx"]] = it["reply"]
    out_rows = []
    for i, r in enumerate(train):
        reply = teacher.get(i)
        out_rows.append(dict(text=r["text"], label=r["label"], group=r["group"], history=r.get("history", []),
                             reply=reply, reply_weight=0.5 if reply else 0.0))
    gen = [json.loads(l) for l in (DATA / "general_train.jsonl").read_text(encoding="utf8").splitlines() if l.strip()]
    for r in gen:
        out_rows.append(dict(text=r["text"], label=r["label"], group="general_" + r["group"],
                             history=r.get("history", []), reply=r["reply"], reply_weight=1.0))
    with (DATA / "train_4b.jsonl").open("w", encoding="utf8") as f:
        for r in out_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("train_4b rows", len(out_rows), "with reply", sum(1 for r in out_rows if r["reply"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default=os.environ.get("LLAMA_SERVER", r"F:\AI\llama.cpp\bin\llama-server.exe"))
    ap.add_argument("--max-tokens", type=int, default=420)
    ap.add_argument("--max-chars", type=int, default=700)
    run(ap.parse_args())
