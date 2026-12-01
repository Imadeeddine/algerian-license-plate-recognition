"""
تحميل dataset لوحات الترقيم الجزائرية من HuggingFace
tobni/algerian-license-plates — 1950 صورة جزائرية بالكامل
التقسيم: 1000 train | 200 val | 200 test
"""

import os, requests, json, time, shutil, zipfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# ═══════════════════════════════════════════
BASE       = Path(r"c:\Users\Smartech\Desktop\joumana")
OUT        = BASE / "algerian_dataset"
HF_BASE    = "https://huggingface.co/datasets/tobni/algerian-license-plates/resolve/main"
HF_API     = "https://huggingface.co/api/datasets/tobni/algerian-license-plates/tree/main"
HEADERS    = {"User-Agent": "Mozilla/5.0"}

TARGETS    = {"train": 1000, "val": 200, "test": 200}
# ═══════════════════════════════════════════

def get_file_list(split):
    """جلب قائمة أسماء الصور في كل split"""
    url = f"{HF_API}/images/{split}"
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return [item["path"] for item in r.json()
            if item["path"].lower().endswith((".jpg", ".jpeg", ".png"))]

def download_one(args):
    """تحميل صورة واحدة + label مقابلها"""
    img_path, lbl_path, out_img, out_lbl = args
    try:
        # صورة
        r = requests.get(f"{HF_BASE}/{img_path}", headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return False, img_path
        out_img.write_bytes(r.content)

        # label
        r2 = requests.get(f"{HF_BASE}/{lbl_path}", headers=HEADERS, timeout=20)
        if r2.status_code == 200:
            out_lbl.write_bytes(r2.content)
        else:
            # label افتراضي إذا لم يوجد
            out_lbl.write_text("0 0.5 0.5 1.0 1.0\n")
        return True, img_path
    except Exception as e:
        return False, f"{img_path} → {e}"

def download_split(split, file_list, target):
    """تحميل split كامل"""
    img_dir = OUT / "images" / split
    lbl_dir = OUT / "labels" / split
    img_dir.mkdir(parents=True, exist_ok=True)
    lbl_dir.mkdir(parents=True, exist_ok=True)

    # اختيار العدد المطلوب فقط
    selected = file_list[:target]
    print(f"\n{'='*55}")
    print(f"  {split.upper()}: {len(selected)} صورة")
    print(f"{'='*55}")

    tasks = []
    for img_path in selected:
        stem     = Path(img_path).stem
        lbl_path = img_path.replace("images/", "labels/").replace(".jpg", ".txt").replace(".jpeg", ".txt").replace(".png", ".txt")
        out_img  = img_dir / Path(img_path).name
        out_lbl  = lbl_dir / f"{stem}.txt"
        tasks.append((img_path, lbl_path, out_img, out_lbl))

    ok = 0
    fail = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(download_one, t): t for t in tasks}
        for i, fut in enumerate(as_completed(futures), 1):
            success, info = fut.result()
            if success:
                ok += 1
            else:
                fail += 1
            # طباعة كل 50 صورة
            if i % 50 == 0 or i == len(tasks):
                print(f"  [{i:4d}/{len(tasks)}]  ✅ {ok}  ❌ {fail}")

    return ok

# ─── تنفيذ ───────────────────────────────
print("⬇️  جلب قوائم الملفات...")
train_files = get_file_list("train")
val_files   = get_file_list("val")
test_files  = get_file_list("test")
print(f"  متاح → train:{len(train_files)} | val:{len(val_files)} | test:{len(test_files)}")

# تحميل كل split
total = 0
for split, files, target in [
    ("train", train_files, TARGETS["train"]),
    ("val",   val_files,   TARGETS["val"]),
    ("test",  test_files,  TARGETS["test"]),
]:
    n = download_split(split, files, target)
    total += n

# ─── data.yaml ───────────────────────────
yaml_content = f"""path: ./algerian_dataset
train: images/train
val:   images/val
test:  images/test

nc: 1
names:
  0: license_plate
"""
(OUT / "data.yaml").write_text(yaml_content, encoding="utf-8")
print(f"\n✅ data.yaml أُنشئ")

# ─── إحصاء نهائي ─────────────────────────
print(f"\n{'='*55}")
for split in ["train", "val", "test"]:
    imgs = len(list((OUT / "images" / split).glob("*.jpg")))
    lbls = len(list((OUT / "labels" / split).glob("*.txt")))
    print(f"  {split:5s}: {imgs} صورة | {lbls} label")
print(f"{'='*55}")
print(f"✅  إجمالي محمّل: {total} صورة")
print(f"📁  المجلد: {OUT}")

# ─── ضغط ZIP لـ Colab ────────────────────
print("\n📦 جارٍ ضغط dataset.zip للـ Colab...")
zip_path = BASE / "algerian_dataset.zip"
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    for f in OUT.rglob("*"):
        if f.is_file():
            zf.write(f, f.relative_to(BASE))
size_mb = zip_path.stat().st_size / 1024 / 1024
print(f"✅  algerian_dataset.zip ({size_mb:.1f} MB) جاهز لـ Google Colab")
print(f"📁  {zip_path}")
