"""docs/data/*.json 을 index.html 의 <script id="demo"> 에 넣어 파일 하나로 열리는 데모를 만든다.
python tools/embed_demo.py [출력경로]   (기본: docs/demo.html)"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
blob = {"latest": json.loads((ROOT / "docs/data/latest.json").read_text(encoding="utf-8")),
        "evolution": json.loads((ROOT / "docs/data/evolution.json").read_text(encoding="utf-8")),
        "hyean": json.loads((ROOT / "docs/data/hyean.json").read_text(encoding="utf-8")) if (ROOT / "docs/data/hyean.json").exists() else None}
txt = json.dumps(blob, ensure_ascii=False).replace("</", "<\\/")
out = re.sub(r'<script id="demo-data" type="application/json">.*?</script>',
             lambda m: f'<script id="demo-data" type="application/json">{txt}</script>', html, flags=re.S)
dst = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "demo.html"
dst.write_text(out, encoding="utf-8")
print(dst, len(out) // 1024, "KB")
