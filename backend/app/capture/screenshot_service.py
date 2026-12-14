from datetime import datetime
from hashlib import sha1
from pathlib import Path

import cv2
import mss
import numpy as np


class ScreenshotService:
    # De-dupe state lives on the CLASS, not the instance.
    #
    # The capture loop, the OCR requeue path and the Process Monitor's step
    # executor all construct this service independently. With a per-instance
    # ``last_hash`` every new instance started at "" and the identical-frame
    # skip never triggered across them - each caller happily re-stored the
    # same screen and re-queued OCR for it.
    last_hash = ""

    def __init__(self, storage_root: str = "data/screenshots"):
        self.storage_root = Path(storage_root)
        self.storage_root.mkdir(parents=True, exist_ok=True)

    def capture(self, session_id: int):
        session_dir = self.storage_root / str(session_id)
        session_dir.mkdir(parents=True, exist_ok=True)

        with mss.mss() as screen_capture:
            monitor = screen_capture.monitors[1]
            raw = screen_capture.grab(monitor)

        frame = np.array(raw)
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
        height, width = frame.shape[:2]

        max_width = 1280
        if width > max_width:
            scale = max_width / width
            frame = cv2.resize(frame, (max_width, int(height * scale)), interpolation=cv2.INTER_AREA)
            height, width = frame.shape[:2]

        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
        if not ok:
            return None

        image_bytes = encoded.tobytes()
        image_hash = sha1(image_bytes).hexdigest()
        if image_hash == ScreenshotService.last_hash:
            return None

        ScreenshotService.last_hash = image_hash
        filename = f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.jpg"
        file_path = session_dir / filename
        file_path.write_bytes(image_bytes)

        # Maintain single dedicated live preview buffer for Live Activity Feed
        live_preview = self.storage_root / "live_preview.jpg"
        try:
            live_preview.write_bytes(image_bytes)
        except Exception:
            pass

        return {
            "file_path": str(file_path),
            "image_hash": image_hash,
            "width": width,
            "height": height,
        }
