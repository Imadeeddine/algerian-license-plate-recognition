# قاموس الولايات الـ 58 في الجزائر
WILAYAS = {
    "01": "أدرار", "02": "الشلف", "03": "الأغواط", "04": "أم البواقي", "05": "باتنة",
    "06": "بجاية", "07": "بسكرة", "08": "بشار", "09": "البليدة", "10": "البويرة",
    "11": "تمنراست", "12": "تبسة", "13": "تلمسان", "14": "تيارت", "15": "تيزي وزو",
    "16": "الجزائر", "17": "الجلفة", "18": "جيجل", "19": "سطيف", "20": "سعيدة",
    "21": "سكيكدة", "22": "سيدي بلعباس", "23": "عنابة", "24": "قالمة", "25": "قسنطينة",
    "26": "المدية", "27": "مستغانم", "28": "المسيلة", "29": "معسكر", "30": "ورقلة",
    "31": "وهران", "32": "البيض", "33": "إليزي", "34": "برج بوعريريج", "35": "بومرداس",
    "36": "الطارف", "37": "تندوف", "38": "تسمسيلت", "39": "الوادي", "40": "خنشلة",
    "41": "سوق أهراس", "42": "تيبازة", "43": "ميلة", "44": "عين الدفلى", "45": "النعامة",
    "46": "عين تموشنت", "47": "غرداية", "48": "غليزان", "49": "تيميمون", "50": "برج باجي مختار",
    "51": "أولاد جلال", "52": "بني عباس", "53": "عين صالح", "54": "عين قزام", "55": "تقرت",
    "56": "جانت", "57": "المغير", "58": "المنيعة"
}

VEHICLE_TYPES = {
    "1": "مركبة سياحية (سيارة خاصة)",
    "2": "شاحنة",
    "3": "شاحنة صغيرة (Van / Utility)",
    "4": "حافلة",
    "5": "جرار طريقي",
    "6": "جرار فلاحي",
    "7": "مركبة خاصة",
    "8": "مقطورة",
    "9": "دراجة نارية"
}

def clean_ocr_text(raw_text: str) -> str:
    """تنظيف النص من الحروف الغريبة والإبقاء على الأرقام فقط"""
    # تصحيح الأخطاء الشائعة في التعرف البصري على الأرقام
    replacements = {
        'O': '0', 'o': '0', 'D': '0', 'Q': '0',
        'I': '1', 'l': '1', '|': '1', '!': '1', 'i': '1',
        'Z': '2', 'z': '2',
        'B': '8', 'S': '5', 's': '5', 'A': '4'
    }
    cleaned = []
    for char in raw_text:
        c = replacements.get(char, char)
        if c.isdigit() or c.isspace():
            cleaned.append(c)
    
    # تجميع المسافات
    result = "".join(cleaned).strip()
    return " ".join(result.split())

def parse_algerian_plate(text: str):
    """
    تحليل بنية لوحة الترقيم الجزائرية:
    الهيكل القياسي: [Registration_Number] [Type + Year] [Wilaya]
    مثال: 03306 112 16
    - 03306: الرقم التسلسلي للمركبة
    - 112: 1 = سياحية، 12 = سنة 2012
    - 16: ولاية الجزائر
    """
    cleaned = clean_ocr_text(text)
    parts = cleaned.split()
    
    # إذا كانت أرقاماً متصلة بدون مسافات، نحاول تقسيمها بحسب أطوال المقاطع المعتادة
    digits_only = "".join(cleaned.split())
    
    registration_num = None
    middle_code = None
    wilaya_code = None
    
    if len(parts) == 3:
        registration_num, middle_code, wilaya_code = parts[0], parts[1], parts[2]
    elif len(parts) >= 2 and len(parts[-1]) in [1, 2]:
        wilaya_code = parts[-1].zfill(2)
        if len(parts) == 2 and len(parts[0]) >= 4:
            # نحاول شطر الجزء الأول إلى رقم ورقم متوسط
            registration_num = parts[0][:-3] if len(parts[0]) > 3 else parts[0]
            middle_code = parts[0][-3:] if len(parts[0]) > 3 else ""
    elif len(digits_only) >= 7:
        # افتراض: آخر خانتين هما الولاية، والتي قبلها (3 خانات) هي الصنف والسنة
        wilaya_code = digits_only[-2:]
        middle_code = digits_only[-5:-2]
        registration_num = digits_only[:-5]
    else:
        wilaya_code = digits_only[-2:] if len(digits_only) >= 2 else digits_only
        registration_num = digits_only
        middle_code = ""

    # تنسيق رمز الولاية
    wilaya_name = "غير معروفة"
    if wilaya_code:
        wilaya_code = wilaya_code.zfill(2)
        wilaya_name = WILAYAS.get(wilaya_code, "غير معروفة")

    # تحليل الصنف وسنة الإصدار
    v_type = "غير محدد"
    reg_year = "غير محدد"
    if middle_code and len(middle_code) >= 3:
        type_digit = middle_code[0]
        year_digits = middle_code[1:3]
        v_type = VEHICLE_TYPES.get(type_digit, f"صنف ({type_digit})")
        
        # تحويل سنتين إلى سنة كاملة (مثال: 12 -> 2012، 98 -> 1998)
        if year_digits.isdigit():
            y_val = int(year_digits)
            reg_year = f"20{year_digits}" if y_val <= 30 else f"19{year_digits}"

    standard_formatted = f"{registration_num or ''} {middle_code or ''} {wilaya_code or ''}".strip()
    is_valid = (
        bool(registration_num)
        and 4 <= len(registration_num) <= 6
        and bool(middle_code)
        and len(middle_code) == 3
        and wilaya_code in WILAYAS
    )

    return {
        "raw_text": text,
        "clean_text": cleaned,
        "formatted_plate": standard_formatted,
        "registration_number": registration_num,
        "middle_code": middle_code,
        "wilaya_code": wilaya_code,
        "wilaya_name": wilaya_name,
        "vehicle_type": v_type,
        "registration_year": reg_year,
        "is_valid": is_valid,
    }
