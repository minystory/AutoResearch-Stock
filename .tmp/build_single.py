import re
from pathlib import Path

base = Path("docs/consulting/visuals")
src = (base / "_report_template.html").read_text(encoding="utf-8")
for token, name in [
    ("{{SVG01}}", "01_workflow_overview.html"),
    ("{{SVG02}}", "02_validation_gates.html"),
    ("{{SVG03}}", "03_live_daily_timeline.html"),
]:
    doc = (base / name).read_text(encoding="utf-8")
    m = re.search(r"<svg.*?</svg>", doc, re.S)
    assert m, name
    src = src.replace(token, m.group(0))
assert "{{SVG" not in src
assert "data:image/png" not in src
assert "<img" not in src.lower()
out = src
for fname in ["report_2.html", "report.html"]:
    (base / fname).write_text(out, encoding="utf-8")
print("bytes:", len(out.encode("utf-8")))
print("stage rows:", out.count('class="stage"'))
print("svg count:", out.count("<svg"))
print("stage letters ok:", [m.group(1) for m in re.finditer(r'class="L">([A-Z])<', out)] == [chr(c) for c in range(65, 91)])
print("ends html:", out.rstrip().endswith("</html>"))
print("tentative phrase left:", "정비 시점 실측 확인" in out)
print("n_trials=39:", "n_trials=39" in out or "n_trials = 39" in out)
