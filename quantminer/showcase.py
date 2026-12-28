"""Deterministic offline portfolio page. No live endpoints, embeds or scripts."""

from html import escape

from quantminer.public_report import clean
from quantminer.spec import INDICES


def _plot(curve):
    values = [0.0, *(point[1] for point in curve)]
    lo, hi = min(values), max(values)
    if lo == hi:
        lo, hi = -0.01, 0.01

    def y(v):
        return 241 - 212 * (v - lo) / (hi - lo)

    points = " ".join(f"{i * 912 / len(curve):.2f},{y(v):.2f}" for i, v in enumerate(values))
    guides = "".join(f'<path d="M{x},29 V241"/>' for x in (228, 456, 684))
    ticks = "".join(f"<span>{v:.2%}</span>" for v in (hi, (hi + lo) / 2, lo))
    return f"""<div class="plot">
    <small class="scale">{ticks}</small>
    <svg viewBox="0 0 912 270" preserveAspectRatio="none" role="img"
    aria-label="从期初零收益开始的累计净收益曲线，虚线表示零收益">
    <g stroke="#bed0d8" stroke-width="1">{guides}
    <path d="M0,29 H912 M0,135 H912 M0,241 H912"/></g>
    <path d="M0,{y(0):.2f} H912" stroke="#617689" stroke-dasharray="6 5"/>
    <polyline points="{points}" stroke="#087969" fill="none" stroke-width="2.6"
      vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg></div>"""


_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#ecefea;color:#152d3b;font:15px/1.6 system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1080px,100%);margin:0 auto;padding:clamp(16px,5vw,60px)}
header,.between,dl{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
header{border-bottom:1px solid #adbfbc;padding-bottom:14px;font-weight:650}
header span{color:#086e63;letter-spacing:.13em}
h1{font-size:clamp(28px,4.4vw,46px);margin:24px 0 0;letter-spacing:-.025em}
h2{font-size:18px;margin:0}
p,dl{margin:7px 0}
small,p,dt,footer{color:#475e68}
.scope{display:flex;gap:3px 1.2em;flex-wrap:wrap}
.scope span{white-space:nowrap}
dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;background:#35505b;border-radius:12px;overflow:hidden;margin:22px 0}
dl div{padding:clamp(10px,2vw,22px);background:#163343;height:100%}
dt{color:#c4d6dc;font-size:14px}
dd{color:white;font-size:clamp(18px,3.4vw,31px);font-weight:600;margin:4px 0 0;overflow-wrap:anywhere}
dl div:first-child dd{color:#79e6c8}
article{background:#fff;border:1px solid #d9e1df;border-radius:12px;padding:clamp(14px,3vw,28px)}
.plot{display:grid;grid-template-columns:auto minmax(0,1fr);gap:10px;height:clamp(190px,30vw,270px);margin:8px 0}
.scale{display:flex;flex-direction:column;justify-content:space-between;align-items:end;align-self:center;height:78.52%;line-height:0;font-size:12px}
svg{width:100%;height:100%;display:block}
details{margin-top:18px;border-block:1px solid #cbd8d5;padding:12px 0}
summary{cursor:pointer;font-weight:650}
table{width:100%;border-collapse:collapse}
td,th{padding:5px 0;text-align:start;border-bottom:1px solid #e0e7e5}
td:last-child,th:last-child{text-align:end}
footer{font-size:14px;margin-top:18px}
@media(max-width:580px){dl{grid-template-columns:repeat(2,minmax(0,1fr))}body{font-size:14px}}
@media print{body{background:white}main{padding:0}dl div{background:white;border:1px solid #ccc}dl dd,dl div:first-child dd,dt{color:#132933}article{break-inside:avoid}}
"""


def html(preview):
    public = clean(preview)
    s = public["metrics"]
    curve = public["curve"]
    benchmark = escape(INDICES[public["benchmark_code"]])
    sharpe = "—" if s["sharpe"] is None else f"{s['sharpe']:.2f}"
    entries = [
        ("累计净收益", f"{s['return']:+.2%}"),
        ("基准同期收益", f"{s['benchmark']:+.2%}"),
        ("收益差", f"{s['excess'] * 100:+.2f} 个百分点"),
        ("最大回撤", f"{s['max_drawdown']:.2%}"),
        ("盈利日占比", f"{s['win_rate']:.2%}"),
        ("年化夏普比率", sharpe),
    ]
    metrics = "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in entries)
    positions = sorted({i * (len(curve) - 1) // 4 for i in range(5)})
    rows = "".join(f"<tr><td>{curve[i][0]}</td><td>{curve[i][1]:+.2%}</td></tr>" for i in positions)
    values = [0.0, *(point[1] for point in curve)]
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>QuantMiner · 历史模拟表现</title><style>{_STYLE}</style></head>
<body><main>
<header><span>QUANTMINER</span><small>量化研究 · 离线报告</small></header>
<h1>历史模拟表现</h1>
<p class="scope"><span>{s["start"]} 至 {s["end"]}</span>
<span>{s["days"]} 个交易日</span><span>基准为{benchmark}价格指数</span></p>
<dl>{metrics}</dl>
<article>
<div class="between"><h2>累计净收益率</h2><small>虚线表示期初零收益</small></div>
{_plot(curve)}
<div class="between"><small>期初</small><small>范围 {min(values):.2%} 至 {max(values):.2%}</small><small>{s["end"]}</small></div>
<details><summary>查看抽样观测值</summary>
<table><thead><tr><th>交易日</th><th>累计净收益率</th></tr></thead><tbody>{rows}</tbody></table></details>
</article>
<details><summary>如何核对这份回测</summary>
<p>曲线从期初零收益起算，此后每个点对应一个交易日。累计净收益率以期初资金为基数，已计入回测设定的费用和滑点。收益差按净收益率减去同期基准收益率计算。各项分别四舍五入，显示值相减可能有尾差。</p>
<p>最大回撤按净值相对历史峰值的最大跌幅计算，期初净值计入峰值。盈利日占比按净损益为正的交易日数除以总交易日数计算，忽略浮点舍入误差。</p>
<p>夏普比率按日收益均值除以样本标准差，再乘以 242 的平方根计算。标准差接近零或样本不足时显示横线。</p>
</details>
<footer>{escape(public["notice"])} 结果不构成投资建议。</footer>
</main></body></html>"""
