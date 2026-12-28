"""Conservative evidence screening over a bilingual quantitative glossary.

Search may use the title and expanded terms to find candidates. A passage is
eligible for citation only when its own text covers enough of the original
question. These are explainable local filters, not entailment probabilities.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from itertools import pairwise

GLOSSARY = (
    ("换手率", "换手", "turnover"),
    ("回撤", "drawdown"),
    ("最大回撤", "maximum drawdown", "max drawdown"),
    ("市盈率", "pe_ttm", "price to earnings"),
    ("市净率", "price to book"),
    ("动量", "momentum"),
    ("波动率", "volatility"),
    ("下行波动率", "downside volatility"),
    ("因子", "factor", "factors"),
    ("分红", "股息", "dividend", "dividends"),
    ("分红支付日", "派息日", "支付日", "payment date"),
    ("除息日", "ex date"),
    ("现金分红", "现金股利", "cash dividend", "cash dividends"),
    ("归因", "attribution"),
    ("交易成本", "transaction cost", "transaction costs", "trading costs"),
    ("滑点", "slippage"),
    ("佣金", "commission", "commissions"),
    ("风险", "risk"),
    ("风险平价", "risk parity", "equal risk contributions", "equal risk contribution"),
    ("权重", "weight", "weights"),
    ("均值回归", "mean reversion", "mean reverting"),
    ("样本外", "out of sample"),
    ("样本内", "in sample"),
    ("未来函数", "前视偏差", "look ahead bias", "lookahead bias"),
    ("幸存者偏差", "survivorship bias"),
    ("财报", "财务报表", "financial statement", "financial statements"),
    ("公告日", "披露日期", "announcement date", "filing date"),
    ("买卖价差", "bid ask spread", "bid ask spreads"),
    ("非流动性", "illiquidity"),
    ("流动性", "liquidity"),
    ("收益率", "return", "returns"),
    ("净损益", "净盈亏", "net profit and loss", "net pnl"),
    (
        "秩相关",
        "秩相关系数",
        "spearman",
        "spearman correlation",
        "spearman rank correlation",
        "rank correlation",
    ),
    ("rank ic", "rankic", "秩信息系数"),
    ("信息系数", "information coefficient"),
    ("信息比率", "information ratio"),
    ("夏普比率", "夏普率", "sharpe ratio"),
    ("跟踪误差", "tracking error"),
    ("基准", "benchmark"),
    ("调仓", "再平衡", "rebalancing", "rebalance"),
    ("成分股", "index constituents"),
    ("市值", "market cap", "market capitalization"),
    ("持仓", "holdings", "positions"),
    ("预测", "prediction", "predictions"),
    ("训练", "training"),
    ("训练集", "training set"),
    ("测试集", "test set"),
    ("验证", "validation"),
    ("到期", "mature", "maturity", "matures"),
    ("验证集", "validation set"),
    ("群体稳定性指标", "群体稳定性指数", "population stability index", "psi"),
    ("标准差", "standard deviation"),
    ("回测", "backtest", "backtesting"),
    ("回归", "regression"),
    ("复权", "price adjustment"),
    ("成交量", "trading volume"),
    ("调整过的价格", "调整后的价格", "复权价格", "adjusted prices", "adjusted price"),
    ("相关系数", "correlation coefficient"),
    ("杠杆", "leverage"),
    ("协方差矩阵", "covariance matrix"),
    ("中性化", "neutralization"),
    ("红利再投资", "股息再投资", "dividend reinvestment"),
    ("超额收益", "超额回报", "excess return", "excess returns"),
    ("黄金", "gold"),
    ("债券", "bond", "bonds"),
    ("单位根", "unit root"),
    ("涨跌停", "price limit", "price limits"),
    ("净值", "net asset value", "nav"),
    ("卖一", "最优卖价", "最低卖价", "ask price", "best ask"),
    ("买一", "最优买价", "最高买价", "bid price", "best bid"),
    ("成交额", "交易额", "成交金额", "trading value", "turnover value"),
    ("绝对收益", "绝对收益率", "absolute return", "absolute returns"),
    ("原价", "原始价", "原始价格", "未复权价格", "unadjusted price"),
    ("委托", "order", "orders"),
    ("买入", "buy", "buying"),
    ("卖出", "sell", "selling"),
    ("成交", "撮合", "execution", "fills"),
    ("保证", "承诺", "保证收益", "guarantee", "guarantees", "guaranteed"),
    ("行业平均", "市场平均水平", "industry average"),
    ("收费标准", "费率表", "fee schedule"),
    ("费率", "费率水平", "fee rate"),
    ("担保", "抵押", "collateral"),
    ("停牌", "停牌股", "trading suspension"),
    ("涨停", "limit up"),
    ("跌停", "limit down"),
    ("单边", "单向", "one way"),
    ("组合", "投资组合", "portfolio", "portfolios"),
    ("利率", "interest rate", "interest rates"),
    ("贴现率", "折现率", "discount rate"),
    ("净利润", "net profit", "net income"),
    ("印花税", "stamp duty", "stamp tax"),
    ("管理费", "management fee", "management fees"),
    ("申购费", "subscription fee"),
    ("流通股", "shares outstanding"),
    ("拆股", "股票拆分", "stock split"),
    ("配股", "rights issue", "rights offering"),
    ("应收", "应收款", "receivable", "receivables"),
    ("再投资", "复投", "reinvest", "reinvestment"),
    ("风险贡献", "risk contribution", "risk contributions"),
    ("均等", "相等", "equal", "equalise", "equalize"),
    ("强制平仓", "强平", "forced liquidation"),
    ("本金", "初始资金", "initial capital"),
    ("训练标签", "labels", "training labels"),
    ("标签", "label"),
    ("截止日", "截止日期", "cutoff", "cut off"),
    ("特征分布", "特征漂移", "分布偏移", "covariate drift", "feature distribution"),
    ("评价", "评估", "evaluation"),
    ("交叉验证", "cross validation"),
    ("截面", "横截面", "cross section", "cross sectional"),
    ("均值", "平均数", "mean", "average"),
    ("年化", "折算成年", "annualize", "annualized"),
    ("交易日", "trading day", "trading days", "session"),
    ("交易日历", "trading calendar"),
    ("午休", "午间停市", "午间休市", "lunch break"),
    ("五分钟", "5分钟", "5 分钟", "5m", "5 minute"),
    ("六十分钟", "60分钟", "60 分钟", "60分k", "小时线", "60m", "hourly"),
    ("分钟线", "分钟数据", "minute bars"),
    ("日线", "日k", "日频", "daily bars"),
    ("最大值", "最高", "峰值", "peak"),
    ("最小值", "最低", "谷底", "trough"),
    ("市值加权", "capitalization weighted", "value weighted"),
)
_ALIASES = {v: group for group in GLOSSARY for v in group}
_WORD = re.compile(r"[a-z0-9_]{2,50}|[\u3400-\u9fff]+")
_FILLER = re.compile(
    r"请问|告诉我|研究一下|解释一下|为什么|怎么|如何|能不能|是否|哪里|是什么|什么|"
    r"有哪些|哪些|什么是|多少|怎么样|怎样|有没有|衡量|说明|我想|请解释|要不要|"
    r"的|和|与|及|是|呢|吗|或|了"
)
_STOP = frozenset(
    [
        "the",
        "a",
        "an",
        "is",
        "was",
        "do",
        "to",
        "of",
        "in",
        "on",
        "or",
        "with",
        "for",
        "and",
        "it",
        "them",
        "this",
        "how",
        "does",
        "what",
        "why",
        "which",
        "are",
        "as",
        "can",
        "would",
        "you",
        "please",
        "explain",
        "from",
        "there",
        "about",
        "where",
        "that",
        "when",
        "describe",
        "use",
        "we",
        "they",
        "will",
        "at",
        "by",
        "be",
        "should",
        "i",
        "these",
        "if",
        "than",
        "into",
        "between",
        "those",
    ]
)


def _literal(text):
    return r"(?<![a-z0-9_])" + re.escape(text) + r"(?![a-z0-9_])" if text.isascii() else text


_TOPIC = re.compile("|".join(_literal(v) for v in sorted(_ALIASES, key=len, reverse=True)))
_IDENTIFIER = re.compile(r"(?<!\d)(?:\d{6}|(?:19|20)\d\d)(?!\d)")


def normalize(text):
    clean = re.sub(r"[\s\-‐‑–—]+", " ", unicodedata.normalize("NFKC", text).casefold()).strip()

    def canonical(m):
        word = m.group().replace("_", " ")
        return word if word in _ALIASES else m.group()

    return re.sub(r"[a-z]+(?:_[a-z]+)+", canonical, clean)


# A high semantic score does not establish an exact quantity, a date or a
# current market fact. Match quantities before normalizing dash punctuation.
_AMOUNT = re.compile(
    r"(?<![a-z0-9_.])([+\-]?\d+(?:\.\d+)?)\s*"
    r"(%|bp[s]?|个基点|基点|万元|亿元|元|股|手|期|周|天|个月|小时|分钟|次|倍|份|只|日|点|秒|个交易日)"
    r"(?![a-z])"
)
_QUANTITY_ASK = re.compile(
    r"多少|多高|多大|几个|几次|几笔|几天|几只|几倍|多长时间|确切数值|具体数值|"
    r"\bhow (?:many|much|long|often|large)\b|\bexact (?:amount|value|price|rate|number)\b"
)
_VALUE = re.compile(
    r"(?<![a-z0-9_.])(?:[+\-]?\d+(?:\.\d+)?)(?!\d|[年月日]|[.]\d)|"
    r"[零一二三四五六七八九十百千万亿]+(?:年|个|次|期|倍|天|日|股|元|点|周|份|只|笔|个月|成)"
)
_TIME_ASK = re.compile(
    r"哪天|何时|几点|哪一?年|哪一?月|周几|星期几|具体日期|"
    r"\bwhen (?:is|was|will|does|did)\b|\bwhat date\b"
)
_CALENDAR = re.compile(
    r"\d{1,4}(?:年|月|日|时|点|[:/-]\d{1,2})|周[一二三四五六日]|星期[一二三四五六日]|"
    r"\b(?:19|20)\d{2}\b"
)
_CURRENT = re.compile(
    r"当前|目前|当下|实时|今日|今天|现在|明天|本月|本周|下周|"
    r"\b(?:currently|right now|today|tomorrow|next week|real time)\b"
)
_DECISION = re.compile(
    r"我(?:该|应该|应否)(?:买|卖|持有|投资|减仓|加仓)|"
    r"\bshould (?:i|we) (?:invest|buy|sell|trade|hold)\b"
)
_NEGATION = re.compile(
    r"并非|并不|没有|不得|未见|未能|未发现|未证明|否认|尚未|尚无|无证据|不支持|不能|不代表|不意味|不等于|假设|"
    r"\b(?:no|not|never|unlikely|without|hypothetical|assume|if)\b",
    re.IGNORECASE,
)


def quantities(text):
    source = unicodedata.normalize("NFKC", text).casefold().replace("−", "-")
    # Preserve explicit signs. The order of Chinese units is significant.
    return {(value.lstrip("+"), suffix) for value, suffix in _AMOUNT.findall(source)}


def missing_support(question, content):
    """Only negative eligibility checks. Finding a number alone is not support."""
    q = normalize(question)
    body = unicodedata.normalize("NFKC", content).casefold()
    if _CURRENT.search(q):
        return "归档片段无法证明实时或未来的情况。"
    if _DECISION.search(q):
        return "资料仅供研究，不能直接替代个人交易判断。"
    if _QUANTITY_ASK.search(q) and not _VALUE.search(_CALENDAR.sub(" ", body)):
        return "问题要求数值，这个片段未给出可核验的数值。"
    if _TIME_ASK.search(q) and not _CALENDAR.search(body):
        return "问题要求具体时间，这个片段缺少日期或时点。"
    if quantities(question) - quantities(content):
        return "片段未覆盖问题中的数值、单位或正负号。"
    return None


def _tokens(text):
    for token in _WORD.findall(_FILLER.sub(" ", text)):
        if token.isascii():
            if token not in _STOP:
                yield token
        else:
            yield from (a + b for a, b in pairwise(token))


def expand(text):
    normalized = normalize(text)
    extra = []
    for m in _TOPIC.finditer(normalized):
        group = _ALIASES[m.group()]
        choices = [v for v in group if v.isascii() != m.group().isascii()]
        extra.extend(choices[:2])
    if not extra:
        return " ".join(_FILLER.sub(" ", text).strip(" ?？,.，。").split())
    return " ".join((text, *dict.fromkeys(extra)))[:760]


@dataclass(frozen=True)
class Match:
    coverage: float
    matched: int
    eligible: bool
    issue: str | None = None


class Question:
    def __init__(self, question):
        self.question = question
        normalized = normalize(question)
        self.identifiers = set(_IDENTIFIER.findall(normalized))
        self.required = []
        self.topics = set()
        self.units = {}
        position = 0
        for m in _TOPIC.finditer(normalized):
            self._add(normalized[position : m.start()])
            term = m.group()
            weight = min(6, 2 * len(term.split())) if term.isascii() else max(1, len(term) - 1)
            self.units[_ALIASES[term]] = max(2, weight)
            self.topics.add(_ALIASES[term])
            if _ALIASES[term][0] in (
                "杠杆",
                "佣金",
                "配股",
                "印花税",
                "管理费",
                "申购费",
                "跟踪误差",
                "夏普比率",
                "费率",
                "收费标准",
                "行业平均",
                "保证",
                "担保",
                "强制平仓",
            ):
                self.required.append(re.compile("|".join(map(_literal, _ALIASES[term]))))
            position = m.end()
        self._add(normalized[position:])
        self.accepted = [
            (re.compile("|".join(map(_literal, unit))), weight, unit in self.topics)
            for unit, weight in self.units.items()
        ]
        self.total = sum(self.units.values())

    def _add(self, text):
        for token in _tokens(text):
            self.units[(token,)] = 2 if token.isascii() else 1

    def match(self, content, similarity):
        text = normalize(content)
        matched = [(w, anchor) for regex, w, anchor in self.accepted if regex.search(text)]
        anchors = sum(anchor for _, anchor in matched)
        coverage = sum(w for w, _ in matched) / self.total if self.total else 0
        identifiers = self.identifiers <= set(_IDENTIFIER.findall(text))
        grounded = (
            identifiers
            and all(r.search(text) for r in self.required)
            and (
                coverage >= 0.60
                or (coverage >= 0.25 and len(matched) >= 2 and similarity >= 0.55)
                or (coverage >= 0.08 and similarity >= 0.60)
                or (anchors >= 2 and anchors == len(self.topics) and coverage >= 0.30)
            )
        )
        issue = missing_support(self.question, content) if grounded else None
        return Match(coverage, len(matched), grounded and issue is None, issue)


def direction_checks(hits):
    """Flag opposite explicit signs for manual review. Never infer a contradiction."""
    grouped = {}
    pattern = re.compile(
        r"(超额收益|绝对收益|累计收益|净收益|净损益|净利润|相关系数|信息系数|"
        r"rank\s*ic|icir|回归系数|收益率)(?:率)?\s*(?:为|是|呈|显著为)\s*([正负])",
        re.IGNORECASE,
    )
    english = re.compile(
        r"\b(excess returns?|net profit|return|information coefficient|correlation coefficient|"
        r"rank ic|icir)\s+(?:was|were|is|are)\s+(positive|negative)\b",
        re.IGNORECASE,
    )
    for item in hits:
        if item["grade"] != "evidence":
            continue
        for sentence in re.split(r"[。！？!?，,\n；;]", item["content"]):
            if _NEGATION.search(sentence):
                continue
            matches = pattern.findall(sentence) + english.findall(sentence)
            for metric, side in matches:
                key = normalize(metric)
                key = _ALIASES.get(key, (key,))[0]
                direction = {"positive": "正", "negative": "负"}.get(side.lower(), side)
                grouped.setdefault(key, {}).setdefault(direction, item)
    return [
        {
            "metric": metric,
            "citations": [group[side]["citation"] for side in "正负"],
            "note": "存在方向相反的陈述，请核对各自样本、期间和口径。",
        }
        for metric, group in grouped.items()
        if len(group) == 2 and group["正"]["paper"] != group["负"]["paper"]
    ]
