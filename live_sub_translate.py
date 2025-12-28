import time
import threading
import mss
import numpy as np
import cv2
import pytesseract
import tkinter as tk
import tkinter.font as tkfont
from deep_translator import GoogleTranslator
import ctypes
from ctypes import wintypes
import os


pytesseract.pytesseract.tesseract_cmd = r"C:\\Program Files\\Tesseract-OCR\\tesseract.exe"
os.environ['TESSDATA_PREFIX'] = r"C:\\Program Files\\Tesseract-OCR\\tessdata"

translator = GoogleTranslator(source="de", target="en")

with mss.mss() as temp_sct:
    monitor = temp_sct.monitors[1]  # primary monitor
    MON_W, MON_H = monitor["width"], monitor["height"]

H_MARGIN = int(MON_W * 0.25) 
capture_region = {
    "left": monitor["left"] + H_MARGIN,
    "top": monitor["top"] + int(MON_H * 0.815),
    "width": MON_W - (2 * H_MARGIN),
    "height": int(MON_H * 0.13),
}

root = tk.Tk()
root.attributes("-topmost", True)
root.overrideredirect(True)
root.configure(bg="black")
root.wm_attributes("-alpha", 0.8)

def _exclude_overlay_from_capture(tk_root):
    try:
        hwnd = tk_root.winfo_id()
        DWMWA_EXCLUDED_FROM_CAPTURE = 25  
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            ctypes.c_int(DWMWA_EXCLUDED_FROM_CAPTURE),
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
    except Exception as e:
        print(f"[DWM exclude error] {e}", flush=True)

_exclude_overlay_from_capture(root)

DEBUG_CAPTURE_REGION = False  # Set to False to hide the debug outline

def create_debug_overlay():
    """Create a transparent window that outlines the OCR capture region."""
    if not DEBUG_CAPTURE_REGION:
        return
    
    debug_root = tk.Tk()
    debug_root.attributes("-topmost", True)
    debug_root.overrideredirect(True)
    debug_root.configure(bg="white")
    debug_root.wm_attributes("-alpha", 0.2)  
    
    cx = capture_region["left"]
    cy = capture_region["top"]
    cw = capture_region["width"]
    ch = capture_region["height"]
    
    # Create a thin border frame using a canvas
    canvas = tk.Canvas(debug_root, width=cw, height=ch, bg="white", highlightthickness=0)
    canvas.pack()
    canvas.create_rectangle(2, 2, cw-2, ch-2, outline="green", width=3)
    
    debug_root.geometry(f"{cw}x{ch}+{cx}+{cy}")
    
    return debug_root

debug_overlay = create_debug_overlay()

# Variables for dragging
_drag_data = {"x": 0, "y": 0, "dragging": False, "user_moved": False}
_resize_data = {"x": 0, "y": 0, "w": 0, "h": 0, "active": False}

def start_drag(event):
    _drag_data["x"] = event.x
    _drag_data["y"] = event.y
    _drag_data["dragging"] = True

def do_drag(event):
    if _drag_data["dragging"]:
        x = root.winfo_x() + event.x - _drag_data["x"]
        y = root.winfo_y() + event.y - _drag_data["y"]
        root.geometry(f"+{x}+{y}")
        _drag_data["user_moved"] = True  # Mark that user has repositioned

def stop_drag(event):
    _drag_data["dragging"] = False

# Bind drag events to the root window
root.bind("<Button-1>", start_drag)
root.bind("<B1-Motion>", do_drag)
root.bind("<ButtonRelease-1>", stop_drag)

# Create a frame to hold label and close button
main_frame = tk.Frame(root, bg="black")
main_frame.pack(fill=tk.BOTH, expand=True)

# Close button in top-right corner
def close_program():
    root.quit()
    root.destroy()

close_btn = tk.Label(
    main_frame,
    text="✕",
    font=("Arial", 14, "bold"),
    fg="gray",
    bg="black",
    cursor="hand2",
    # padx=5,
    # pady=2
)
close_btn.place(relx=1.0, rely=0.0, anchor="ne")
close_btn.bind("<Button-1>", lambda e: close_program())

# Subtitle box sizing (initially full screen width)
BOX_W = MON_W
label = tk.Label(
    main_frame,
    text="",
    font=("Times New Roman", 32, "bold"),
    fg="white",
    bg="black",
    wraplength=BOX_W - 20,
    justify="center",
)
label.pack(padx=12, pady=8)

# Font metrics to compute exact two-line height
_font = tkfont.Font(font=label["font"])
LINE_H = _font.metrics("linespace")
BOX_H = LINE_H * 2 + 2 * 8  # two lines + vertical padding
_last_en_txt = ""  # remember last rendered text to avoid redundant updates
_last_geom = {"w": None, "h": None, "x": None, "y": None}  # avoid geometry churn
POLL_MS = 50  # throttle capture/update to reduce flicker

