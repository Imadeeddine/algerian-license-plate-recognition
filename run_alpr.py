import sys
import glob
import os
from alpr_system import ALPRSystem

def main():
    system = ALPRSystem(model_path="models/best.pt", conf_thresh=0.4)

    # إذا لم يُمرر مسار، نختبر أول 5 صور من مجلد test
    if len(sys.argv) > 1:
        target = sys.argv[1]
        if os.path.isdir(target):
            images = sorted(glob.glob(os.path.join(target, "*.*")))[:10]
        else:
            images = [target]
    else:
        images = sorted(glob.glob(os.path.join("algerian_dataset", "images", "test", "*.*")))[:5]

    if not images:
        print("❌ لم يتم العثور على صور للاختبار.")
        return

    print(f"\n🚀 اختبار النظام على {len(images)} صورة...\n" + "=" * 60)

    for img_path in images:
        print(f"\n📷 الصورة: {os.path.basename(img_path)}")
        res = system.process_image(img_path, output_dir="outputs")

        if not res["success"]:
            print(f"   ⚠️ {res['message']}")
            continue

        for i, plate in enumerate(res["plates"], 1):
            p = plate["parsed_plate"]
            auth = plate["authorization"]
            print(f"   ── لوحة #{i} (ثقة الكشف: {plate['confidence']:.2%}) ──")
            print(f"      النص الخام (OCR) : {p['raw_text']}")
            print(f"      الرقم المنسّق    : {p['formatted_plate']}")
            print(f"      الولاية          : {p['wilaya_code']} - {p['wilaya_name']}")
            print(f"      سنة الترقيم      : {p['registration_year']}")
            print(f"      صنف المركبة      : {p['vehicle_type']}")
            print(f"      حالة الصلاحية    : {auth['status']} — {auth['message']}")
            if auth["vehicle"]:
                v = auth["vehicle"]
                print(f"      المالك           : {v['owner_name']} ({v['owner_role']} - {v['department']})")
            print(f"      اللوحة المقصوصة  : {plate['crop_saved_at']}")

    print("\n" + "=" * 60)
    print("📁 تم حفظ النتائج والصور المقصوصة في مجلد: outputs/")
    print("📄 تم تحديث سجل الدخول في: data/database.json")

if __name__ == "__main__":
    main()
