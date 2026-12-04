"""몽당분필 뚝딱 - local processing backend (images, PDF, HWP, Office)."""

VERSION = "0.3.1"

import os as _os

# Keep OpenCV quiet (must be set before cv2 is imported anywhere).
_os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