# Resize handle (bottom-right corner)
resize_handle = tk.Frame(main_frame, bg="gray", width=14, height=14, cursor="size_nw_se")
resize_handle.place(relx=1.0, rely=1.0, anchor="se")

def start_resize(event):
    _resize_data["x"] = event.x_root
    _resize_data["y"] = event.y_root
    _resize_data["w"] = root.winfo_width()
    _resize_data["h"] = root.winfo_height()
    _resize_data["active"] = True

def do_resize(event):
    if not _resize_data["active"]:
        return
    dx = event.x_root - _resize_data["x"]
    dy = event.y_root - _resize_data["y"]
    new_w = max(260, _resize_data["w"] + dx)
    new_h = max(LINE_H + 16, _resize_data["h"] + dy)
    # Update global box width and label wrap
    global BOX_W, BOX_H
    BOX_W = min(MON_W, new_w)
    BOX_H = new_h
    label.config(wraplength=BOX_W - 20)
    # Keep current position while resizing
    root.geometry(f"{BOX_W}x{BOX_H}+{root.winfo_x()}+{root.winfo_y()}")

def stop_resize(event):
    _resize_data["active"] = False

resize_handle.bind("<Button-1>", start_resize)
resize_handle.bind("<B1-Motion>", do_resize)
resize_handle.bind("<ButtonRelease-1>", stop_resize)

#POLL_MS = 10  # capture interval

def move_overlay():
    # Compute desired height based on current text (1 or 2 lines)
    wrap_w = BOX_W - 20
    txt = label.cget("text") or ""
    # One line if it fits within wrap width; else two lines
    desired_lines = 1 if _font.measure(txt) <= wrap_w else 2
    desired_h = LINE_H * desired_lines + 2 * 8

    # Only auto-position if user hasn't moved it manually
    if not _drag_data["user_moved"]:
        root.update_idletasks()
        # Start at full width, docked to bottom of the screen
        x = monitor["left"]
        y = monitor["top"] + MON_H - desired_h - 60
        w, h = BOX_W, desired_h
    else:
        # Keep current position while updating size
        x = root.winfo_x()
        y = root.winfo_y()
        w, h = BOX_W, desired_h

    # Avoid redundant geometry updates to reduce flicker
    if (_last_geom["w"], _last_geom["h"], _last_geom["x"], _last_geom["y"]) != (w, h, x, y):
        root.geometry(f"{w}x{h}+{x}+{y}")
        _last_geom.update({"w": w, "h": h, "x": x, "y": y})

def preprocess(img_bgr):
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGRA2GRAY)
    # For white text on black background, threshold to isolate white text
    # No invert, assume text is white
    _, th = cv2.threshold(gray, 210, 255, cv2.THRESH_BINARY)
    return th

def ocr_text(img_proc):
    import re
    
    # Check for white text on black background: white pixels should be 1-15% of image
    '''
    white_pixels = np.sum(img_proc > 127)
    total_pixels = img_proc.size
    white_ratio = white_pixels / total_pixels
    if white_ratio < 0.005 or white_ratio > 0.1:
        return ""
    '''
    config = "--oem 3 --psm 6"  # assume a uniform line/block of text
    
    # Get data with confidence scores
    data = pytesseract.image_to_data(img_proc, lang="deu", config=config, output_type=pytesseract.Output.DICT)
    
    # Extract text and confidences
    texts = data['text']
    confidences = data['conf']
    
    # Filter out empty strings
    filtered_texts = []
    for text, conf in zip(texts, confidences):
        text = text.strip()
        if text:  # Removed conf check
            filtered_texts.append(text)
    
    if not filtered_texts:
        return ""
    
    txt = ' '.join(filtered_texts)
    # print(f"Raw OCR: '{txt}'")  # Debug
    
    # Remove common OCR artifacts: pipes, underscores, tildes, etc.
    txt = re.sub(r'[|_~`^°»«@&%<>£;#+=\\\/]+', '', txt)
    # print(f"After artifacts: '{txt}'")
    
    # Remove leading/trailing noise: anything that's not alphanumeric or standard punctuation
    txt = re.sub(r'^[^a-zA-ZäöüÄÖÜß"\(\[]+', '', txt)

    txt = re.sub(r'[^a-zA-ZäöüÄÖÜß.!?,;:"\)\]]+$', '', txt)
    # print(f"After leading/trailing: '{txt}'")
    
    # Remove isolated single non-letter characters between words
    txt = re.sub(r'\s+[^a-zA-ZäöüÄÖÜß0-9]\s+', ' ', txt)
    # print(f"After isolated: '{txt}'")
    
    # Clean up excessive whitespace
    txt = ' '.join(txt.split())
    # print(f"After whitespace: '{txt}'")
    
    # Remove prefix before first [
    if '[' in txt:
        bracket_pos = txt.find('[')
        txt = txt[bracket_pos:]
    # print(f"After prefix removal: '{txt}'")
    
    # Remove single-letter words
    words = txt.split()
    filtered_words = [w for w in words if len(w) > 1]
    txt = ' '.join(filtered_words)
    # print(f"After single letters: '{txt}'")
    
    if not txt or len(txt) < 4:  # Minimum 4 characters
        # print("Failed len")
        return ""
    
    # Check for reasonable letter ratio (at least 40% letters)
    letter_count = sum(c.isalpha() for c in txt)
    if letter_count < len(txt) * 0.4:
        # print("Failed letter")
        return ""
    
    # Filter out if too many non-letter, non-space characters (e.g., symbols)
    non_letter_non_space = sum(1 for c in txt if not c.isalpha() and not (c.isspace() or c == ',' or c == '.' or c == '!' or c == '?' or c == ';' or c == ':'))
    if non_letter_non_space > len(txt) * 0.3:
        # print(f"Failed symbols: {non_letter_non_space}/{len(txt)} = {non_letter_non_space/len(txt)}")
        return ""
    
    # Filter out texts with consecutive symbols
    #if re.search(r'[^\w]{3,}', txt):
    #    print("Failed consecutive")
    #    return ""
    
    # Filter out excessive character repetition (e.g., "LLLLLLLL")
    if re.search(r'(.)\1{5,}', txt):  # Same character repeated 6+ times
        # print("Failed repetition")
        return ""
    
    # Filter out lines with too many uppercase letters in a row
    if re.search(r'[A-Z]{12,}', txt):
        return ""
    
    # print("Passed all filters")
    return txt

