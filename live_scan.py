"""Live webcam PDF417 scanner -> delivery route lookup.

Keys: q = quit
      s = save frame
"""
import csv
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import cv2
import numpy as np
import zxingcpp

from parsers import parse_barcode
from services.route_finder import RouteFinder

# ---------------- Settings ----------------
KML_PATH = "Route Boundary Map.kml"
LOG_PATH = "scan_log.csv"
CAMERA_INDEX = 0
FRAME_WIDTH = 1920
FRAME_HEIGHT = 1080
DECODE_EVERY_N_FRAMES = 1
GEOCODE_DELAY_S = 1.1       # Nominatim asks for max ~1 request/second
RETRY_AFTER_S = 5.0         # retry a failed lookup if the label is rescanned

FAIL_VALUES = {"Address Geocoding Failed", "No Route Found"}

YELLOW, GREEN, RED = (0, 215, 255), (0, 200, 0), (0, 0, 255)  # BGR

# ---------------- Shared state ----------------
route_finder = RouteFinder(KML_PATH)
scans = {}  # tracking number -> info dict
scans_lock = threading.Lock()
executor = ThreadPoolExecutor(max_workers=1)  # one worker keeps requests sequential


def log_scan(tracking, route, seconds):
    """Append one row to the CSV log (tracking, route, seconds only)."""
    new_file = not os.path.exists(LOG_PATH)
    with open(LOG_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(["timestamp", "tracking_number", "route", "seconds_to_route"])
        writer.writerow([datetime.now().isoformat(timespec="seconds"),
                         tracking, route, f"{seconds:.2f}"])


def lookup_route(tracking, recipient, t_detect):
    """Runs on the worker thread so the video never blocks on the network."""
    try:
        route = route_finder.get_route_code(recipient)
    except Exception as e:  # network timeouts, geocoder errors, etc.
        route = f"Lookup error ({type(e).__name__})"

    elapsed = time.perf_counter() - t_detect
    ok = route not in FAIL_VALUES and not route.startswith("Lookup error")

    with scans_lock:
        scans[tracking].update(
            status="done", route=route, ok=ok,
            elapsed=elapsed, finished_at=time.perf_counter())
    print(f"[{tracking}] {recipient.get('name')} -> {route} ({elapsed:.1f}s)")
    if ok:
        log_scan(tracking, route, elapsed)

    time.sleep(GEOCODE_DELAY_S)  # respect the rate limit before the next lookup


def handle_barcode(barcode):
    """Parse a decoded barcode and start a lookup if it's new. Returns its key."""
    parsed = parse_barcode(barcode.text)
    if "error" in parsed:
        return None

    recipient = parsed.get("recipient", {})
    tracking = parsed.get("package", {}).get("tracking_number") or barcode.text[:30]
    now = time.perf_counter()

    with scans_lock:
        existing = scans.get(tracking)
        should_start = existing is None or (
                existing["status"] == "done"
                and not existing["ok"]
                and now - existing["finished_at"] > RETRY_AFTER_S
        )
        if should_start:
            scans[tracking] = {
                "status": "pending", "route": None, "ok": False,
                "name": recipient.get("name"),
                "address": f"{recipient.get('street')}, {recipient.get('city')}",
                "elapsed": None, "finished_at": 0.0,
            }
    if should_start:
        executor.submit(lookup_route, tracking, recipient, now)
    return tracking


def draw_label(frame, text, origin, color):
    """Draw text with a filled background so it's readable on any image."""
    font, scale, thick = cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2
    (w, h), base = cv2.getTextSize(text, font, scale, thick)
    x, y = origin
    y = max(y, h + 10)
    cv2.rectangle(frame, (x, y - h - 6), (x + w + 8, y + base), color, -1)
    cv2.putText(frame, text, (x + 4, y - 2), font, scale, (0, 0, 0), thick)


def draw_barcode(frame, barcode, tracking):
    p = barcode.position
    pts = np.array([[p.top_left.x, p.top_left.y], [p.top_right.x, p.top_right.y],
                    [p.bottom_right.x, p.bottom_right.y], [p.bottom_left.x, p.bottom_left.y]],
                   np.int32)

    with scans_lock:
        info = dict(scans[tracking]) if tracking in scans else None

    if info is None or info["status"] == "pending":
        color, text = YELLOW, "Looking up route..."
    elif info["ok"]:
        color, text = GREEN, f"Route: {info['route']}  ({info['elapsed']:.1f}s)"
    else:
        color, text = RED, info["route"]

    cv2.polylines(frame, [pts], True, color, 3)
    top = int(pts[:, 1].min()) - 12
    left = int(pts[:, 0].min())
    draw_label(frame, text, (left, top), color)
    if info and info["name"]:
        draw_label(frame, f"{info['name']} - {info['address']}", (left, top + 34), color)


def main():
    cap = cv2.VideoCapture(CAMERA_INDEX)
    if not cap.isOpened():
        raise SystemExit(f"Could not open camera {CAMERA_INDEX}. Try another CAMERA_INDEX.")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
    cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)  # ignored by cameras without autofocus
    actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print(f"Camera resolution: {actual_w}x{actual_h}")

    frame_count = 0
    saved_count = 0
    current = []  # (barcode, tracking) pairs from the last decode

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                print("Camera frame not received; stopping.")
                break

            raw_frame = frame.copy()  # unannotated copy, used by the 's' key
            frame_count += 1
            if frame_count % DECODE_EVERY_N_FRAMES == 0:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                current = []
                for barcode in zxingcpp.read_barcodes(
                        gray, formats=zxingcpp.BarcodeFormat.PDF417, try_rotate=True):
                    tracking = handle_barcode(barcode)
                    if tracking:
                        current.append((barcode, tracking))

            for barcode, tracking in current:
                draw_barcode(frame, barcode, tracking)

            with scans_lock:
                total = len(scans)
                recent = list(scans.items())[-5:]
            draw_label(frame, f"Packages scanned: {total}   |   s = save frame   |   q = quit",
                       (10, 30), (255, 255, 255))

            # Persistent results panel: stays visible after the barcode leaves the frame
            y = 70
            for tracking, info in reversed(recent):
                if info["status"] == "pending":
                    color, text = YELLOW, f"{tracking}: looking up..."
                elif info["ok"]:
                    color, text = GREEN, f"{tracking}: {info['route']}"
                else:
                    color, text = RED, f"{tracking}: {info['route']}"
                draw_label(frame, text, (10, y), color)
                y += 36

            cv2.imshow("Shipping Label Scanner", frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key == ord("s"):
                saved_count += 1
                name = f"debug_frame_{saved_count}.png"
                cv2.imwrite(name, raw_frame)
                print(f"Saved {name} (unannotated frame)")
    finally:
        cap.release()
        cv2.destroyAllWindows()
        executor.shutdown(wait=False)


if __name__ == "__main__":
    main()