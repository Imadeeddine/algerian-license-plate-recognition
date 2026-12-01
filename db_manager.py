import os
import json
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "data", "database.json")

def load_db():
    if not os.path.exists(DB_PATH):
        initial_data = {"authorized_vehicles": [], "access_logs": []}
        save_db(initial_data)
        return initial_data
    with open(DB_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

def save_db(data):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with open(DB_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def normalize_plate(plate_str: str) -> str:
    """توحيد تنسيق رقم اللوحة للمقارنة (حذف المسافات)"""
    return "".join(plate_str.split())

def check_authorization(plate_number: str):
    """
    التحقق من رقم اللوحة في قاعدة بيانات JSON:
    - إرجاع حالة الترخيص (مسموح / مرفوض / غير مسجل)
    - إرجاع بيانات المالك
    """
    db = load_db()
    norm_query = normalize_plate(plate_number)
    
    for v in db.get("authorized_vehicles", []):
        if normalize_plate(v.get("plate_number", "")) == norm_query:
            if v.get("is_active", True):
                return {
                    "status": "AUTHORIZED",
                    "message": "مركبة مصرح لها بالدخول",
                    "vehicle": v
                }
            else:
                return {
                    "status": "BLOCKED",
                    "message": "المركبة مسجلة ولكنها موقفة/معطلة الصلاحية",
                    "vehicle": v
                }
                
    return {
        "status": "UNAUTHORIZED",
        "message": "مركبة غير مسجلة في قاعدة البيانات",
        "vehicle": None
    }

def log_access_event(plate_info: dict, auth_result: dict, image_source: str = None):
    """توثيق حركة المرور في access_logs داخل JSON"""
    db = load_db()
    log_entry = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "raw_text": plate_info.get("raw_text"),
        "formatted_plate": plate_info.get("formatted_plate"),
        "wilaya": f"{plate_info.get('wilaya_code')} - {plate_info.get('wilaya_name')}",
        "vehicle_type": plate_info.get("vehicle_type"),
        "year": plate_info.get("registration_year"),
        "auth_status": auth_result.get("status"),
        "auth_message": auth_result.get("message"),
        "owner_name": auth_result.get("vehicle", {}).get("owner_name") if auth_result.get("vehicle") else None,
        "image_file": os.path.basename(image_source) if image_source else None
    }
    
    if "access_logs" not in db:
        db["access_logs"] = []
    db["access_logs"].append(log_entry)
    save_db(db)
    return log_entry

def add_authorized_vehicle(plate_number: str, owner_name: str, owner_role: str = "", department: str = "", car_model: str = "", is_active: bool = True):
    """إضافة أو تحديث مركبة في قائمة المركبات المصرح لها"""
    db = load_db()
    norm = normalize_plate(plate_number)
    vehicles = db.setdefault("authorized_vehicles", [])
    for v in vehicles:
        if normalize_plate(v.get("plate_number", "")) == norm:
            v.update({
                "plate_number": plate_number.strip(),
                "owner_name": owner_name.strip(),
                "owner_role": owner_role.strip(),
                "department": department.strip(),
                "car_model": car_model.strip(),
                "is_active": is_active,
            })
            save_db(db)
            return v
    entry = {
        "plate_number": plate_number.strip(),
        "owner_name": owner_name.strip(),
        "owner_role": owner_role.strip(),
        "department": department.strip(),
        "car_model": car_model.strip(),
        "is_active": is_active,
    }
    vehicles.append(entry)
    save_db(db)
    return entry

def remove_authorized_vehicle(plate_number: str):
    """حذف مركبة من قائمة المركبات المصرح لها"""
    db = load_db()
    norm = normalize_plate(plate_number)
    db["authorized_vehicles"] = [
        v for v in db.get("authorized_vehicles", [])
        if normalize_plate(v.get("plate_number", "")) != norm
    ]
    save_db(db)

def toggle_vehicle_status(plate_number: str):
    """تفعيل/تعطيل صلاحية مركبة"""
    db = load_db()
    norm = normalize_plate(plate_number)
    for v in db.get("authorized_vehicles", []):
        if normalize_plate(v.get("plate_number", "")) == norm:
            v["is_active"] = not v.get("is_active", True)
            save_db(db)
            return v["is_active"]
    return None
