"""Render reviewed robot-specific knowledge; never publish raw chats/credentials."""
from pathlib import Path
from html import escape
import json

ROOT = Path(__file__).resolve().parents[1]
entries = json.loads((ROOT/'web/guide/robot-basics.json').read_text())
for en in (False, True):
    title = 'MiniPi robot basics' if en else '这台 MiniPi 的基础知识'
    intro = ('Based on this project’s inspected Pi Plus 22-joint configuration. Historical evidence is not live telemetry; verify other robots separately.' if en else
             '依据本项目已核对的 Pi Plus 22 关节配置、实机记录和项目讲解整理。历史记录不代表实时状态，其他机器人需分别核对。')
    cards, menu = [], []
    for item in entries:
        heading = item['title_en' if en else 'title']
        body = item['text_en' if en else 'text']
        menu.append(f'<li><a href="#{item["id"]}">{escape(heading)}</a></li>')
        note = ('Reviewed: '+item['reviewed'] if en else item['level']+' · 核对日期：'+item['reviewed'])
        evidence = ' / '.join(item['evidence'])
        cards.append(f'<section id="{item["id"]}"><h2>{escape(heading)}</h2><p class="note">{escape(note)}</p><p>{escape(body)}</p><details><summary>{"Evidence" if en else "核对依据"}</summary><p>{escape(evidence)}</p></details></section>')
    html = f'''<!doctype html><html lang="{'en' if en else 'zh-CN'}"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title><style>
body{{font:18px/1.9 system-ui,sans-serif;color:#173848;background:#f4f7fa;margin:0}}main{{max-width:960px;margin:32px auto;padding:24px}}section,nav{{background:white;border:1px solid #dce7ec;border-radius:14px;padding:22px;margin:20px 0}}h1{{font-size:1.8em}}h2{{font-size:1.2em}}p{{white-space:pre-wrap}}a{{color:#167d78}}.note,details{{font-size:.85em;color:#59717f}}section{{scroll-margin:20px}}@media(max-width:600px){{main{{padding:14px;margin:0}}}}
</style><main><a href="/">← Pi Control</a><h1>{title}</h1><p>{intro}</p><nav><ol>{''.join(menu)}</ol></nav>{''.join(cards)}</main></html>'''
    (ROOT/('web/guide/robot-basics'+('.en' if en else '')+'.html')).write_text(html,encoding='utf-8')
