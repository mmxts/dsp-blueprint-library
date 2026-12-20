import json, sys, collections
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")

path = Path(__file__).resolve().parent.parent / "data" / "index.json"
d = json.load(open(path, encoding="utf-8"))
items = d["items"]
print("总数:", len(items))
print("头部版本:", dict(collections.Counter(i["header_version"] for i in items)))
au = collections.Counter((i["author"] or "").strip() or "佚名" for i in items)
print("不同署名:", len(au))
print("署名分布 top15:")
for k, v in au.most_common(15):
    print(f"  {k:24s} {v}")
print("带作者的图:", sum(1 for i in items if (i["author"] or "").strip()), "/", len(items))
lv = collections.Counter((i["game_version"] or "")[:7] for i in items)
print("游戏版本(前7位) top8:", dict(lv.most_common(8)))
