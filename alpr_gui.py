import os
import sys
import csv
import time
import threading
import winsound
from difflib import SequenceMatcher
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import cv2
from PIL import Image, ImageTk

from alpr_system import ALPRSystem
from plate_parser import parse_algerian_plate
from db_manager import (
    load_db,
    save_db,
    check_authorization,
    log_access_event,
    add_authorized_vehicle,
    remove_authorized_vehicle,
    toggle_vehicle_status,
    normalize_plate,
)

# ─── ألوان التصميم الداكن (مشابه لواجهة ALPR REVIEW) ───
BG_MAIN = "#0b0f14"
BG_PANEL = "#121820"
BG_CARD = "#18202a"
BG_INPUT = "#1f2937"
BORDER_COLOR = "#263241"
TEXT_PRIMARY = "#e6edf3"
TEXT_MUTED = "#8b949e"
ACCENT_GREEN = "#10b981"
ACCENT_BLUE = "#3b82f6"
ACCENT_RED = "#ef4444"
ACCENT_ORANGE = "#f59e0b"


def play_alarm_sound():
    """تشغيل صوت تنبيه غير معيق للواجهة عند رصد مركبة غير مسجلة"""
    def _beep():
        try:
            for _ in range(3):
                winsound.Beep(1200, 180)
                time.sleep(0.06)
        except Exception:
            pass
    threading.Thread(target=_beep, daemon=True).start()


class ALPRReviewApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("ALPR REVIEW — نظام كشف وقراءة لوحات الترقيم الجزائرية")
        self.root.geometry("1380x840")
        self.root.minsize(1120, 700)
        self.root.configure(bg=BG_MAIN)

        # حالة النظام والنماذج
        self.alpr: ALPRSystem | None = None
        self.models_ready = False

        # حالة الفيديو / الكاميرا
        self.cap: cv2.VideoCapture | None = None
        self.source_path: str = ""
        self.is_video = False
        self.is_webcam = False
        self.is_playing = False
        self.total_frames = 0
        self.current_frame_idx = 0
        self.video_fps = 25.0
        self.current_frame_bgr = None

        # خيارات التشغيل
        self.auto_detect_var = tk.BooleanVar(value=True)
        self.alarm_enabled_var = tk.BooleanVar(value=True)
        self.frame_step_var = tk.IntVar(value=3)
        self.conf_var = tk.DoubleVar(value=0.40)
        self.search_var = tk.StringVar(value="")
        self.search_var.trace_add("write", lambda *_: self.refresh_queue_ui())

        # سجل الطابور (Queue) ومنع التكرار لنفس اللوحة
        self.queue_items = []  # أحدث العناصر أولاً
        self.last_seen_cooldown = {}  # norm_plate -> timestamp
        self.cooldown_seconds = 30.0  # للكاميرا المباشرة
        self.video_seen_plates = set()  # منع تكرار نفس اللوحة داخل نفس الفيديو
        self.crop_counter = 0

        # مراجع الصور لمنع Garbage Collection
        self._tk_main_img = None
        self._tk_full_thumb = None
        self._tk_crop_img = None
        self._tk_queue_thumbs = []

        os.makedirs("outputs/crops", exist_ok=True)

        self._build_ui()
        self._load_models_async()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ───────────────────────── بناء الواجهة ─────────────────────────
    def _build_ui(self):
        # الشريط العلوي
        topbar = tk.Frame(self.root, bg=BG_PANEL, height=54, highlightbackground=BORDER_COLOR, highlightthickness=1)
        topbar.pack(side=tk.TOP, fill=tk.X)
        topbar.pack_propagate(False)

        left_brand = tk.Frame(topbar, bg=BG_PANEL)
        left_brand.pack(side=tk.LEFT, padx=14)

        badge = tk.Label(
            left_brand, text=" ◆ ALPR REVIEW ", bg=ACCENT_GREEN, fg="#04120c",
            font=("Segoe UI", 10, "bold"), padx=6, pady=3
        )
        badge.pack(side=tk.LEFT, padx=(0, 10))

        tk.Label(
            left_brand, text="نظام كشف وقراءة اللوحات الجزائرية",
            bg=BG_PANEL, fg=TEXT_PRIMARY, font=("Segoe UI", 11, "bold")
        ).pack(side=tk.LEFT)

        self.status_lbl = tk.Label(
            left_brand, text="⏳ جاري تحميل YOLOv8n + EasyOCR...",
            bg=BG_PANEL, fg=ACCENT_ORANGE, font=("Segoe UI", 9, "bold"), padx=14
        )
        self.status_lbl.pack(side=tk.LEFT)

        # أزرار الشريط العلوي (يمين)
        right_btns = tk.Frame(topbar, bg=BG_PANEL)
        right_btns.pack(side=tk.RIGHT, padx=12)

        self.btn_video = self._make_btn(right_btns, "🎬 فتح فيديو", self.open_video, ACCENT_GREEN, "#04120c")
        self.btn_video.pack(side=tk.LEFT, padx=4)
        self.btn_image = self._make_btn(right_btns, "🖼️ فتح صورة", self.open_image, BG_CARD, TEXT_PRIMARY)
        self.btn_image.pack(side=tk.LEFT, padx=4)
        self.btn_cam = self._make_btn(right_btns, "📹 كاميرا", self.open_webcam, BG_CARD, TEXT_PRIMARY)
        self.btn_cam.pack(side=tk.LEFT, padx=4)
        self._make_btn(right_btns, "🗄️ قاعدة البيانات", self.open_db_manager, ACCENT_BLUE, "#ffffff").pack(side=tk.LEFT, padx=4)
        self._make_btn(right_btns, "📤 تصدير CSV", self.export_csv, BG_CARD, TEXT_PRIMARY).pack(side=tk.LEFT, padx=4)

        for b in (self.btn_video, self.btn_image, self.btn_cam):
            b.configure(state=tk.DISABLED)

        # المحتوى الرئيسي (يسار: الفيديو | يمين: الفحص والطابور)
        main_body = tk.Frame(self.root, bg=BG_MAIN)
        main_body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=10)

        # ── اللوحة اليسرى: MEDIA VIEW ──
        left_panel = tk.Frame(main_body, bg=BG_PANEL, highlightbackground=BORDER_COLOR, highlightthickness=1)
        left_panel.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))

        media_hdr = tk.Frame(left_panel, bg=BG_PANEL, height=36)
        media_hdr.pack(side=tk.TOP, fill=tk.X, padx=10, pady=(6, 2))
        tk.Label(media_hdr, text="MEDIA VIEW", bg=BG_PANEL, fg=TEXT_MUTED, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        self.source_lbl = tk.Label(media_hdr, text="لم يتم اختيار ملف بعد", bg=BG_PANEL, fg=TEXT_PRIMARY, font=("Segoe UI", 9))
        self.source_lbl.pack(side=tk.LEFT, padx=12)

        # شريط تنبيه أحمر مخفي افتراضياً
        self.alert_banner = tk.Label(
            left_panel, text="", bg=ACCENT_RED, fg="#ffffff",
            font=("Segoe UI", 11, "bold"), pady=5
        )

        # شاشة العرض
        self.video_canvas = tk.Label(left_panel, bg="#05070a", text="افتح فيديو أو صورة للبدء", fg=TEXT_MUTED, font=("Segoe UI", 13))
        self.video_canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=6)

        # شريط التحكم بالفيديو
        ctrl_bar = tk.Frame(left_panel, bg=BG_CARD, height=56, highlightbackground=BORDER_COLOR, highlightthickness=1)
        ctrl_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(0, 10))
        ctrl_bar.pack_propagate(False)

        self.play_btn = self._make_btn(ctrl_bar, "▶ تشغيل", self.toggle_play, ACCENT_GREEN, "#04120c")
        self.play_btn.pack(side=tk.LEFT, padx=(10, 4), pady=10)

        self._make_btn(ctrl_bar, "⏹ إيقاف", self.stop_media, BG_INPUT, TEXT_PRIMARY).pack(side=tk.LEFT, padx=4, pady=10)

        self.seek_var = tk.DoubleVar(value=0)
        self.seek_scale = tk.Scale(
            ctrl_bar, from_=0, to=100, orient=tk.HORIZONTAL, variable=self.seek_var,
            showvalue=False, bg=BG_CARD, fg=TEXT_PRIMARY, troughcolor=BG_INPUT,
            highlightthickness=0, bd=0, command=self._on_seek
        )
        self.seek_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)

        self.frame_lbl = tk.Label(ctrl_bar, text="0 / 0", bg=BG_CARD, fg=TEXT_MUTED, font=("Consolas", 9), width=13)
        self.frame_lbl.pack(side=tk.LEFT, padx=4)

        tk.Label(ctrl_bar, text="كل:", bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(6, 2))
        step_menu = ttk.Combobox(ctrl_bar, textvariable=self.frame_step_var, values=[1, 2, 3, 5, 10], width=3, state="readonly")
        step_menu.pack(side=tk.LEFT, padx=2)

        tk.Checkbutton(
            ctrl_bar, text="كشف تلقائي", variable=self.auto_detect_var,
            bg=BG_CARD, fg=TEXT_PRIMARY, selectcolor=BG_INPUT, activebackground=BG_CARD,
            activeforeground=TEXT_PRIMARY, font=("Segoe UI", 9)
        ).pack(side=tk.LEFT, padx=6)

        tk.Checkbutton(
            ctrl_bar, text="🔔 صوت التنبيه", variable=self.alarm_enabled_var,
            bg=BG_CARD, fg=ACCENT_ORANGE, selectcolor=BG_INPUT, activebackground=BG_CARD,
            activeforeground=ACCENT_ORANGE, font=("Segoe UI", 9, "bold")
        ).pack(side=tk.LEFT, padx=(4, 10))

        # ── اللوحة اليمنى: FULL FRAME + PLATE CROP + PLATE QUEUE ──
        right_panel = tk.Frame(main_body, bg=BG_PANEL, width=410, highlightbackground=BORDER_COLOR, highlightthickness=1)
        right_panel.pack(side=tk.RIGHT, fill=tk.Y)
        right_panel.pack_propagate(False)

        # FULL FRAME (إطار بارتفاع ثابت بالبكسل)
        tk.Label(right_panel, text="FULL FRAME", bg=BG_PANEL, fg=TEXT_MUTED, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill=tk.X, padx=12, pady=(8, 3))
        full_box = tk.Frame(right_panel, bg="#05070a", height=105)
        full_box.pack(fill=tk.X, padx=12)
        full_box.pack_propagate(False)
        self.full_thumb_lbl = tk.Label(full_box, bg="#05070a")
        self.full_thumb_lbl.pack(fill=tk.BOTH, expand=True)

        # PLATE CROP (إطار بارتفاع ثابت بالبكسل)
        tk.Label(right_panel, text="PLATE CROP", bg=BG_PANEL, fg=TEXT_MUTED, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill=tk.X, padx=12, pady=(8, 3))
        crop_box = tk.Frame(right_panel, bg="#05070a", height=80)
        crop_box.pack(fill=tk.X, padx=12)
        crop_box.pack_propagate(False)
        self.crop_lbl = tk.Label(crop_box, bg="#05070a", text="لا توجد لوحة مقصوصة بعد", fg=TEXT_MUTED, font=("Segoe UI", 9))
        self.crop_lbl.pack(fill=tk.BOTH, expand=True)

        # تفاصيل اللوحة المختارة
        details_card = tk.Frame(right_panel, bg=BG_CARD, highlightbackground=BORDER_COLOR, highlightthickness=1)
        details_card.pack(fill=tk.X, padx=12, pady=8)

        self.plate_big_lbl = tk.Label(details_card, text="--- --- --", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Consolas", 18, "bold"))
        self.plate_big_lbl.pack(pady=(8, 2))

        self.auth_badge_lbl = tk.Label(details_card, text="في انتظار القراءة", bg=BG_INPUT, fg=TEXT_MUTED, font=("Segoe UI", 9, "bold"), padx=10, pady=2)
        self.auth_badge_lbl.pack(pady=(0, 6))

        self.meta_lbl = tk.Label(
            details_card, text="الولاية: —  |  السنة: —\nالصنف: —  |  المالك: —",
            bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 9), justify=tk.CENTER
        )
        self.meta_lbl.pack(pady=(0, 8), padx=8)

        # PLATE QUEUE
        q_hdr = tk.Frame(right_panel, bg=BG_PANEL)
        q_hdr.pack(fill=tk.X, padx=12, pady=(4, 4))
        tk.Label(q_hdr, text="PLATE QUEUE (السجل)", bg=BG_PANEL, fg=TEXT_MUTED, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        self.queue_count_lbl = tk.Label(q_hdr, text="0", bg=ACCENT_BLUE, fg="#ffffff", font=("Segoe UI", 8, "bold"), padx=6)
        self.queue_count_lbl.pack(side=tk.LEFT, padx=6)
        self._make_btn(q_hdr, "مسح", self.clear_queue, BG_INPUT, TEXT_MUTED, pady=1).pack(side=tk.RIGHT)

        # بحث في الطابور
        search_frame = tk.Frame(right_panel, bg=BG_INPUT, highlightbackground=BORDER_COLOR, highlightthickness=1)
        search_frame.pack(fill=tk.X, padx=12, pady=(0, 6))
        tk.Entry(
            search_frame, textvariable=self.search_var, bg=BG_INPUT, fg=TEXT_PRIMARY,
            insertbackground=TEXT_PRIMARY, bd=0, font=("Segoe UI", 9)
        ).pack(fill=tk.X, padx=8, pady=5)

        # قائمة قابلة للتمرير
        list_container = tk.Frame(right_panel, bg=BG_PANEL)
        list_container.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 10))

        self.q_canvas = tk.Canvas(list_container, bg=BG_PANEL, highlightthickness=0)
        scrollbar = ttk.Scrollbar(list_container, orient=tk.VERTICAL, command=self.q_canvas.yview)
        self.q_inner = tk.Frame(self.q_canvas, bg=BG_PANEL)

        self.q_inner.bind("<Configure>", lambda e: self.q_canvas.configure(scrollregion=self.q_canvas.bbox("all")))
        self.q_canvas.create_window((0, 0), window=self.q_inner, anchor="nw", width=368)
        self.q_canvas.configure(yscrollcommand=scrollbar.set)

        self.q_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    def _make_btn(self, parent, text, cmd, bg, fg, pady=4):
        return tk.Button(
            parent, text=text, command=cmd, bg=bg, fg=fg,
            activebackground=bg, activeforeground=fg,
            font=("Segoe UI", 9, "bold"), bd=0, padx=10, pady=pady, cursor="hand2"
        )

    # ───────────────────────── تحميل النماذج ─────────────────────────
    def _load_models_async(self):
        def _on_ready():
            self.status_lbl.configure(text="✅ النماذج جاهزة (YOLOv8n + EasyOCR)", fg=ACCENT_GREEN)
            for b in (self.btn_video, self.btn_image, self.btn_cam):
                b.configure(state=tk.NORMAL)

        def _worker():
            try:
                self.alpr = ALPRSystem(model_path="models/best.pt", conf_thresh=0.4)
                self.models_ready = True
                self.root.after(0, _on_ready)
            except Exception as e:
                self.root.after(0, lambda err=e: self.status_lbl.configure(
                    text=f"❌ خطأ في تحميل النماذج: {err}", fg=ACCENT_RED
                ))
        threading.Thread(target=_worker, daemon=True).start()

    # ───────────────────────── فتح الوسائط ─────────────────────────
    def open_video(self):
        path = filedialog.askopenfilename(
            title="اختر ملف فيديو",
            filetypes=[("Video files", "*.mp4 *.avi *.mkv *.mov *.wmv"), ("All files", "*.*")]
        )
        if not path:
            return
        self.stop_media()
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            messagebox.showerror("خطأ", "تعذر فتح ملف الفيديو.")
            return
        self.cap = cap
        self.source_path = path
        self.is_video = True
        self.is_webcam = False
        self.total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
        self.video_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        self.current_frame_idx = 0
        self.video_seen_plates.clear()
        self.seek_scale.configure(to=max(1, self.total_frames - 1))
        self.source_lbl.configure(text=os.path.basename(path))
        self.is_playing = True
        self.play_btn.configure(text="⏸ إيقاف مؤقت")
        self._video_loop()

    def open_webcam(self):
        self.stop_media()
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            messagebox.showerror("خطأ", "تعذر تشغيل الكاميرا.")
            return
        self.cap = cap
        self.source_path = "Webcam-0"
        self.is_video = True
        self.is_webcam = True
        self.total_frames = 0
        self.current_frame_idx = 0
        self.source_lbl.configure(text="📹 بث الكاميرا المباشر")
        self.is_playing = True
        self.play_btn.configure(text="⏸ إيقاف مؤقت")
        self._video_loop()

    def open_image(self):
        path = filedialog.askopenfilename(
            title="اختر صورة مركبة",
            filetypes=[("Image files", "*.jpg *.jpeg *.png *.bmp"), ("All files", "*.*")]
        )
        if not path:
            return
        self.stop_media()
        img = cv2.imread(path)
        if img is None:
            messagebox.showerror("خطأ", "تعذر قراءة الصورة.")
            return
        self.source_path = path
        self.is_video = False
        self.is_webcam = False
        self.source_lbl.configure(text=os.path.basename(path))
        self.frame_lbl.configure(text="صورة ثابتة")
        self._process_and_render_frame(img, force_detect=True)

    def toggle_play(self):
        if not self.is_video or self.cap is None:
            return
        self.is_playing = not self.is_playing
        self.play_btn.configure(text="⏸ إيقاف مؤقت" if self.is_playing else "▶ تشغيل")
        if self.is_playing:
            self._video_loop()

    def stop_media(self):
        self.is_playing = False
        self.play_btn.configure(text="▶ تشغيل")
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self.alert_banner.pack_forget()

    def _on_seek(self, val):
        if not self.is_video or self.is_webcam or self.cap is None:
            return
        target = int(float(val))
        if abs(target - self.current_frame_idx) > 2:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, target)
            self.current_frame_idx = target
            ret, frame = self.cap.read()
            if ret:
                self._process_and_render_frame(frame, force_detect=self.auto_detect_var.get())

    def _video_loop(self):
        if not self.is_playing or self.cap is None:
            return
        ret, frame = self.cap.read()
        if not ret:
            self.is_playing = False
            self.play_btn.configure(text="▶ إعادة تشغيل")
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self.current_frame_idx = 0
            return

        self.current_frame_idx += 1
        if not self.is_webcam:
            self.seek_var.set(self.current_frame_idx)
            self.frame_lbl.configure(text=f"{self.current_frame_idx} / {self.total_frames}")
        else:
            self.frame_lbl.configure(text=f"Frame {self.current_frame_idx}")

        step = max(1, self.frame_step_var.get())
        should_detect = self.auto_detect_var.get() and (self.current_frame_idx % step == 0)
        self._process_and_render_frame(frame, force_detect=should_detect)

        delay = max(15, int(1000 / max(1.0, self.video_fps)))
        self.root.after(delay, self._video_loop)

    # ───────────────────────── الكشف والقراءة والربط ─────────────────────────
    def _process_and_render_frame(self, frame_bgr, force_detect=True):
        self.current_frame_bgr = frame_bgr.copy()
        display_bgr = frame_bgr.copy()
        h_orig, w_orig = frame_bgr.shape[:2]

        # تحديث مصغّر FULL FRAME
        self._update_label_image(self.full_thumb_lbl, frame_bgr, max_w=380, max_h=105, attr="_tk_full_thumb")

        if force_detect and self.models_ready and self.alpr is not None:
            results = self.alpr.detector(frame_bgr, conf=self.conf_var.get(), verbose=False)[0]
            has_unauth = False
            unauth_plate_str = ""

            for box in results.boxes:
                x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                conf = float(box.conf[0])

                pad_x = int((x2 - x1) * 0.05)
                pad_y = int((y2 - y1) * 0.05)
                cx1, cy1 = max(0, x1 - pad_x), max(0, y1 - pad_y)
                cx2, cy2 = min(w_orig, x2 + pad_x), min(h_orig, y2 + pad_y)
                plate_crop = frame_bgr[cy1:cy2, cx1:cx2]
                if plate_crop.size == 0:
                    continue

                raw_text = self.alpr.read_plate_text(plate_crop)
                parsed = parse_algerian_plate(raw_text)
                plate_str = parsed["formatted_plate"] or raw_text or "غير مقروءة"
                digits_count = sum(c.isdigit() for c in plate_str)

                if digits_count >= 4:
                    auth = check_authorization(plate_str)
                else:
                    auth = {"status": "UNREADABLE", "message": "تعذر قراءة الأرقام بوضوح", "vehicle": None}

                # لون المربع حسب الحالة
                if auth["status"] == "AUTHORIZED":
                    box_color = (16, 185, 129)  # أخضر
                elif auth["status"] in ("UNAUTHORIZED", "BLOCKED"):
                    box_color = (68, 68, 239)   # أحمر (BGR)
                    has_unauth = True
                    unauth_plate_str = plate_str
                else:
                    box_color = (11, 158, 245)  # برتقالي

                cv2.rectangle(display_bgr, (x1, y1), (x2, y2), box_color, 3)
                tag = f"{plate_str} [{auth['status']}]"
                cv2.rectangle(display_bgr, (x1, max(0, y1 - 28)), (min(w_orig, x1 + max(180, len(tag) * 11)), y1), box_color, -1)
                cv2.putText(display_bgr, tag, (x1 + 4, max(18, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

                # تحديث الطابور + الحفظ في JSON + التنبيه (فقط إذا كانت اللوحة الجزائرية صالحة)
                if parsed.get("is_valid"):
                    self._record_detection(plate_crop, parsed, auth, conf)

            if has_unauth:
                self.alert_banner.configure(text=f"🚨 تنبيه أمني: مركبة غير مسجلة في القاعدة ({unauth_plate_str}) — تم حفظها في السجل!")
                if not self.alert_banner.winfo_ismapped():
                    self.alert_banner.pack(side=tk.TOP, fill=tk.X, padx=10, pady=(2, 0), before=self.video_canvas)
            else:
                if self.alert_banner.winfo_ismapped():
                    self.alert_banner.pack_forget()

        # عرض الإطار في الشاشة الرئيسية
        cw = max(400, self.video_canvas.winfo_width() - 8)
        ch = max(300, self.video_canvas.winfo_height() - 8)
        self._update_label_image(self.video_canvas, display_bgr, max_w=cw, max_h=ch, attr="_tk_main_img")

    def _is_duplicate_plate(self, norm: str) -> bool:
        """التحقق من التكرار التام أو التشابه العالي (>80%) لتفادي تكرار نفس السيارة"""
        seen_list = self.video_seen_plates if (self.is_video and not self.is_webcam) else self.last_seen_cooldown.keys()
        for existing in seen_list:
            if existing == norm:
                return True
            if SequenceMatcher(None, existing, norm).ratio() >= 0.80:
                return True
        return False

    def _record_detection(self, plate_crop, parsed, auth, conf):
        norm = normalize_plate(parsed["formatted_plate"])
        if self.is_video and not self.is_webcam:
            if self._is_duplicate_plate(norm):
                return
            self.video_seen_plates.add(norm)
        else:
            now = time.time()
            for existing, last_t in list(self.last_seen_cooldown.items()):
                if (existing == norm or SequenceMatcher(None, existing, norm).ratio() >= 0.80) and (now - last_t < self.cooldown_seconds):
                    return
            self.last_seen_cooldown[norm] = now

        # حفظ صورة اللوحة المقصوصة
        self.crop_counter += 1
        ts_file = datetime.now().strftime("%Y%m%d_%H%M%S")
        crop_path = os.path.join("outputs", "crops", f"crop_{ts_file}_{self.crop_counter}.jpg")
        cv2.imwrite(crop_path, plate_crop)

        # توثيق في قاعدة بيانات JSON (بما فيها المركبات غير المسجلة!)
        log_entry = log_access_event(parsed, auth, image_source=crop_path)

        # تشغيل الرنين (Alarm) إذا كانت غير مسجلة أو موقوفة
        if auth["status"] in ("UNAUTHORIZED", "BLOCKED") and self.alarm_enabled_var.get():
            play_alarm_sound()

        item = {
            "crop_path": crop_path,
            "crop_bgr": plate_crop.copy(),
            "parsed": parsed,
            "auth": auth,
            "conf": conf,
            "timestamp": log_entry["timestamp"],
        }
        self.queue_items.insert(0, item)
        self._show_plate_details(item)
        self.refresh_queue_ui()

    def _show_plate_details(self, item):
        parsed = item["parsed"]
        auth = item["auth"]
        self._update_label_image(self.crop_lbl, item["crop_bgr"], max_w=380, max_h=80, attr="_tk_crop_img")

        self.plate_big_lbl.configure(text=parsed["formatted_plate"] or "---")
        status = auth["status"]
        if status == "AUTHORIZED":
            self.auth_badge_lbl.configure(text="✅ مسموح بالدخول (AUTHORIZED)", bg=ACCENT_GREEN, fg="#04120c")
        elif status == "BLOCKED":
            self.auth_badge_lbl.configure(text="⛔ صلاحية موقوفة (BLOCKED)", bg=ACCENT_ORANGE, fg="#1a1000")
        else:
            self.auth_badge_lbl.configure(text="🚨 غير مسجلة (UNAUTHORIZED)", bg=ACCENT_RED, fg="#ffffff")

        owner = auth["vehicle"]["owner_name"] if auth.get("vehicle") else "غير مسجل"
        self.meta_lbl.configure(
            text=f"الولاية: {parsed['wilaya_code']} - {parsed['wilaya_name']}  |  السنة: {parsed['registration_year']}\n"
                 f"الصنف: {parsed['vehicle_type']}  |  المالك: {owner}"
        )

    def refresh_queue_ui(self):
        for w in self.q_inner.winfo_children():
            w.destroy()
        self._tk_queue_thumbs.clear()

        q_filter = self.search_var.get().strip().lower()
        filtered = []
        for item in self.queue_items:
            p_text = item["parsed"]["formatted_plate"].lower()
            w_text = f"{item['parsed']['wilaya_code']} {item['parsed']['wilaya_name']}".lower()
            if not q_filter or q_filter in p_text or q_filter in w_text:
                filtered.append(item)

        self.queue_count_lbl.configure(text=str(len(filtered)))

        for item in filtered[:40]:
            card = tk.Frame(self.q_inner, bg=BG_CARD, highlightbackground=BORDER_COLOR, highlightthickness=1, cursor="hand2")
            card.pack(fill=tk.X, pady=3)

            # صورة مصغرة للوحة
            rgb = cv2.cvtColor(item["crop_bgr"], cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(rgb)
            pil_img.thumbnail((84, 38), Image.Resampling.LANCZOS)
            tk_thumb = ImageTk.PhotoImage(pil_img)
            self._tk_queue_thumbs.append(tk_thumb)

            lbl_img = tk.Label(card, image=tk_thumb, bg="#05070a")
            lbl_img.pack(side=tk.LEFT, padx=6, pady=6)

            info = tk.Frame(card, bg=BG_CARD)
            info.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, pady=4)

            p_lbl = tk.Label(info, text=item["parsed"]["formatted_plate"], bg=BG_CARD, fg=TEXT_PRIMARY, font=("Consolas", 11, "bold"), anchor="w")
            p_lbl.pack(fill=tk.X)

            sub_txt = f"{item['parsed']['wilaya_code']} - {item['parsed']['wilaya_name']} | {item['timestamp'][11:]}"
            s_lbl = tk.Label(info, text=sub_txt, bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 8), anchor="w")
            s_lbl.pack(fill=tk.X)

            st = item["auth"]["status"]
            st_color = ACCENT_GREEN if st == "AUTHORIZED" else (ACCENT_ORANGE if st == "BLOCKED" else ACCENT_RED)
            st_txt = "مسموح" if st == "AUTHORIZED" else ("موقوف" if st == "BLOCKED" else "تنبيه!")
            badge = tk.Label(card, text=st_txt, bg=st_color, fg="#ffffff" if st != "AUTHORIZED" else "#04120c", font=("Segoe UI", 8, "bold"), padx=6, pady=2)
            badge.pack(side=tk.RIGHT, padx=8)

            for widget in (card, lbl_img, info, p_lbl, s_lbl, badge):
                widget.bind("<Button-1>", lambda e, it=item: self._show_plate_details(it))

    def clear_queue(self):
        self.queue_items.clear()
        self.last_seen_cooldown.clear()
        self.video_seen_plates.clear()
        self.alert_banner.pack_forget()
        self.crop_lbl.configure(image="", text="لا توجد لوحة مقصوصة بعد")
        self.plate_big_lbl.configure(text="--- --- --")
        self.auth_badge_lbl.configure(text="في انتظار القراءة", bg=BG_INPUT, fg=TEXT_MUTED)
        self.refresh_queue_ui()

    def _update_label_image(self, label_widget, bgr_img, max_w, max_h, attr):
        rgb = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb)
        pil_img.thumbnail((max(50, max_w), max(40, max_h)), Image.Resampling.LANCZOS)
        tk_img = ImageTk.PhotoImage(pil_img)
        setattr(self, attr, tk_img)
        label_widget.configure(image=tk_img, text="")

    # ───────────────────────── إدارة قاعدة البيانات JSON ─────────────────────────
    def open_db_manager(self):
        win = tk.Toplevel(self.root)
        win.title("إدارة قاعدة البيانات (data/database.json)")
        win.geometry("820x560")
        win.configure(bg=BG_MAIN)

        nb = ttk.Notebook(win)
        nb.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # تبويب 1: المركبات المصرح لها
        tab_auth = tk.Frame(nb, bg=BG_PANEL)
        nb.add(tab_auth, text="✅ المركبات المصرح لها")

        cols = ("plate", "owner", "role", "dept", "car", "active")
        tree = ttk.Treeview(tab_auth, columns=cols, show="headings", height=12)
        for c, title, w in [
            ("plate", "رقم اللوحة", 130),
            ("owner", "المالك", 140),
            ("role", "الصفة", 110),
            ("dept", "القسم / المصلحة", 140),
            ("car", "المركبة", 130),
            ("active", "الحالة", 80),
        ]:
            tree.heading(c, text=title)
            tree.column(c, width=w, anchor=tk.CENTER)
        tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        def reload_auth_tree():
            tree.delete(*tree.get_children())
            db = load_db()
            for v in db.get("authorized_vehicles", []):
                tree.insert("", tk.END, values=(
                    v.get("plate_number", ""),
                    v.get("owner_name", ""),
                    v.get("owner_role", ""),
                    v.get("department", ""),
                    v.get("car_model", ""),
                    "مفعلة" if v.get("is_active", True) else "موقوفة",
                ))

        form = tk.Frame(tab_auth, bg=BG_CARD, padx=10, pady=10)
        form.pack(fill=tk.X, padx=10, pady=(0, 10))

        entries = {}
        for idx, (key, lbl) in enumerate([
            ("plate", "رقم اللوحة:"),
            ("owner", "المالك:"),
            ("role", "الصفة:"),
            ("dept", "القسم:"),
            ("car", "المركبة:"),
        ]):
            tk.Label(form, text=lbl, bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 9)).grid(row=0, column=idx*2, padx=4, sticky="e")
            ent = tk.Entry(form, bg=BG_INPUT, fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY, width=13)
            ent.grid(row=0, column=idx*2+1, padx=4)
            entries[key] = ent

        def on_add():
            p = entries["plate"].get().strip()
            o = entries["owner"].get().strip()
            if not p or not o:
                messagebox.showwarning("تنبيه", "يرجى إدخال رقم اللوحة واسم المالك على الأقل.", parent=win)
                return
            add_authorized_vehicle(p, o, entries["role"].get(), entries["dept"].get(), entries["car"].get(), True)
            for e in entries.values():
                e.delete(0, tk.END)
            reload_auth_tree()

        def on_toggle():
            sel = tree.selection()
            if not sel:
                return
            plate = tree.item(sel[0])["values"][0]
            toggle_vehicle_status(str(plate))
            reload_auth_tree()

        def on_delete():
            sel = tree.selection()
            if not sel:
                return
            plate = tree.item(sel[0])["values"][0]
            remove_authorized_vehicle(str(plate))
            reload_auth_tree()

        btn_row = tk.Frame(tab_auth, bg=BG_PANEL)
        btn_row.pack(fill=tk.X, padx=10, pady=(0, 10))
        self._make_btn(btn_row, "➕ إضافة / تحديث مركبة", on_add, ACCENT_GREEN, "#04120c").pack(side=tk.LEFT, padx=4)
        self._make_btn(btn_row, "🔄 تفعيل / إيقاف", on_toggle, ACCENT_ORANGE, "#1a1000").pack(side=tk.LEFT, padx=4)
        self._make_btn(btn_row, "🗑️ حذف المحدد", on_delete, ACCENT_RED, "#ffffff").pack(side=tk.LEFT, padx=4)

        # تبويب 2: سجل المرور والتنبيهات
        tab_logs = tk.Frame(nb, bg=BG_PANEL)
        nb.add(tab_logs, text="🚨 سجل المرور والمركبات غير المسجلة")

        log_cols = ("time", "plate", "wilaya", "year", "status", "owner")
        log_tree = ttk.Treeview(tab_logs, columns=log_cols, show="headings", height=15)
        for c, title, w in [
            ("time", "التوقيت", 145),
            ("plate", "اللوحة", 130),
            ("wilaya", "الولاية", 130),
            ("year", "السنة", 70),
            ("status", "الحالة", 120),
            ("owner", "المالك", 140),
        ]:
            log_tree.heading(c, text=title)
            log_tree.column(c, width=w, anchor=tk.CENTER)
        log_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        def reload_logs():
            log_tree.delete(*log_tree.get_children())
            db = load_db()
            for entry in reversed(db.get("access_logs", [])):
                log_tree.insert("", tk.END, values=(
                    entry.get("timestamp", ""),
                    entry.get("formatted_plate", ""),
                    entry.get("wilaya", ""),
                    entry.get("year", ""),
                    entry.get("auth_status", ""),
                    entry.get("owner_name") or "غير مسجل",
                ))

        def clear_logs():
            db = load_db()
            db["access_logs"] = []
            save_db(db)
            reload_logs()

        log_btns = tk.Frame(tab_logs, bg=BG_PANEL)
        log_btns.pack(fill=tk.X, padx=10, pady=(0, 10))
        self._make_btn(log_btns, "🔄 تحديث السجل", reload_logs, ACCENT_BLUE, "#ffffff").pack(side=tk.LEFT, padx=4)
        self._make_btn(log_btns, "🗑️ مسح السجل", clear_logs, ACCENT_RED, "#ffffff").pack(side=tk.LEFT, padx=4)

        reload_auth_tree()
        reload_logs()

    def export_csv(self):
        db = load_db()
        logs = db.get("access_logs", [])
        if not logs:
            messagebox.showinfo("تصدير", "لا توجد سجلات للتصدير حالياً.")
            return
        save_path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile="algerian_alpr_logs.csv",
        )
        if not save_path:
            return
        keys = ["timestamp", "formatted_plate", "wilaya", "vehicle_type", "year", "auth_status", "auth_message", "owner_name", "image_file"]
        with open(save_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            for row in logs:
                writer.writerow({k: row.get(k, "") for k in keys})
        messagebox.showinfo("تم", f"تم تصدير {len(logs)} سجل بنجاح إلى:\n{save_path}")

    def _on_close(self):
        self.stop_media()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = ALPRReviewApp(root)
    root.mainloop()
