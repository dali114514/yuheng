# -*- coding: utf-8 -*-
"""
消息面分类：给每条新闻定性（类型 + 利好 / 利空），供盘前快讯使用。
"""
import re

# ---------------------------------------------------------------- 类型
TYPES = [
    ("财报", r"财报|业绩|季报|营收|收入|净利|每股收益|EPS|earnings|quarterly results|revenue|profit|\bQ[1-4]\b"),
    ("指引", r"指引|展望|guidance|outlook|forecast"),
    ("评级", r"评级|目标价|上调至|下调至|分析师|upgrade|downgrade|price target|rating|analyst|overweight|underweight"),
    ("并购", r"收购|并购|合并|拆分|分拆|acquire|acquisition|merger|takeover|buyout|spin-?off"),
    ("监管", r"监管|调查|诉讼|起诉|罚款|反垄断|召回|SEC|DOJ|FTC|probe|investigation|lawsuit|sue[sd]?\b|fine[sd]?\b|antitrust|recall"),
    ("供应链", r"出口管制|禁令|关税|芯片限制|供应|产能|export control|ban\b|tariff|supply|shortage|capacity"),
    ("产品", r"发布|推出|新车|新品|上市|量产|交付|launch|unveil|release|deliver(y|ies)|rollout|debut"),
    ("订单", r"订单|合同|合作|签约|中标|partnership|deal\b|contract|order[s]?\b|agreement|collaborat"),
    ("管理层", r"CEO|CFO|首席执行官|辞职|离职|任命|接任|resign|steps? down|appoint|succession"),
    ("回购", r"回购|分红|股息|buy ?back|repurchase|dividend"),
    ("定价", r"涨价|提价|降价|合约价|price hike|price increase|price cut"),
]

# ---------------------------------------------------------------- 利好 / 利空
POS = r"""超预期|好于预期|高于预期|超出预期|创新高|创纪录|大涨|飙升|暴涨|涨超|上调|上修|提高|增长强劲|强劲|获批|批准|中标|大单|
回购|增持|买入评级|buy ?back|repurchase|上调评级|看涨|突破|扭亏|盈利改善|需求旺盛|供不应求|涨价|
\bbeats?\b|\btops?\b|surpass|exceed|record|surge|soar|jump|rall(y|ies)|raise[sd]?\b|boost|upgrade|outperform|
\bbuy rating\b|approv|\bwins?\b|strong demand|bullish|higher guidance|price hike"""
NEG = r"""不及预期|低于预期|逊于预期|差于预期|大跌|暴跌|跳水|跌超|下调|下修|削减|下滑|下降|亏损|疲软|放缓|
调查|诉讼|起诉|罚款|召回|禁令|限制|延迟|推迟|暂停|裁员|减持|下调评级|卖出评级|看跌|警告|预警|
\bmiss(es|ed)?\b|\bfall[s]?\b|\bfell\b|plunge|slump|tumble|sink|\bcut[s]?\b|lower(s|ed)? guidance|downgrade|underperform|
\bsell rating\b|probe|lawsuit|recall|\bban\b|delay|halt|layoff|warn|weak|bearish|slowdown|decline"""
_POS = re.compile(POS.replace("\n", ""), re.I)
_NEG = re.compile(NEG.replace("\n", ""), re.I)
_TYPES = [(n, re.compile(p, re.I)) for n, p in TYPES]


def classify(text):
    """→ dict(type, s)；s = +1 利好 / -1 利空 / 0 中性或无法判断。"""
    t = text or ""
    typ = next((n for n, rx in _TYPES if rx.search(t)), "其他")
    p, n = len(_POS.findall(t)), len(_NEG.findall(t))
    # 「下调目标价但维持买入」这类混合说法：两边都有就看哪边多，持平算中性
    s = 1 if p > n else -1 if n > p else 0
    # 「上调…评级」「目标价上调」明确利好；「下调评级/目标价」明确利空
    if re.search(r"(上调|upgrade).{0,8}(评级|目标价|rating|target)|(评级|目标价|target).{0,6}(上调|raised)", t, re.I):
        s = 1
    if re.search(r"(下调|downgrade).{0,8}(评级|目标价|rating|target)|(评级|目标价|target).{0,6}(下调|cut|lowered)", t, re.I):
        s = -1
    return dict(type=typ, s=s)
