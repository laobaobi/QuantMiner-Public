"""Static, network-free rendering for the synthetic example only."""

from __future__ import annotations

import math
from html import escape

NAMES = {"equal": "三池等权", "tilted": "50 / 30 / 20"}
COLORS = {"equal": "#007968", "tilted": "#4859bd"}


def chart(reports):
    points = {name: [r["cumulative"] for r in a.daily] for name, a in reports.items()}
    values = [y for line in points.values() for y in line] + [0]
    lo, hi = math.floor(min(values) / 500) * 500, math.ceil(max(values) / 500) * 500
    if lo == hi:
        hi = lo + 500
    width, height = 920, 390
    x0, y0, w, h = 83, 104, 790, 220
    steps = len(points["equal"])
    y = lambda v: y0 + h * (hi - v) / (hi - lo)
    x = lambda i: x0 + w * i / max(1, steps - 1)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        'role="img" aria-label="合成行情累计净损益对照，非真实投资表现">',
        "<title>QuantMiner · 合成行情 · 累计净损益对照</title>",
        '<rect width="920" height="390" rx="14" fill="#f7f9fc"/>',
        '<g fill="#233651" font-family="system-ui,Microsoft YaHei,sans-serif" font-size="14">',
        '<text x="34" y="40" font-size="21" font-weight="700">累计净损益</text>',
        '<text x="34" y="68" fill="#536981">合成行情 · 仅供流程验证 · 单位为模拟元</text>',
    ]
    for i in range(6):
        value = lo + (hi - lo) * i / 5
        yy = y(value)
        parts.extend(
            [
                f'<path d="M{x0} {yy:.1f}h{w}" stroke="#d9e1eb"/>',
                f'<text x="69" y="{yy + 5:.1f}" text-anchor="end" fill="#536981">{value:,.0f}</text>',
            ]
        )
    for i in [0, *range(14, steps, 15)]:
        parts.append(
            f'<text x="{x(i):.1f}" y="352" fill="#536981" text-anchor="middle">{i + 1}</text>'
        )
    parts.append('<text x="875" y="378" text-anchor="end" fill="#536981">模拟交易日</text>')
    for j, (key, name) in enumerate(NAMES.items()):
        line, color = points[key], COLORS[key]
        curve = " ".join(f"{x(i):.2f},{y(v):.2f}" for i, v in enumerate(line))
        dash = ' stroke-dasharray="6 4"' if j else ""
        legend = 514 + 193 * j
        parts += [
            f'<path d="M{legend} 37h26" stroke="{color}" stroke-width="3"{dash}/>',
            f'<text x="{legend + 34}" y="42">{escape(name)}</text>',
            f'<text x="{legend}" y="72" font-size="23" font-weight="650" fill="{color}">{line[-1]:+,.2f}</text>',
            f'<polyline points="{curve}" fill="none" stroke="{color}" stroke-width="2.9" '
            f'stroke-linejoin="round" stroke-linecap="round"{dash}/>',
        ]
    return "\n".join(parts + ["</g>", "</svg>"]) + "\n"


def render(reports, selections):
    rows = []
    for key, a in reports.items():
        rows.append(
            f"<tr><td>{escape(NAMES[key])}</td><td>{len(a.fills)}</td>"
            f"<td>{sum(r['fees'] for r in a.daily):,.2f}</td>"
            f"<td>{min(r['drawdown'] for r in a.daily):.2%}</td>"
            f"<td>{a.daily[-1]['cumulative']:+,.2f}</td></tr>"
        )
    signal_rows = "".join(
        "<tr><td>"
        + str(day)
        + "</td>"
        + "".join(f"<td>{escape(chosen[p])}</td>" for p in ("equity", "bond", "gold"))
        + "</tr>"
        for day, chosen in selections
    )
    return (
        """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>QuantMiner · 合成数据实验</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<style>
body{font:16px/1.6 system-ui,sans-serif;background:#fff;color:#193047;max-width:950px;margin:3rem auto;padding:0 4%}
h1{font-size:clamp(1.5rem,3vw,2.3rem);margin:.6rem 0}h2{font-size:1.16rem;margin-top:2rem}
p{color:#516673}small{letter-spacing:.12em;color:#007968}svg{width:100%;height:auto}div{overflow:auto}
table{width:100%;border-spacing:0;white-space:nowrap;font-variant-numeric:tabular-nums}
td,th{padding:10px;border-bottom:1px solid #e5eaf0;text-align:right}th:first-child,td:first-child{text-align:left}
th{background:#f7f9fc;font-size:.9rem}
</style><main><small>QUANTMINER  /  OFFLINE DEMO</small>
<h1>同样的选券，不同的配置</h1><p>6 只虚构基金，股、债、金各选 1 只。
使用最近 10 日动量，每 5 个模拟交易日调仓。收盘生成信号，下一期按开盘价加滑点撮合。</p>"""
        + chart(reports)
        + """
<h2>费用与回撤</h2>
<div><table><thead><tr><th>配置</th><th>成交笔数</th><th>费用</th><th>最大回撤</th><th>累计净损益</th></tr></thead>
<tbody>"""
        + "".join(rows)
        + """</tbody></table></div>
<p>初始模拟资金为 100,000 元。两组使用相同的费用参数。滑点反映在成交价中，不重复计入费用。</p>
<h2>两组共享的选券结果</h2><div><table><thead><tr><th>信号日期</th>
<th>股票池</th><th>债券池</th><th>黄金池</th></tr></thead><tbody>"""
        + signal_rows
        + """</tbody></table></div>
<p>仅供代码和账本校验。日期按工作日生成，未使用交易所日历、真实行情或账户。</p></main></html>"""
    )
