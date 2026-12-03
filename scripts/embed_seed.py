#!/usr/bin/env python3
"""data.json 을 index.html 의 <script id="seed"> 블록에 심는다.

페이지를 파일로 열거나 서버가 잠깐 죽었을 때도 마지막 데이터로 동작하게 한다.
"""
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = os.path.join(ROOT, "index.html")
DATA = os.path.join(ROOT, "data.json")

with open(DATA, encoding="utf-8") as f:
    payload = f.read().strip()

with open(HTML, encoding="utf-8") as f:
    html = f.read()

new, n = re.subn(
    r'<script id="seed" type="application/json">.*?</script>',
    '<script id="seed" type="application/json">' + payload.replace("</", "<\\/") + "</script>",
    html,
    count=1,
    flags=re.S,
)
if n != 1:
    raise SystemExit("seed 블록을 찾지 못했습니다")
with open(HTML, "w", encoding="utf-8") as f:
    f.write(new)
print(f"seed 주입 완료 ({len(payload)} bytes)")
