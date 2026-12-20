import sys, os, glob, json, collections, random
from pathlib import Path
PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
from dspbp.codec import Blueprint

ROOT = r"H:\DSP BP\Dyson Sphere Program\Blueprint"
BELT = {2001, 2002, 2003}
SORTER = {2011, 2012, 2013}
POWER = {2201, 2202, 2212, 2203, 2204, 2205, 2206, 2207, 2211, 2208, 2210, 2209}

files = [f for f in glob.glob(os.path.join(ROOT, "**", "*.txt"), recursive=True)]

def ok(f):
    try:
        with open(f, encoding="utf-8", errors="ignore") as fh:
            return fh.read(10).startswith("BLUEPRINT:")
    except OSError:
        return False

files = [f for f in files if ok(f)]
random.seed(42)
# 分层抽样：按大小分 5 档，每档 40 个
files.sort(key=os.path.getsize)
buckets = [files[i::5] for i in range(5)]
sample = []
for b in buckets:
    sample += random.sample(b, min(40, len(b)))
print("总蓝图", len(files), "抽样", len(sample), flush=True)

rows = []
for i, f in enumerate(sample):
    try:
        bp = Blueprint.read_file(f, verify=False)
    except Exception as e:
        continue
    bs = bp.buildings
    if len(bs) < 20:
        continue
    xs = [b.x for b in bs]; ys = [b.y for b in bs]; zs = [b.z for b in bs]
    w = max(xs) - min(xs) + 1
    h = max(ys) - min(ys) + 1
    area = w * h
    nb = sum(1 for b in bs if b.item_id in BELT)
    ns = sum(1 for b in bs if b.item_id in SORTER)
    npw = sum(1 for b in bs if b.item_id in POWER)
    layers = len({round(z, 2) for z in zs})
    # 机器 = 非带非爪非电
    nm = len(bs) - nb - ns - npw
    # 有效连接率：有输出或输入的建筑占比
    linked = sum(1 for b in bs if b.output_object_index != 0xFFFFFFFF or b.input_object_index != 0xFFFFFFFF)
    rows.append({
        "name": os.path.basename(f),
        "path": f.replace(ROOT, ""),
        "n": len(bs), "w": round(w, 1), "h": round(h, 1), "area": round(area),
        "dens": round(len(bs) / area, 3),
        "belt": round(nb / len(bs), 3), "sorter": round(ns / len(bs), 3),
        "power": round(npw / len(bs), 3), "machine": round(nm / len(bs), 3),
        "layers": layers, "linked": round(linked / len(bs), 3),
        "ver": bp.game_version,
    })
    if (i + 1) % 20 == 0:
        print("已处理", i + 1, flush=True)

out = str(PROJECT / "data" / "metrics_sample.json")
os.makedirs(os.path.dirname(out), exist_ok=True)
json.dump(rows, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("写出", out, len(rows), flush=True)

rows_big = [r for r in rows if r["n"] >= 500]
rows_big.sort(key=lambda r: -r["dens"])
print("\n=== 大蓝图密度 top20 ===")
for r in rows_big[:20]:
    print(f"{r['dens']:.3f} n={r['n']:6d} {r['w']:6.0f}x{r['h']:5.0f} L{r['layers']:3d} "
          f"带{r['belt']:.2f} 爪{r['sorter']:.2f} 机{r['machine']:.2f} 连{r['linked']:.2f}  {r['name'][:36]}")