def translate(txt):
    import re
    if not txt:
        return ""
    try:
        result = translator.translate(txt)
        # Clean up translated output: remove leading/trailing noise
        result = re.sub(r'^[^a-zA-Z0-9"\(\[]+', '', result)
        result = re.sub(r'[^a-zA-Z0-9.!?,;:"\)\]]+$', '', result)
        result = result.strip()
        return result
    except Exception as e:
        return f"[Translation error: {e}]"

# Ensure text fits within exactly two lines for the given box width
def trim_to_two_lines(text: str) -> str:
    if not text:
        return ""
    # Collapse whitespace/newlines to a single space
    text = " ".join(text.split())
    max_pixels = BOX_W * 2
    # Trim by words until measured width fits in two lines
    words = text.split()
    trimmed = []
    for w in words:
        candidate = (" ".join(trimmed + [w])).strip()
        if _font.measure(candidate) <= max_pixels:
            trimmed.append(w)
        else:
            break
    return " ".join(trimmed)

# Mask the overlay window region in the captured image to prevent OCR
def mask_overlay(img_bgra: np.ndarray):
    try:
        # Overlay window geometry in screen coordinates
        ox, oy = root.winfo_x(), root.winfo_y()
        ow, oh = root.winfo_width(), root.winfo_height()

        # Capture region in screen coordinates
        cx, cy = capture_region["left"], capture_region["top"]
        cw, ch = capture_region["width"], capture_region["height"]

        # Intersection rectangle (screen coordinates)
        left = max(cx, ox)
        top = max(cy, oy)
        right = min(cx + cw, ox + ow)
        bottom = min(cy + ch, oy + oh)

        if right > left and bottom > top:
            # Convert to image-relative coordinates
            x0 = left - cx
            y0 = top - cy
            x1 = right - cx
            y1 = bottom - cy
            # Fill with black to hide overlay content from OCR
            img_bgra[y0:y1, x0:x1] = 0
    except Exception:
        # Non-fatal; just skip masking if any geometry is unavailable
        pass

def loop():
    global _last_en_txt
    # Create mss instance inside thread to avoid thread-local storage issues
    with mss.mss() as sct:
        while True:
            # Ensure overlay geometry is updated before capture
            move_overlay()

            img = np.array(sct.grab(capture_region))
            # Hide overlay from OCR by masking its area in the screenshot
            mask_overlay(img)
            proc = preprocess(img)
            de_txt = ocr_text(proc)

            # Only update text if OCR produced something new
            if de_txt:
                # print(f"Detected: {de_txt}")  # Debug
                en_txt = translate(de_txt)
                en_txt = trim_to_two_lines(en_txt)
                # print(f"Translated: {en_txt}")  # Debug
                if en_txt and en_txt != _last_en_txt:
                    label.config(text=en_txt)
                    _last_en_txt = en_txt
                    move_overlay()  # adjust to new text height

            # Throttle loop to reduce redraw frequency/flicker
            time.sleep(POLL_MS / 1000.0)

def start():
    t = threading.Thread(target=loop, daemon=True)
    t.start()
    root.mainloop()

if __name__ == "__main__":
    start()