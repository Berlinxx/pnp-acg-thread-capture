DEFAULT_OUTPUT_ROOT = r"C:\PNP_Captures"
DEFAULT_DIRECTION = "down"
DEFAULT_SCROLL_TICKS = 8
SCROLL_NOTCH_DELAY_SEC = 0.03
DEFAULT_SETTLE_SEC = 0.45
RETRY_BACKOFFS = (0.8, 1.5, 3.0, 3.0)
DIFF_THRESHOLD = 0.005
MAX_IDENTICAL_BEFORE_STOP = 3
MAX_FRAMES = 2000
MIN_FREE_BYTES = 200 * 1024 * 1024
CLOUD_PATH_MARKERS = ("my drive", "google drive", "onedrive", "dropbox", "icloud")

PAPER_SIZES_MM = {
    "A4": (210.0, 297.0),
    "Letter": (215.9, 279.4),
    "Folio (PH Long)": (215.9, 330.2),
    "Legal": (215.9, 355.6),
    "Original": None,
}
DEFAULT_PAPER_SIZE = "A4"
DEFAULT_ORIENTATION = "landscape"
