import os
import cv2
import numpy as np
from ultralytics import YOLO
import easyocr

from plate_parser import parse_algerian_plate, clean_ocr_text
from db_manager import check_authorization, log_access_event

class ALPRSystem:
    def __init__(self, model_path="models/best.pt", conf_thresh=0.4):
        print("⏳ جاري تحميل نموذج YOLOv8n لكشف اللوحات...")
        self.detector = YOLO(model_path)
        self.conf_thresh = conf_thresh
        
        print("⏳ جاري تهيئة قارئ النصوص EasyOCR (الأرقام والرموز)...")
        # نستخدم الإنجليزية لأن أرقام لوحات الترقيم الجزائرية تكتب بالأرقام اللاتينية 0-9
        self.reader = easyocr.Reader(['en'], gpu=False)
        print("✅ تم تجهيز النظام بنجاح!")

    def preprocess_crop(self, crop):
        """تحسين جودة صورة اللوحة المقصوصة قبل الـ OCR"""
        # تحويل لتدرج رمادي
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        
        # زيادة الحجم قليلاً إذا كانت صغيرة جداً
        h, w = gray.shape
        if h < 60 or w < 180:
            scale = max(60 / h, 180 / w)
            gray = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
            
        # تحسين التباين باستخدام CLAHE
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)
        
        # ثنائية خفيفة (Otsu Thresholding)
        _, thresh = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        
        return enhanced, thresh

    def read_plate_text(self, crop):
        """قراءة النص من اللوحة المقصوصة مع التحقق من صحة البنية الجزائرية"""
        enhanced, thresh = self.preprocess_crop(crop)

        candidates = []
        for img_variant in (enhanced, thresh):
            results = self.reader.readtext(img_variant, allowlist='0123456789- ')
            if results:
                results.sort(key=lambda x: x[0][0][0])
                txt = " ".join([res[1] for res in results])
                candidates.append(txt)

        if not candidates:
            return ""

        # تفضيل القراءة التي تطابق بنية اللوحة الجزائرية (ولاية 01-58 و 9-11 رقماً)
        for txt in candidates:
            if parse_algerian_plate(txt).get("is_valid"):
                return txt

        return candidates[0]

    def process_image(self, image_path, output_dir="outputs"):
        """معالجة صورة كاملة: كشف -> قص -> OCR -> تحليل -> تحقق وقاعدة بيانات"""
        os.makedirs(output_dir, exist_ok=True)
        img = cv2.imread(image_path)
        if img is None:
            raise ValueError(f"تعذر فتح الصورة: {image_path}")

        orig_img = img.copy()
        h_orig, w_orig = img.shape[:2]

        # 1. كشف اللوحة
        results = self.detector(img, conf=self.conf_thresh, verbose=False)[0]
        boxes = results.boxes

        if len(boxes) == 0:
            return {
                "success": False,
                "message": "لم يتم العثور على لوحة ترقيم في الصورة.",
                "plates": []
            }

        detected_plates = []
        base_name = os.path.splitext(os.path.basename(image_path))[0]

        for idx, box in enumerate(boxes):
            x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
            conf = float(box.conf[0])

            # إضافة هامش أمان صغير (padding) للقص
            pad_x = int((x2 - x1) * 0.05)
            pad_y = int((y2 - y1) * 0.05)
            crop_x1 = max(0, x1 - pad_x)
            crop_y1 = max(0, y1 - pad_y)
            crop_x2 = min(w_orig, x2 + pad_x)
            crop_y2 = min(h_orig, y2 + pad_y)

            # 2. قص اللوحة
            plate_crop = orig_img[crop_y1:crop_y2, crop_x1:crop_x2]
            crop_filename = f"{base_name}_plate_{idx+1}.jpg"
            crop_path = os.path.join(output_dir, crop_filename)
            cv2.imwrite(crop_path, plate_crop)

            # 3. قراءة النص (OCR)
            raw_text = self.read_plate_text(plate_crop)

            # 4. تحليل الخصائص والدلالات (الولاية، السنة، الصنف)
            parsed_info = parse_algerian_plate(raw_text)

            # 5. مطابقة مع قاعدة بيانات JSON وتوثيق الحدث
            auth_result = check_authorization(parsed_info["formatted_plate"])
            log_entry = log_access_event(parsed_info, auth_result, image_source=image_path)

            # رسم المربع والبيانات على الصورة
            color = (0, 200, 0) if auth_result["status"] == "AUTHORIZED" else (0, 0, 220)
            cv2.rectangle(img, (x1, y1), (x2, y2), color, 3)
            label = f"{parsed_info['formatted_plate']} ({auth_result['status']})"
            cv2.putText(img, label, (x1, max(25, y1 - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)

            detected_plates.append({
                "confidence": conf,
                "bbox": [x1, y1, x2, y2],
                "crop_saved_at": crop_path,
                "parsed_plate": parsed_info,
                "authorization": auth_result,
                "access_log": log_entry
            })

        # حفظ الصورة مع التأشير
        annotated_path = os.path.join(output_dir, f"{base_name}_annotated.jpg")
        cv2.imwrite(annotated_path, img)

        return {
            "success": True,
            "annotated_image": annotated_path,
            "plates": detected_plates
        }
