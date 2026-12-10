import json
import hashlib
import math
from functools import lru_cache
import os
import platform
import re
import shutil
import uuid
from datetime import datetime
import queue
import statistics
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import colorchooser, filedialog, font as tkfont, messagebox, simpledialog, ttk

import imageio_ffmpeg
import numba
import numpy as np
from numba import njit, prange
from PIL import GifImagePlugin, Image, ImageColor, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageTk
from random_generators import DEFAULT_RANDOM_GENERATOR, create_random_generator
from pixel_audio import (
    AUDIO_SAMPLE_RATE,
    DEFAULT_PIXEL_SCAN_RATE,
    PIXEL_SCAN_RATE_OPTIONS,
    PixelAudioPlayback,
    normalize_pixel_scan_rate,
    grayscale_pixels_to_pcm16,
    rgb_to_grayscale_values,
)
from pixel_audio_export import (
    PixelAudioExportCancelled,
    export_pixel_audio_file,
    estimate_export_frames,
    maximum_export_duration_minutes,
)
from voxel3d import (
    MAX_RENDERED_VOXELS,
    VOXEL_OBJECT_SHAPES,
    VOXEL_PIXEL_SHAPES,
    VOXEL_SIZE_OPTIONS,
    OBJECT_BOUNDARY_FRACTION,
    DEFAULT_VOXEL_PREFERENCES,
    generate_voxel_scene,
    recolor_voxel_scene,
    apply_black_pixel_distribution_to_voxel_scene,
    render_voxel_scene,
    maximum_zoom_for_scene,
    load_voxel_preferences,
    save_voxel_preferences,
    normalize_voxel_preferences,
    warm_up_cube_rasterizer,
    classify_rotation_axis,
    rotation_matrix,
    axis_rotation_matrix,
    apply_world_axis_rotation,
    orientation_matrix_to_euler,
    view_orientation_matrix,
)

try:
    import pyopencl as cl
    OPENCL_IMPORT_ERROR = None
except Exception as _opencl_import_exc:
    # CPU-only machines can still run the application; explicit GPU selection
    # reports a clear diagnostic, while Automatic mode uses the Numba CPU.
    cl = None
    OPENCL_IMPORT_ERROR = f"{type(_opencl_import_exc).__name__}: {_opencl_import_exc}"

try:
    import ttkbootstrap
except ImportError:  # GUI startup reports a clear message if themes are unavailable.
    ttkbootstrap = None


class VideoExportCancelled(Exception):
    """Raised internally when the user cancels an active video export."""


class GIFFrameRateSwitch(ttk.Frame):
    """A visible two-position toggle for selecting 25 FPS or 50 FPS GIF output."""

    def __init__(self, master, variable, colors, **kwargs):
        super().__init__(master, **kwargs)
        self.variable = variable
        self.colors = colors
        self.canvas = tk.Canvas(
            self,
            width=54,
            height=28,
            highlightthickness=0,
            bd=0,
            takefocus=True,
            cursor="hand2",
        )
        self.canvas.pack(side="left")
        self.value_label = ttk.Label(self, anchor="w")
        self.value_label.pack(side="left", padx=(6, 0))

        for widget in (self.canvas, self.value_label):
            widget.bind("<Button-1>", self._on_click, add="+")
            widget.bind("<Enter>", self._on_enter, add="+")
            widget.bind("<Leave>", self._on_leave, add="+")
        self.canvas.bind("<space>", self._on_key, add="+")
        self.canvas.bind("<Return>", self._on_key, add="+")
        self._trace_id = self.variable.trace_add("write", self._on_variable_change)
        self._draw()

    def _selected_fps(self):
        try:
            value = int(self.variable.get())
        except (TypeError, ValueError, tk.TclError):
            value = GIF_DEFAULT_FPS
        return value if value in GIF_FPS_OPTIONS else GIF_DEFAULT_FPS

    def _draw(self):
        """Draw a pill-shaped track and a movable thumb, then show the value."""
        try:
            fps = self._selected_fps()
            background = getattr(self.colors, "bg", "#f0f0f0")
            track_color = (
                getattr(self.colors, "primary", "#2874a6")
                if fps == 50
                else getattr(self.colors, "secondary", "#64748b")
            )
            self.canvas.configure(background=background)
            self.canvas.delete("all")
            # Rounded track: two end caps joined by a center rectangle.
            self.canvas.create_oval(2, 4, 22, 24, fill=track_color, outline=track_color)
            self.canvas.create_oval(32, 4, 52, 24, fill=track_color, outline=track_color)
            self.canvas.create_rectangle(12, 4, 42, 24, fill=track_color, outline=track_color)
            # The thumb moves left for 25 FPS and right for 50 FPS.
            thumb_x = 5 if fps == 25 else 33
            self.canvas.create_oval(
                thumb_x, 6, thumb_x + 16, 22,
                fill="#ffffff", outline="#ffffff", width=1,
            )
            self.value_label.configure(
                text=f"{fps} FPS",
                foreground=getattr(self.colors, "fg", "#202020"),
            )
        except tk.TclError:
            # A trace can fire during dialog teardown; a destroyed widget is harmless.
            pass

    def _on_variable_change(self, *_args):
        self._draw()

    def _on_click(self, _event=None):
        self.invoke()
        try:
            self.canvas.focus_set()
        except tk.TclError:
            pass
        return "break"

    def _on_key(self, _event=None):
        self.invoke()
        return "break"

    def _on_enter(self, _event=None):
        try:
            self.canvas.configure(cursor="hand2")
        except tk.TclError:
            pass

    def _on_leave(self, _event=None):
        try:
            self.canvas.configure(cursor="hand2")
        except tk.TclError:
            pass

    def invoke(self):
        """Toggle between the two supported GIF frame rates."""
        current = self._selected_fps()
        self.variable.set(50 if current == 25 else 25)
        return self.variable.get()

    def set_theme_colors(self, colors):
        """Refresh switch colors after the application theme changes."""
        self.colors = colors
        self._draw()

    def destroy(self):
        trace_id = getattr(self, "_trace_id", None)
        if trace_id:
            try:
                self.variable.trace_remove("write", trace_id)
            except (tk.TclError, ValueError):
                pass
            self._trace_id = None
        super().destroy()


class VideoExportControl:
    """Thread-safe cancellation token that can also stop the active FFmpeg process."""

    def __init__(self):
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._process = None

    @property
    def cancelled(self):
        return self._event.is_set()

    def check(self):
        if self.cancelled:
            raise VideoExportCancelled("Video export cancelled by user.")

    def attach_process(self, process):
        with self._lock:
            self._process = process
            should_terminate = self._event.is_set()
        if should_terminate:
            self._terminate_process(process)

    def detach_process(self, process=None):
        with self._lock:
            if process is None or self._process is process:
                self._process = None

    @staticmethod
    def _terminate_process(process):
        try:
            if process is not None and process.poll() is None:
                process.terminate()
        except (OSError, ProcessLookupError):
            pass

    def cancel(self):
        """Signal cancellation and terminate FFmpeg to unblock any pipe write."""
        self._event.set()
        with self._lock:
            process = self._process
        self._terminate_process(process)


def _cleanup_video_process(process, timeout=5):
    """Terminate/reap FFmpeg and close its streams without leaking handles."""
    if process is None:
        return
    try:
        if process.poll() is None:
            process.terminate()
        # Always wait, even when poll() reports an exit code, so the OS has
        # fully reaped the child and released its output-file handle.
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=timeout)
    except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=timeout)
        except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
            pass
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(process, stream_name, None)
        try:
            if stream is not None and not stream.closed:
                stream.close()
        except (OSError, ValueError):
            pass


def _remove_incomplete_video_file(output_path, retries=40, delay=0.25):
    """Reliably remove a cancelled/failed MP4 after FFmpeg releases its handle.

    Windows can briefly keep the just-closed output locked by the process
    teardown, antivirus scanning or thumbnail/indexing services. Retry sharing
    violations and clear the read-only attribute before giving up. Returns
    (removed, error_text) so the GUI never claims deletion succeeded falsely.
    """
    if not output_path:
        return True, None
    path = os.path.abspath(os.fspath(output_path))
    last_error = None
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            if not os.path.exists(path):
                return True, None
            try:
                # On Windows this also clears a read-only file attribute.
                os.chmod(path, 0o666)
            except OSError:
                pass
            os.remove(path)
            return True, None
        except FileNotFoundError:
            return True, None
        except OSError as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(max(0.0, float(delay)))
    try:
        still_exists = os.path.exists(path)
    except OSError:
        still_exists = True
    if not still_exists:
        return True, None
    return False, str(last_error or "The incomplete video file still exists.")


IMAGE_MAX_SIDE = 20000
IMAGE_MAX_PIXELS = 100_000_000
VIDEO_MAX_PIXELS_H264 = 8_294_400  # Application limit: 3840 × 2160 (4K UHD)
VIDEO_MAX_PIXELS_HEVC = 35_651_584  # HEVC Level 6.x maximum luma picture size (8K UHD class)
# Backward-compatible alias for code/tests that mean the original H.264 limit.
VIDEO_MAX_PIXELS = VIDEO_MAX_PIXELS_H264
VIDEO_FPS_OPTIONS = (30, 60, 120)
COLOR_DEPTH_OPTIONS = (1, 2, 4, 8, 16, 24)
VIDEO_DEFAULT_FPS = 60
VIDEO_DEFAULT_SECONDS = 10
VIDEO_MIN_SECONDS = 1
VIDEO_MAX_SECONDS = 60
VIDEO_DEFAULT_BITRATE_KBPS = 200000  # Default fixed target for other resolutions
VIDEO_1080P_BITRATE_KBPS = 200000
VIDEO_4K_BITRATE_KBPS = 300000
# Random Pixel 2x2–32x32 exports encoded with CPU H.264 use a higher fixed
# target to reduce visible quantization/pulsing seen at 1080p120.
VIDEO_RANDOM_PIXEL_CPU_H264_DOUBLED_BITRATE_KBPS = 300000
RANDOM_1X1_VIDEO_MAX_WIDTH = 1920
RANDOM_1X1_VIDEO_MAX_HEIGHT = 1080


def default_export_filename(source_type, extension, sequence_number=None):
    """Return the concise export filename, optionally with a sequence suffix."""
    normalized_source = str(source_type or "random").strip().lower()
    if normalized_source in {"fractal", "fractal_animation", "fractal_animation_studio"}:
        stem = "random fractal"
    elif normalized_source in {"3d", "voxel3d", "3d_pixel"}:
        stem = "random 3d pixel"
    else:
        stem = "random pixel"
    suffix = str(extension or "").strip()
    if suffix and not suffix.startswith("."):
        suffix = "." + suffix
    sequence_suffix = ""
    if sequence_number is not None:
        if isinstance(sequence_number, bool) or int(sequence_number) < 1:
            raise ValueError("Export sequence numbers must be positive integers.")
        sequence_suffix = f"-{int(sequence_number)}"
    return f"{stem}{sequence_suffix}{suffix}"


def random_video_export_resolution_limit_message(source_type, pixel_size, width, height):
    """Explain the 1080p ceiling for full-resolution random-pixel video only.

    This restriction is deliberately export-specific: it does not limit PNG
    output, random-image generation itself, or any Fractal Generator export.
    """
    try:
        is_random_1x1 = (
            str(source_type).strip().lower() == "random"
            and int(pixel_size) == 1
        )
        width = int(width)
        height = int(height)
    except (TypeError, ValueError):
        return None
    if not is_random_1x1:
        return None
    if width <= RANDOM_1X1_VIDEO_MAX_WIDTH and height <= RANDOM_1X1_VIDEO_MAX_HEIGHT:
        return None
    return (
        "Random Pixel video export with 1×1 pixel doubling is limited to "
        "1920 × 1080. Higher resolutions create extremely complex, rapidly "
        "changing frames that can overwhelm video encoders and make playback "
        "unreliable in media players. Reduce the image resolution or increase "
        "pixel doubling to 2×2 or higher. This restriction does not apply to "
        "Fractal Generator video exports or PNG images."
    )


def _video_bitrate_for_resolution(width, height, requested_bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS):
    """Return the fixed target bitrate for the requested output resolution.

    The 1080p and 4K profiles are resolution-based, not frame-rate-based, so
    the same target is used at 30, 60 and 120 FPS and for CPU/NVENC encoders.
    Other resolutions retain the caller's requested/default bitrate.
    """
    try:
        dimensions = tuple(sorted((int(width), int(height)), reverse=True))
        requested = int(requested_bitrate_kbps)
    except (TypeError, ValueError):
        return int(requested_bitrate_kbps)
    if dimensions == (3840, 2160):
        return VIDEO_4K_BITRATE_KBPS
    if dimensions == (1920, 1080):
        return VIDEO_1080P_BITRATE_KBPS
    return requested


def _random_pixel_cpu_h264_bitrate_kbps(pixel_size, encoder_info, requested_bitrate_kbps):
    """Raise only Random Pixel doubled CPU H.264 exports to 300 Mbit/s.

    The observed artifacting was limited to 2x2/3x3 Random Pixel exports using
    libx264. GPU H.264, both HEVC encoders, 1x1 quality mode, and fractal video
    exports retain their existing bitrate policies.
    """
    try:
        pixel_size = int(pixel_size)
        requested = int(requested_bitrate_kbps)
    except (TypeError, ValueError):
        return int(requested_bitrate_kbps)
    if not 2 <= pixel_size <= 32 or not isinstance(encoder_info, dict):
        return requested
    encoder = str(encoder_info.get("encoder", "")).strip().lower()
    codec_key = str(encoder_info.get("codec_key", "")).strip().lower()
    if not codec_key:
        codec_key = "h264" if encoder in ("libx264", "h264_nvenc") else "hevc"
    if encoder == "libx264" and codec_key == "h264":
        return VIDEO_RANDOM_PIXEL_CPU_H264_DOUBLED_BITRATE_KBPS
    return requested


def _random_video_uses_quality_mode(pixel_size, width=None, height=None):
    """Use constant-quality encoding for every full-resolution 1x1 export.

    At 1x1, every output pixel is independently generated and the video has
    very high spatial and temporal detail. Fixed bitrate targets can cause
    visible artifacts, so 1x1 always uses the codec-specific quality mode,
    including at the 1080p and 4K bitrate-profile resolutions. Pixel-doubled
    exports (2x2 and above) continue using the fixed bitrate profiles.

    Width and height remain accepted for compatibility and are used by the
    codec-specific quality-mode VBV limits later in the pipeline.
    """
    try:
        return int(pixel_size) == 1
    except (TypeError, ValueError):
        return str(pixel_size).strip().lower() in ("1", "1x1")


VIDEO_QUALITY_MODE_QP = 12  # H.264 quality level used by NVENC CQ / x264 CRF
VIDEO_H264_QUALITY_MODE_DEFAULT_MAXRATE_KBPS = 500_000  # 500 Mbit/s peak ceiling for all 1x1 resolutions
VIDEO_H264_QUALITY_MODE_4K120_AVG_TARGET_KBPS = 450_000  # 450 Mbit/s target, 500 Mbit/s peak at 4K120
VIDEO_H264_QUALITY_MODE_VBV_BUFFER_KBPS = 1_000_000  # Two-second VBV buffer for non-4K120 quality mode
VIDEO_H264_4K120_CBR_BITRATE_KBPS = 500_000  # Strict 500 Mbit/s CBR for random 4K120 H.264
VIDEO_H264_4K120_CBR_BUFFER_KBPS = 500_000  # One-second VBV buffer for 4K120 CBR
VIDEO_H264_QUALITY_MODE_GOP_SECONDS = 10  # Avoid all-I-frame bitrate spikes on random 1x1 video
# Backward-compatible alias: 4K now uses the same 500 Mbit/s ceiling as every resolution.
VIDEO_H264_QUALITY_MODE_4K_MAXRATE_KBPS = VIDEO_H264_QUALITY_MODE_DEFAULT_MAXRATE_KBPS
VIDEO_HEVC_QUALITY_MODE_CQ = 20  # Higher HEVC CQ reduces oversized 1x1 random-noise files
VIDEO_HEVC_QUALITY_MODE_MAXRATE_KBPS = 500_000  # 500 Mbit/s ceiling for 1x1 HEVC at all resolutions
VIDEO_CODEC_OPTIONS = ("H.264", "H.265/HEVC")
VIDEO_DEFAULT_CODEC = "H.264"
VIDEO_MAX_ROTATION_DEGREES = 720
GIF_WIDTH = 384
GIF_HEIGHT = 216
GIF_DEFAULT_RESOLUTION = (GIF_WIDTH, GIF_HEIGHT)
GIF_RESOLUTION_OPTIONS = (
    (32, 24),
    (64, 48),
    (96, 64),
    (128, 96),
    (160, 128),
    (256, 192),
    (320, 200),
    (192, 108),
    (384, 216),
    (400, 300),
    (512, 384),
    (640, 360),
    (640, 480),
)
GIF_MIN_SECONDS = 1
GIF_MAX_SECONDS = 30
GIF_DEFAULT_SECONDS = 5
GIF_FPS_OPTIONS = (25, 50)
GIF_DEFAULT_FPS = 25
PROJECT_URL = "https://github.com/KastriotH/pixel-generator"
ITCH_URL = "https://kastrioth.itch.io/creative-procedural-graphics-application"

# Independent probability distributions for variable pixel dimensions. Values
# are integer percentages for pixel lengths 1, 2, 3 and 4, respectively.
DEFAULT_PIXEL_WIDTH_PROBABILITIES = (25, 25, 25, 25)
DEFAULT_PIXEL_HEIGHT_PROBABILITIES = (25, 25, 25, 25)
_PIXEL_WIDTH_PROBABILITIES = DEFAULT_PIXEL_WIDTH_PROBABILITIES
_PIXEL_HEIGHT_PROBABILITIES = DEFAULT_PIXEL_HEIGHT_PROBABILITIES
BLACK_PIXEL_PERCENT_OPTIONS = (0, 10, 20, 30, 40, 50)
DEFAULT_BLACK_PIXEL_PERCENT = 0

# ttkbootstrap 2.2.x provides 15 curated theme families in light/dark pairs.
# Keep the family catalog explicit so the menu always exposes exactly 30 themes.
THEME_FAMILIES = (
    ("Bootstrap", "bootstrap"),
    ("PyData", "pydata"),
    ("Nord", "nord"),
    ("Solarized", "solarized"),
    ("Catppuccin", "catppuccin"),
    ("Gruvbox", "gruvbox"),
    ("Dracula", "dracula"),
    ("Tokyo Night", "tokyo-night"),
    ("One", "one"),
    ("Everforest", "everforest"),
    ("Vapor", "vapor"),
    ("Minty", "minty"),
    ("Pulse", "pulse"),
    ("United", "united"),
    ("Sandstone", "sandstone"),
)
THEME_MODES = ("light", "dark")
BUILTIN_THEME_NAMES = tuple(
    f"{family}-{mode}"
    for _label, family in THEME_FAMILIES
    for mode in THEME_MODES
)
DEFAULT_THEME = "nord-dark"

# Available escape-time fractal families. The default preserves the original
# randomized Mandelbrot generator; the others use the same color-depth and
# preview pipeline.
FRACTAL_TYPE_OPTIONS = (
    "Mandelbrot",
    "Julia Set",
    "Burning Ship",
    "Tricorn (Mandelbar)",
    "Multibrot (Power 3)",
    "Celtic Mandelbrot",
    "Phoenix",
)
DEFAULT_FRACTAL_TYPE = "Mandelbrot"

RENDERING_MODE_OPTIONS = ("Automatic", "CPU", "GPU")
DEFAULT_RENDERING_MODE = "CPU"
OPENCL_TUNING_VERSION = 2
OPENCL_BENCH_ITERATIONS = 128
OPENCL_BENCH_REPEATS = 3
OPENCL_GPU_CHUNK_ROWS = 256
_OPENCL_RENDERER_CACHE = {}
_OPENCL_RENDERER_LOCK = threading.Lock()
_RENDER_BACKEND_TUNING_LOCK = threading.Lock()

# Automatic Numba thread tuning. Calibration is done once per CPU/Numba
# configuration and saved in the user's settings directory. Numba's thread
# mask is thread-local, so the selected count is applied inside every image
# worker thread immediately before fractal rendering.
NUMBA_THREAD_TUNING_VERSION = 1
NUMBA_TUNING_BENCH_WIDTH = 1024
NUMBA_TUNING_BENCH_ROWS = 48  # Match the production renderer's row chunk size.
NUMBA_TUNING_BENCH_ITERATIONS = 96
NUMBA_TUNING_BENCH_REPEATS = 2
_NUMBA_THREAD_TUNING_LOCK = threading.Lock()

# Practical preset list for common 4:3, 16:9 and 21:9-class ultrawide formats.
# Each entry is (menu label, width, height). A literal infinite list of all
# mathematically possible dimensions cannot fit in a dropdown, so this offers
# common display sizes plus several larger exact-ratio options.
IMAGE_RESOLUTION_PRESETS = (
    # 4:3
    ("4:3 — 320 × 240", 320, 240),
    ("4:3 — 400 × 300", 400, 300),
    ("4:3 — 480 × 360", 480, 360),
    ("4:3 — 640 × 480", 640, 480),
    ("4:3 — 800 × 600", 800, 600),
    ("4:3 — 1024 × 768", 1024, 768),
    ("4:3 — 1152 × 864", 1152, 864),
    ("4:3 — 1280 × 960", 1280, 960),
    ("4:3 — 1400 × 1050", 1400, 1050),
    ("4:3 — 1600 × 1200", 1600, 1200),
    ("4:3 — 1920 × 1440", 1920, 1440),
    ("4:3 — 2048 × 1536", 2048, 1536),
    ("4:3 — 2560 × 1920", 2560, 1920),
    ("4:3 — 3200 × 2400", 3200, 2400),
    ("4:3 — 3840 × 2880", 3840, 2880),
    ("4:3 — 4096 × 3072", 4096, 3072),
    # 16:9
    ("16:9 — 640 × 360", 640, 360),
    ("16:9 — 800 × 450", 800, 450),
    ("16:9 — 960 × 540", 960, 540),
    ("16:9 — 1280 × 720", 1280, 720),
    ("16:9 — 1600 × 900", 1600, 900),
    ("16:9 — 1920 × 1080", 1920, 1080),
    ("16:9 — 2048 × 1152", 2048, 1152),
    ("16:9 — 2560 × 1440", 2560, 1440),
    ("16:9 — 2880 × 1620", 2880, 1620),
    ("16:9 — 3200 × 1800", 3200, 1800),
    ("16:9 — 3840 × 2160", 3840, 2160),
    ("16:9 — 4096 × 2304", 4096, 2304),
    ("16:9 — 5120 × 2880", 5120, 2880),
    ("16:9 — 7680 × 4320", 7680, 4320),
    # 21:9 ultrawide class: common display resolutions plus exact 7:3 sizes.
    ("21:9 — 1920 × 800", 1920, 800),
    ("21:9 — 840 × 360", 840, 360),
    ("21:9 — 1050 × 450", 1050, 450),
    ("21:9 — 1260 × 540", 1260, 540),
    ("21:9 — 1400 × 600", 1400, 600),
    ("21:9 — 1680 × 720", 1680, 720),
    ("21:9 — 1890 × 810", 1890, 810),
    ("21:9 — 2100 × 900", 2100, 900),
    ("21:9 — 2240 × 960", 2240, 960),
    ("21:9 — 2520 × 1080", 2520, 1080),
    ("21:9 — 2560 × 1080", 2560, 1080),
    ("21:9 — 2800 × 1200", 2800, 1200),
    ("21:9 — 2940 × 1260", 2940, 1260),
    ("21:9 — 3360 × 1440", 3360, 1440),
    ("21:9 — 3440 × 1440", 3440, 1440),
    ("21:9 — 3780 × 1620", 3780, 1620),
    ("21:9 — 3840 × 1600", 3840, 1600),
    ("21:9 — 4200 × 1800", 4200, 1800),
    ("21:9 — 4480 × 1920", 4480, 1920),
    ("21:9 — 5040 × 2160", 5040, 2160),
    ("21:9 — 5120 × 2160", 5120, 2160),
    ("21:9 — 5600 × 2400", 5600, 2400),
    ("21:9 — 6720 × 2880", 6720, 2880),
)
IMAGE_RESOLUTION_LABELS = tuple(item[0] for item in IMAGE_RESOLUTION_PRESETS)
IMAGE_RESOLUTION_LOOKUP = {
    label: (width, height)
    for label, width, height in IMAGE_RESOLUTION_PRESETS
}
DEFAULT_IMAGE_RESOLUTION = (1920, 1080)
# Keep a sensible minimum width, then scale the studio workspace to the
# available monitor width. Output resolution controls rendering, not the UI.
DEFAULT_MAIN_WINDOW_WIDTH = 1450
MAIN_WINDOW_WIDTH_FILL_RATIO = 0.95
MAIN_WINDOW_HEIGHT_FILL_RATIO = 0.95
DEFAULT_IMAGE_RESOLUTION_LABEL = "16:9 — 1920 × 1080"


def normalize_image_resolution(value):
    """Resolve a dropdown label to a supported (width, height) preset."""
    if isinstance(value, str):
        try:
            return IMAGE_RESOLUTION_LOOKUP[value]
        except KeyError as exc:
            raise ValueError(f"Unsupported image resolution: {value!r}") from exc
    if isinstance(value, (tuple, list)) and len(value) == 2:
        width, height = value
        if (width, height) in IMAGE_RESOLUTION_LOOKUP.values():
            return int(width), int(height)
    raise ValueError(f"Unsupported image resolution: {value!r}")


def get_window_position_path():
    """Return a per-user location for the saved main-window coordinates."""
    if os.name == "nt":
        base_dir = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
    else:
        base_dir = os.environ.get(
            "XDG_CONFIG_HOME", os.path.join(os.path.expanduser("~"), ".config")
        )
    return os.path.join(base_dir, "RandomPixelGenerator", "window_position.json")


def get_pixel_length_probabilities_path():
    """Return the per-user JSON file for independent pixel width/height probabilities."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "pixel_length_probabilities.json"
    )


def get_black_pixel_distribution_path():
    """Return the per-user path for the Random Pixel black-pixel percentage."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "black_pixel_distribution.json"
    )


def normalize_black_pixel_percentage(value):
    """Validate a supported 0–50% black-pixel setting in 10% increments."""
    if isinstance(value, bool):
        raise ValueError("Black pixel distribution must be between 0% and 50% in 10% steps.")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Black pixel distribution must be numeric.") from exc
    if not math.isfinite(numeric):
        raise ValueError("Black pixel distribution must be finite.")
    rounded = int(round(numeric / 10.0) * 10)
    if rounded not in BLACK_PIXEL_PERCENT_OPTIONS or abs(numeric - rounded) > 1e-6:
        raise ValueError("Black pixel distribution must be 0%, 10%, 20%, 30%, 40% or 50%.")
    return rounded


def load_black_pixel_percentage(path=None):
    """Load the saved black-pixel percentage, defaulting safely to 0%."""
    path = path or get_black_pixel_distribution_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            settings = json.load(stream)
        return normalize_black_pixel_percentage(settings.get("percentage", DEFAULT_BLACK_PIXEL_PERCENT))
    except (OSError, ValueError, TypeError, AttributeError):
        return DEFAULT_BLACK_PIXEL_PERCENT


def save_black_pixel_percentage(percentage, path=None):
    """Persist the black-pixel percentage atomically."""
    percentage = normalize_black_pixel_percentage(percentage)
    path = os.fspath(path or get_black_pixel_distribution_path())
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as stream:
            json.dump({"percentage": percentage}, stream, indent=2)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def _sample_black_pixel_mask(shape, percentage, rng):
    """Create an independent per-pixel black-selection mask for a logical grid."""
    percentage = normalize_black_pixel_percentage(percentage)
    height, width = (int(shape[0]), int(shape[1]))
    if height < 1 or width < 1:
        raise ValueError("Black-pixel mask dimensions must be positive.")
    if percentage == 0:
        return np.zeros((height, width), dtype=bool)
    # uint8 random draws avoid a large float64 temporary at high resolutions.
    return rng.integers(0, 100, size=(height, width), dtype=np.uint8) < percentage


def _prepare_palette_for_black_distribution(palette):
    """Reserve exactly one black entry and keep every other active palette entry nonblack."""
    colors = np.asarray(palette, dtype=np.uint8).copy()
    if colors.ndim != 2 or colors.shape[1] != 3 or not 2 <= len(colors) <= 256:
        raise ValueError("Black-pixel palette must contain 2–256 RGB colors.")
    black_entries = np.flatnonzero(np.all(colors == 0, axis=1))
    if black_entries.size:
        black_index = int(black_entries[0])
    else:
        black_index = len(colors) - 1
        colors[black_index] = (0, 0, 0)
    nonblack_indices = np.flatnonzero(~np.all(colors == 0, axis=1))
    if nonblack_indices.size == 0:
        fallback_index = 0 if black_index != 0 else 1
        colors[fallback_index] = (255, 255, 255)
        nonblack_indices = np.asarray([fallback_index], dtype=np.int64)
    # Duplicate black entries would otherwise create uncontrolled black pixels.
    replacement_color = colors[int(nonblack_indices[0])].copy()
    for duplicate_index in black_entries:
        if int(duplicate_index) != black_index:
            colors[int(duplicate_index)] = replacement_color
    nonblack_indices = np.flatnonzero(~np.all(colors == 0, axis=1))
    nonblack_indices = nonblack_indices[nonblack_indices != black_index]
    return colors, black_index, np.ascontiguousarray(nonblack_indices, dtype=np.int64)


def apply_black_pixel_distribution_to_rgb_grid(rgb_grid, percentage, rng=None):
    """Force the selected random share of an RGB pixel grid to pure black."""
    percentage = normalize_black_pixel_percentage(percentage)
    array = np.asarray(rgb_grid, dtype=np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError("Black-pixel distribution requires an H×W×3 RGB grid.")
    if percentage == 0:
        return np.ascontiguousarray(array)
    rng = create_random_generator() if rng is None else rng
    result = np.ascontiguousarray(array.copy())
    mask = _sample_black_pixel_mask(result.shape[:2], percentage, rng)
    # Any naturally occurring black values are remapped so the chosen rate
    # controls the actual black-pixel share rather than adding to random blacks.
    existing_black = np.all(result == 0, axis=2) & ~mask
    result[existing_black] = (255, 255, 255)
    result[mask] = (0, 0, 0)
    return result


def apply_black_pixel_distribution_to_image(
    image, percentage, rng=None, pixel_size=1, depth=None
):
    """Apply black-pixel probability to logical pixels before pixel expansion.

    Indexed images reserve an existing black palette entry when available, or
    reserve the final active palette slot if not. RGB images receive literal
    (0, 0, 0) samples. For pixel doubling, only the top-left sample of each
    logical block is changed so the existing nearest-neighbour expansion picks
    up the black distribution consistently.
    """
    if not isinstance(image, Image.Image):
        raise TypeError("image must be a Pillow image")
    percentage = normalize_black_pixel_percentage(percentage)
    if percentage == 0:
        return image
    pixel_size = int(pixel_size)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    rng = create_random_generator() if rng is None else rng
    width, height = image.size
    grid_width = (width + pixel_size - 1) // pixel_size
    grid_height = (height + pixel_size - 1) // pixel_size
    mask = _sample_black_pixel_mask((grid_height, grid_width), percentage, rng)
    selected_y, selected_x = np.nonzero(mask)
    if selected_y.size == 0:
        return image
    source_y = selected_y * pixel_size
    source_x = selected_x * pixel_size

    if image.mode == "P":
        if depth is None:
            raise ValueError("Indexed black-pixel distribution requires the source color depth.")
        active_count = 1 << int(depth)
        if not 1 <= active_count <= 256:
            raise ValueError("Indexed palette size is outside the supported range.")
        full_palette = image.getpalette() or []
        palette = np.zeros((active_count, 3), dtype=np.uint8)
        available_values = np.asarray(full_palette[:active_count * 3], dtype=np.uint8)
        if available_values.size:
            palette[:available_values.size // 3] = available_values[:(available_values.size // 3) * 3].reshape(-1, 3)
        indices = np.asarray(image, dtype=np.uint8).copy()
        original_palette = palette.copy()
        palette, black_index, nonblack_indices = _prepare_palette_for_black_distribution(
            palette
        )
        original_black_indices = np.flatnonzero(
            np.all(original_palette == 0, axis=1)
        )
        if original_black_indices.size == 0:
            # If a nonblack color was replaced to reserve black, remap its old
            # source pixels before setting the selected positions.
            original_black_indices = np.asarray([black_index], dtype=np.int64)
        # In 1-bit mode the base palette is black/white, so the original
        # generator already contributes approximately 50% black pixels.
        # Preserve those naturally generated black pixels and let the selected
        # mask add further black pixels.  This produces a visible additive bias:
        # P(black) ~= 0.5 + 0.5 * selected_probability.
        # Higher indexed depths retain the original exact-target behavior.
        if int(depth) != 1:
            existing_black_mask = np.isin(indices, original_black_indices)
            existing_black_mask[source_y, source_x] = False
            old_black_count = int(np.count_nonzero(existing_black_mask))
            if old_black_count:
                replacements = rng.choice(nonblack_indices, size=old_black_count, replace=True)
                indices[existing_black_mask] = np.asarray(replacements, dtype=np.uint8)
        indices[source_y, source_x] = np.uint8(black_index)
        output = Image.fromarray(indices, mode="P")
        flat_palette = palette.reshape(-1).tolist()
        flat_palette.extend([0] * (768 - len(flat_palette)))
        output.putpalette(flat_palette)
        output.info.update(image.info)
        return output

    rgb = np.asarray(image.convert("RGB"), dtype=np.uint8).copy()
    # Existing pure-black RGB values are rare in the random source; keep the
    # selected share visually controlled by replacing them with neutral white.
    existing_black = np.all(rgb == 0, axis=2)
    existing_black[source_y, source_x] = False
    rgb[existing_black] = (255, 255, 255)
    rgb[source_y, source_x] = (0, 0, 0)
    return Image.fromarray(rgb, mode="RGB")


def apply_live_black_pixel_distribution(
    source_image, percentage, pixel_size=1, depth=None
):
    """Rebuild a live black-distribution preview from its untouched random source.

    A stable seed derived from the original image keeps the selected black mask
    consistent while the slider moves, so increasing/decreasing the percentage
    updates the same generated picture instead of changing its random content.
    """
    if not isinstance(source_image, Image.Image):
        raise TypeError("source_image must be a Pillow image")
    percentage = normalize_black_pixel_percentage(percentage)
    if percentage == 0:
        return source_image.copy()
    digest = hashlib.blake2b(digest_size=16, person=b"pg-black-preview")
    digest.update(source_image.mode.encode("ascii", "strict"))
    digest.update(int(source_image.width).to_bytes(4, "little", signed=False))
    digest.update(int(source_image.height).to_bytes(4, "little", signed=False))
    digest.update(source_image.tobytes())
    if source_image.mode == "P":
        digest.update(bytes(source_image.getpalette() or []))
    stable_seed = int.from_bytes(digest.digest(), "little")
    rng = create_random_generator(seed=stable_seed)
    return apply_black_pixel_distribution_to_image(
        source_image, percentage, rng=rng, pixel_size=pixel_size, depth=depth
    )


def normalize_pixel_probability_distribution(values):
    """Validate and normalize four non-negative percentages to integer sum 100."""
    if not isinstance(values, (tuple, list, np.ndarray)) or len(values) != 4:
        raise ValueError("A pixel probability distribution must contain four values.")
    numeric = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Pixel probabilities must be numeric.") from exc
        if not math.isfinite(number) or number < 0:
            raise ValueError("Pixel probabilities must be finite and non-negative.")
        numeric.append(number)
    total = sum(numeric)
    if total <= 0:
        raise ValueError("At least one pixel probability must be greater than zero.")
    scaled = [value * 100.0 / total for value in numeric]
    result = [int(math.floor(value)) for value in scaled]
    remainder = 100 - sum(result)
    order = sorted(
        range(4), key=lambda index: (scaled[index] - result[index], -index),
        reverse=True,
    )
    for index in order[:remainder]:
        result[index] += 1
    return tuple(result)


def rebalance_pixel_probability_distribution(values, changed_index, new_value):
    """Keep one chosen percentage and redistribute the rest proportionally."""
    current = normalize_pixel_probability_distribution(values)
    changed_index = int(changed_index)
    if changed_index not in range(4):
        raise ValueError("Pixel probability index must be between 0 and 3.")
    selected = max(0, min(100, int(round(float(new_value)))))
    remaining = 100 - selected
    other_indices = [index for index in range(4) if index != changed_index]
    weights = [current[index] for index in other_indices]
    weight_total = sum(weights)
    if weight_total == 0:
        weights = [1, 1, 1]
        weight_total = 3
    raw = [remaining * weight / weight_total for weight in weights]
    allocated = [int(math.floor(value)) for value in raw]
    leftovers = remaining - sum(allocated)
    order = sorted(
        range(3), key=lambda index: (raw[index] - allocated[index], -index),
        reverse=True,
    )
    for index in order[:leftovers]:
        allocated[index] += 1
    result = [0, 0, 0, 0]
    result[changed_index] = selected
    for index, value in zip(other_indices, allocated):
        result[index] = value
    return tuple(result)


def set_pixel_length_probabilities(width=None, height=None):
    """Set one or both independent 1–4 pixel probability distributions."""
    global _PIXEL_WIDTH_PROBABILITIES, _PIXEL_HEIGHT_PROBABILITIES
    if width is not None:
        _PIXEL_WIDTH_PROBABILITIES = normalize_pixel_probability_distribution(width)
    if height is not None:
        _PIXEL_HEIGHT_PROBABILITIES = normalize_pixel_probability_distribution(height)
    return _PIXEL_WIDTH_PROBABILITIES, _PIXEL_HEIGHT_PROBABILITIES


def get_pixel_length_probabilities():
    """Return the current (width, height) probability distributions."""
    return _PIXEL_WIDTH_PROBABILITIES, _PIXEL_HEIGHT_PROBABILITIES


def load_pixel_length_probabilities(path=None):
    """Load saved distributions; use equal 25% defaults for missing/bad files."""
    path = path or get_pixel_length_probabilities_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            settings = json.load(stream)
        width = normalize_pixel_probability_distribution(
            settings.get("width", DEFAULT_PIXEL_WIDTH_PROBABILITIES)
        )
        height = normalize_pixel_probability_distribution(
            settings.get("height", DEFAULT_PIXEL_HEIGHT_PROBABILITIES)
        )
        return width, height
    except (OSError, ValueError, TypeError, AttributeError):
        return DEFAULT_PIXEL_WIDTH_PROBABILITIES, DEFAULT_PIXEL_HEIGHT_PROBABILITIES


def save_pixel_length_probabilities(width, height, path=None):
    """Persist the independent width and height probabilities atomically."""
    path = path or get_pixel_length_probabilities_path()
    width = normalize_pixel_probability_distribution(width)
    height = normalize_pixel_probability_distribution(height)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as stream:
            json.dump({"width": width, "height": height}, stream, indent=2)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def sample_pixel_length_choices(rng, size, probabilities):
    """Fast vectorized weighted sampling of pixel-run lengths 1, 2, 3 or 4."""
    distribution = np.asarray(
        normalize_pixel_probability_distribution(probabilities), dtype=np.float64
    ) / 100.0
    cumulative = np.cumsum(distribution)
    samples = rng.random(size=size)
    choices = np.searchsorted(cumulative, samples, side="right") + 1
    return np.ascontiguousarray(choices, dtype=np.uint8)


def get_export_sequence_path():
    """Return the per-user path that persists the global export filename counter."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "export_sequence.json"
    )


def load_window_position(path=None):
    """Load saved x/y coordinates, returning None for missing/invalid settings."""
    path = path or get_window_position_path()
    try:
        with open(path, "r", encoding="utf-8") as settings_file:
            settings = json.load(settings_file)
        x = settings.get("x")
        y = settings.get("y")
        if (
            isinstance(x, bool) or not isinstance(x, int)
            or isinstance(y, bool) or not isinstance(y, int)
        ):
            return None
        return x, y
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def save_window_position(x, y, path=None):
    """Persist x/y coordinates atomically so a partial write is not retained."""
    path = path or get_window_position_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as settings_file:
            json.dump({"x": int(x), "y": int(y)}, settings_file)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass



# Fractal workspace data is stored separately from the existing UI preferences.
MAX_FRACTAL_HISTORY = 100
MAX_GALLERY_ITEMS = 250
BATCH_GENERATION_COUNTS = (100, 1000)
ANIMATION_DEFAULT_SECONDS = 5
ANIMATION_DEFAULT_FPS = 30
ANIMATION_ZOOM_OPTIONS = (0, 2, 5, 10, 25, 50, 100, 250, 500, 1000)


def get_fractal_workspace_dir():
    return os.path.join(os.path.dirname(get_window_position_path()), "FractalWorkspace")


def get_fractal_bookmarks_path():
    return os.path.join(get_fractal_workspace_dir(), "bookmarks.json")


def get_custom_palettes_path():
    return os.path.join(get_fractal_workspace_dir(), "custom_palettes.json")


def get_active_palette_path():
    return os.path.join(get_fractal_workspace_dir(), "active_palette.json")


def get_low_bit_palettes_path():
    return os.path.join(get_fractal_workspace_dir(), "low_bit_palettes.json")

LOW_BIT_PALETTE_PRESETS = {
    "Black & White": {1: ["#000000", "#FFFFFF"], 2: ["#000000", "#555555", "#AAAAAA", "#FFFFFF"], 4: ["#000000", "#222222", "#444444", "#666666", "#888888", "#AAAAAA", "#CCCCCC", "#FFFFFF", "#FF0000", "#00FF00", "#0000FF", "#FFFF00", "#00FFFF", "#FF00FF", "#FF8800", "#8800FF"]},
    "Game Boy": {1: ["#0F380F", "#9BBC0F"], 2: ["#0F380F", "#306230", "#8BAC0F", "#9BBC0F"], 4: ["#0F380F", "#183C18", "#245024", "#306230", "#426B20", "#587A1C", "#6D8918", "#8BAC0F", "#9BBC0F", "#B4C83C", "#C8D85A", "#D8E878", "#E8F090", "#F0F8A8", "#F8FFC0", "#FFFFFF"]},
    "Green CRT": {1: ["#001800", "#55FF55"], 2: ["#001800", "#116611", "#33CC33", "#AAFFAA"], 4: ["#001000", "#002000", "#003300", "#005500", "#007700", "#009900", "#00BB00", "#00DD00", "#22FF22", "#55FF55", "#77FF77", "#99FF99", "#BBFFBB", "#DDFFDD", "#EEFFEE", "#FFFFFF"]},
    "Amber CRT": {1: ["#1A0800", "#FFB000"], 2: ["#1A0800", "#663300", "#CC6600", "#FFB000"], 4: ["#100400", "#220800", "#331000", "#552000", "#773300", "#994400", "#BB5500", "#DD6600", "#FF7700", "#FF8800", "#FF9900", "#FFAA00", "#FFBB33", "#FFCC66", "#FFDD99", "#FFFFCC"]},
    "CGA": {1: ["#000000", "#FFFFFF"], 2: ["#000000", "#55FFFF", "#FF55FF", "#FFFFFF"], 4: ["#000000", "#0000AA", "#00AA00", "#00AAAA", "#AA0000", "#AA00AA", "#AA5500", "#AAAAAA", "#555555", "#5555FF", "#55FF55", "#55FFFF", "#FF5555", "#FF55FF", "#FFFF55", "#FFFFFF"]},
    "Sepia": {1: ["#241508", "#F5DEB3"], 2: ["#241508", "#704214", "#C49A6C", "#F5DEB3"], 4: ["#160B04", "#2B1608", "#40220C", "#553010", "#6A3E14", "#804C18", "#955A20", "#AA6828", "#BF7838", "#D08A4A", "#DDA05F", "#E6B878", "#EAC894", "#EED6AA", "#F2E0BC", "#FFF4D8"]},
    "Blue Monochrome": {1: ["#001020", "#88CCFF"], 2: ["#001020", "#003366", "#4488CC", "#CCEEFF"], 4: ["#000814", "#00152A", "#002244", "#003366", "#004488", "#0055AA", "#1166BB", "#2277CC", "#3388DD", "#4499EE", "#66AAFF", "#88BBFF", "#AADDFF", "#BBEEFF", "#DDEEFF", "#FFFFFF"]},
}

def load_low_bit_palettes(path=None):
    path = path or get_low_bit_palettes_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        cleaned = {}
        for depth in (1, 2, 4):
            entry = data.get(str(depth), {})
            colors = entry.get("colors", []) if isinstance(entry, dict) else []
            if len(colors) == (1 << depth):
                cleaned[depth] = {"name": str(entry.get("name", "Custom")), "colors": [ImageColor.getrgb(c) for c in colors], "saved": {str(n): [ImageColor.getrgb(c) for c in palette] for n, palette in entry.get("saved", {}).items() if isinstance(palette, list) and len(palette) == (1 << depth)}}
        return cleaned
    except (OSError, ValueError, TypeError, AttributeError):
        return {}

def save_low_bit_palettes(palettes, path=None):
    path = path or get_low_bit_palettes_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    serial = {str(d): {"name": e["name"], "colors": ["#%02X%02X%02X" % tuple(c) for c in e["colors"]], "saved": {n: ["#%02X%02X%02X" % tuple(c) for c in colors] for n, colors in e.get("saved", {}).items()}} for d, e in palettes.items() if d in (1, 2, 4)}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(serial, f, indent=2)

def palette_for_depth(palettes, depth):
    entry = palettes.get(int(depth)) if palettes else None
    if entry and int(depth) in (1, 2, 4) and len(entry.get("colors", [])) == (1 << int(depth)):
        return np.asarray(entry["colors"], dtype=np.uint8)
    return None


def indexed_palette_from_image(image, depth):
    """Return the exact indexed RGB palette stored on a generated source image.

    Random pixel generation creates its palette once for the PNG preview. Video
    and GIF exporters must reuse that palette rather than generating a new one,
    otherwise the same project appears with unrelated colors in each format.
    """
    try:
        depth = int(depth)
    except (TypeError, ValueError):
        return None
    if image is None or depth not in (1, 2, 4, 8):
        return None
    if getattr(image, "mode", None) != "P":
        return None
    try:
        raw_palette = image.getpalette()
        color_count = 1 << depth
        if not raw_palette or len(raw_palette) < color_count * 3:
            return None
        palette = np.asarray(raw_palette[:color_count * 3], dtype=np.uint8)
        if palette.size != color_count * 3:
            return None
        return np.ascontiguousarray(palette.reshape(color_count, 3))
    except (AttributeError, TypeError, ValueError):
        return None


def merge_gif_palette_preserving_source(source_palette, sampled_palette):
    """Keep exact indexed source colors first, then fill remaining GIF slots.

    The sampled palette can contain antialiased mask/effect colors. Prefixing it
    with the original source palette prevents median-cut sampling from changing
    the actual colors used by the generated PNG, while still leaving room for
    black mask areas and processed edge colors when fewer than 256 source colors
    are in use.
    """
    if source_palette is None:
        return sampled_palette
    source = np.asarray(source_palette, dtype=np.uint8)
    if source.ndim != 2 or source.shape[1] != 3 or not 1 <= len(source) <= 256:
        return sampled_palette
    sampled = np.asarray(
        (sampled_palette.getpalette() or [])[:768], dtype=np.uint8
    )
    if sampled.size < 768:
        sampled = np.pad(sampled, (0, 768 - sampled.size))
    sampled = sampled.reshape(256, 3)
    combined = [tuple(int(v) for v in row) for row in source]
    used = set(combined)
    for row in sampled:
        if len(combined) >= 256:
            break
        color = tuple(int(v) for v in row)
        if color not in used:
            combined.append(color)
            used.add(color)
    palette_image = Image.new("P", (1, 1))
    flat = [component for color in combined for component in color]
    flat.extend([0] * (768 - len(flat)))
    palette_image.putpalette(flat)
    return palette_image


def get_gallery_directory():
    return os.path.join(get_fractal_workspace_dir(), "Gallery")


def get_gallery_settings_path():
    return os.path.join(get_fractal_workspace_dir(), "gallery_settings.json")


def load_gallery_auto_save(path=None):
    path = path or get_gallery_settings_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream).get("auto_save", True)
        return bool(value)
    except (OSError, ValueError, TypeError, AttributeError):
        return True


def save_gallery_auto_save(enabled, path=None):
    _atomic_write_json(path or get_gallery_settings_path(), {"auto_save": bool(enabled)})


def _atomic_write_json(path, value):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def load_export_sequence_number(path=None):
    """Return the last used export number; zero means the next export is -1."""
    path = path or get_export_sequence_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream).get("last_number", 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return 0
        return value
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def next_export_filename(source_type, extension, sequence_path=None):
    """Return the next globally numbered filename and its number without reserving it."""
    number = load_export_sequence_number(sequence_path) + 1
    return default_export_filename(source_type, extension, number), number


def save_export_sequence_number(number, path=None):
    """Persist the last number used by an accepted export save dialog."""
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise ValueError("Export sequence numbers must be positive integers.")
    _atomic_write_json(os.fspath(path or get_export_sequence_path()), {"last_number": number})


def load_fractal_bookmarks(path=None):
    path = path or get_fractal_bookmarks_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            value = json.load(stream)
        if not isinstance(value, list):
            return []
        return [item for item in value if isinstance(item, dict) and isinstance(item.get("view_state"), dict)]
    except (OSError, ValueError, TypeError):
        return []


def save_fractal_bookmarks(bookmarks, path=None):
    path = path or get_fractal_bookmarks_path()
    if not isinstance(bookmarks, list):
        raise ValueError("Bookmarks must be a list.")
    _atomic_write_json(path, bookmarks)


def normalize_palette_stops(stops):
    """Validate and normalize a list of two or more hexadecimal RGB stops."""
    if not isinstance(stops, (list, tuple)) or not 2 <= len(stops) <= 16:
        raise ValueError("A custom gradient must contain between 2 and 16 color stops.")
    normalized = []
    for stop in stops:
        if not isinstance(stop, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", stop.strip()):
            raise ValueError(f"Invalid color stop {stop!r}; use #RRGGBB format.")
        normalized.append(stop.strip().upper())
    return normalized


def load_custom_palettes(path=None):
    path = path or get_custom_palettes_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        if not isinstance(raw, dict):
            return {}
        result = {}
        for name, stops in raw.items():
            if isinstance(name, str) and name.strip():
                try:
                    result[name.strip()] = normalize_palette_stops(stops)
                except ValueError:
                    continue
        return result
    except (OSError, ValueError, TypeError):
        return {}


def save_custom_palettes(palettes, path=None):
    path = path or get_custom_palettes_path()
    if not isinstance(palettes, dict):
        raise ValueError("Custom palettes must be a dictionary.")
    clean = {}
    for name, stops in palettes.items():
        clean_name = str(name).strip()
        if not clean_name or clean_name.lower() == "random":
            raise ValueError("Choose a palette name other than 'Random'.")
        clean[clean_name] = normalize_palette_stops(stops)
    _atomic_write_json(path, clean)


def load_active_palette(path=None):
    path = path or get_active_palette_path()
    try:
        with open(path, "r", encoding="utf-8") as stream:
            name = json.load(stream).get("name", "Random")
        return name if isinstance(name, str) else "Random"
    except (OSError, ValueError, TypeError, AttributeError):
        return "Random"


def save_active_palette(name, path=None):
    path = path or get_active_palette_path()
    _atomic_write_json(path, {"name": str(name)})


def sample_custom_palette(stops, count=256):
    """Sample an RGB gradient into a uint8 lookup table."""
    clean = normalize_palette_stops(stops)
    colors = np.asarray([ImageColor.getrgb(color) for color in clean], dtype=np.float32)
    source_positions = np.linspace(0.0, 1.0, len(colors), dtype=np.float32)
    target_positions = np.linspace(0.0, 1.0, int(count), dtype=np.float32)
    table = np.stack([
        np.interp(target_positions, source_positions, colors[:, channel])
        for channel in range(3)
    ], axis=1)
    return np.rint(table).clip(0, 255).astype(np.uint8)


def save_gallery_entry(image, metadata, gallery_dir=None, max_items=MAX_GALLERY_ITEMS):
    """Save a PNG plus JSON metadata and prune the oldest gallery entries."""
    gallery_dir = gallery_dir or get_gallery_directory()
    os.makedirs(gallery_dir, exist_ok=True)
    entry_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{uuid.uuid4().hex[:8]}"
    image_name = entry_id + ".png"
    metadata_name = entry_id + ".json"
    image_path = os.path.join(gallery_dir, image_name)
    metadata_path = os.path.join(gallery_dir, metadata_name)
    image.save(image_path, "PNG", optimize=False)
    record = dict(metadata)
    record.update({"id": entry_id, "image_file": image_name, "created": datetime.now().isoformat(timespec="seconds")})
    _atomic_write_json(metadata_path, record)

    entries = []
    for filename in os.listdir(gallery_dir):
        if filename.endswith(".json"):
            path = os.path.join(gallery_dir, filename)
            try:
                with open(path, "r", encoding="utf-8") as stream:
                    item = json.load(stream)
                entries.append((str(item.get("created", "")), path, item))
            except (OSError, ValueError, TypeError):
                continue
    entries.sort(key=lambda item: item[0], reverse=True)
    for _created, old_meta_path, old_item in entries[max(1, int(max_items)):]:
        try:
            os.remove(old_meta_path)
            old_image = os.path.join(gallery_dir, str(old_item.get("image_file", "")))
            if os.path.isfile(old_image):
                os.remove(old_image)
        except OSError:
            pass
    return record


def list_gallery_entries(gallery_dir=None):
    gallery_dir = gallery_dir or get_gallery_directory()
    entries = []
    if not os.path.isdir(gallery_dir):
        return entries
    for filename in os.listdir(gallery_dir):
        if not filename.endswith(".json"):
            continue
        path = os.path.join(gallery_dir, filename)
        try:
            with open(path, "r", encoding="utf-8") as stream:
                item = json.load(stream)
            image_path = os.path.join(gallery_dir, str(item.get("image_file", "")))
            if os.path.isfile(image_path) and isinstance(item.get("view_state"), dict):
                item["metadata_file"] = path
                item["image_path"] = image_path
                entries.append(item)
        except (OSError, ValueError, TypeError):
            continue
    entries.sort(key=lambda item: str(item.get("created", "")), reverse=True)
    return entries

def get_theme_preference_path():
    """Return the per-user file used to remember the selected visual theme."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "theme_preference.json"
    )


def load_theme_preference(path=None):
    """Load a known built-in theme name, falling back safely to Nord Dark."""
    path = path or get_theme_preference_path()
    try:
        with open(path, "r", encoding="utf-8") as settings_file:
            settings = json.load(settings_file)
        theme_name = settings.get("theme")
        if isinstance(theme_name, str) and theme_name in BUILTIN_THEME_NAMES:
            return theme_name
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return DEFAULT_THEME


def save_theme_preference(theme_name, path=None):
    """Persist a selected built-in theme without changing window-position data."""
    if theme_name not in BUILTIN_THEME_NAMES:
        raise ValueError(f"Unsupported application theme: {theme_name!r}")
    path = path or get_theme_preference_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as settings_file:
            json.dump({"theme": theme_name}, settings_file)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def get_color_depth_preferences_path():
    """Return the per-user path for independent Pixel and Fractal color depths."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "color_depth_preferences.json"
    )


DEFAULT_COLOR_DEPTH_PREFERENCES = {"random": 1, "fractal": 24, "3d": 24}


def normalize_color_depth_preferences(values):
    """Return valid, independent color-depth selections for both workspaces."""
    values = values if isinstance(values, dict) else {}
    normalized = {}
    for mode, default in DEFAULT_COLOR_DEPTH_PREFERENCES.items():
        try:
            depth = int(values.get(mode, default))
        except (TypeError, ValueError):
            depth = default
        normalized[mode] = depth if depth in COLOR_DEPTH_OPTIONS else default
    return normalized


def load_color_depth_preferences(path=None):
    """Load separate Random Pixel and Fractal depths, with 1-/24-bit defaults."""
    path = path or get_color_depth_preferences_path()
    try:
        with open(path, "r", encoding="utf-8") as settings_file:
            settings = json.load(settings_file)
        return normalize_color_depth_preferences(settings)
    except (OSError, ValueError, TypeError, AttributeError):
        return dict(DEFAULT_COLOR_DEPTH_PREFERENCES)


def save_color_depth_preferences(values, path=None):
    """Atomically persist valid color-depth selections for both workspaces."""
    normalized = normalize_color_depth_preferences(values)
    path = path or get_color_depth_preferences_path()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as settings_file:
            json.dump(normalized, settings_file, indent=2)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def get_workspace_visual_preferences_path():
    """Return the per-user path for independent Pixel/Fractal visual settings."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "workspace_visual_preferences.json"
    )


DEFAULT_WORKSPACE_VISUAL_PREFERENCES = {
    "random": {"grayscale": False, "pixel_doubling": 1},
    "fractal": {"grayscale": False, "pixel_doubling": 1},
    "3d": {"grayscale": False, "pixel_doubling": 1},
}


def normalize_workspace_visual_preferences(values):
    """Return validated, independent grayscale and pixel-doubling settings."""
    values = values if isinstance(values, dict) else {}
    normalized = {}
    for mode, defaults in DEFAULT_WORKSPACE_VISUAL_PREFERENCES.items():
        selected = values.get(mode, {})
        if not isinstance(selected, dict):
            selected = {}
        grayscale = selected.get("grayscale", defaults["grayscale"])
        if not isinstance(grayscale, bool):
            grayscale = defaults["grayscale"]
        try:
            pixel_doubling = int(selected.get("pixel_doubling", defaults["pixel_doubling"]))
        except (TypeError, ValueError, OverflowError):
            pixel_doubling = defaults["pixel_doubling"]
        if not 1 <= pixel_doubling <= 32:
            pixel_doubling = defaults["pixel_doubling"]
        normalized[mode] = {
            "grayscale": grayscale,
            "pixel_doubling": pixel_doubling,
        }
    return normalized


def load_workspace_visual_preferences(path=None):
    """Load separate Random Pixel and Fractal grayscale/pixel-size selections."""
    path = path or get_workspace_visual_preferences_path()
    try:
        with open(path, "r", encoding="utf-8") as settings_file:
            return normalize_workspace_visual_preferences(json.load(settings_file))
    except (OSError, ValueError, TypeError, AttributeError):
        return normalize_workspace_visual_preferences({})


def save_workspace_visual_preferences(values, path=None):
    """Atomically save each workspace's independent grayscale and pixel size."""
    normalized = normalize_workspace_visual_preferences(values)
    path = path or get_workspace_visual_preferences_path()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as settings_file:
            json.dump(normalized, settings_file, indent=2)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def get_rendering_mode_preference_path():
    """Return the user-profile path for the selected CPU/GPU render mode."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "rendering_mode_preference.json"
    )


def load_rendering_mode_preference(path=None):
    """Load the saved renderer, defaulting to CPU for new/legacy settings."""
    path = path or get_rendering_mode_preference_path()
    try:
        with open(path, "r", encoding="utf-8") as settings_file:
            settings = json.load(settings_file)
        value = settings.get("mode")
        if value in RENDERING_MODE_OPTIONS:
            # Before the CPU-default update, an unversioned preference file
            # could contain the old application default (Automatic). Treat
            # that legacy default as CPU, while preserving explicit Automatic
            # selections saved by this version or later.
            if value == "Automatic" and int(settings.get("version", 1)) < 2:
                return DEFAULT_RENDERING_MODE
            return value
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return DEFAULT_RENDERING_MODE


def save_rendering_mode_preference(mode, path=None):
    """Persist a valid render mode without changing other application settings."""
    if mode not in RENDERING_MODE_OPTIONS:
        raise ValueError(f"Unsupported rendering mode: {mode!r}")
    path = path or get_rendering_mode_preference_path()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as settings_file:
            json.dump({"mode": mode, "version": 2}, settings_file, indent=2)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def get_render_backend_tuning_path():
    """Return the cache path for measured CPU-vs-GPU backend choices."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "render_backend_tuning.json"
    )


def list_opencl_gpu_devices():
    """Return available OpenCL GPU devices, preferring NVIDIA discrete GPUs."""
    if cl is None:
        return [], (
            "PyOpenCL is not installed or could not be loaded. Rebuild with the "
            "provided build_windows.bat, which installs PyOpenCL. "
            f"Import detail: {OPENCL_IMPORT_ERROR}"
        )
    try:
        devices = []
        for platform_item in cl.get_platforms():
            try:
                platform_devices = platform_item.get_devices(
                    device_type=cl.device_type.GPU
                )
            except Exception:
                continue
            for device in platform_devices:
                # The OpenCL backend uses double precision to match the CPU
                # renderer's coordinate and escape-time calculations.
                extensions = set(str(getattr(device, "extensions", "")).split())
                double_config = getattr(device, "double_fp_config", 0)
                if not double_config and "cl_khr_fp64" not in extensions:
                    continue
                devices.append(device)
        devices.sort(
            key=lambda d: (
                "nvidia" not in str(getattr(d, "vendor", "")).lower()
                and "nvidia" not in str(getattr(d, "name", "")).lower(),
                str(getattr(d, "name", "")).lower(),
            )
        )
        if not devices:
            return [], (
                "No OpenCL GPU with double-precision support was found. Install or "
                "update the graphics-card vendor driver. NVIDIA GPUs require a "
                "supported GeForce driver with its OpenCL runtime."
            )
        return devices, None
    except Exception as exc:
        return [], (
            "OpenCL could not enumerate graphics devices. Check that the GPU driver "
            f"and its OpenCL runtime are installed. Details: {type(exc).__name__}: {exc}"
        )


def opencl_device_label(device):
    """Return a concise, readable vendor/device label."""
    vendor = str(getattr(device, "vendor", "OpenCL" )).strip()
    name = str(getattr(device, "name", "GPU" )).strip()
    return f"{vendor} {name}".strip()


OPENCL_FRACTAL_KERNEL_SOURCE = r"""
#pragma OPENCL EXTENSION cl_khr_fp64 : enable

__kernel void fractal_escape(
    __global const double *x_coordinates,
    __global const double *y_coordinates,
    __global float *smooth_iterations,
    __global uchar *escaped,
    const int width,
    const int row_offset,
    const int chunk_height,
    const int fractal_code,
    const int max_iterations,
    const double julia_c_real,
    const double julia_c_imag,
    const double phoenix_p_real,
    const double phoenix_p_imag)
{
    const int x = (int)get_global_id(0);
    const int local_y = (int)get_global_id(1);
    if (x >= width || local_y >= chunk_height) return;

    const int index = local_y * width + x;
    const int y = row_offset + local_y;
    const double cr_coordinate = x_coordinates[x];
    const double ci_coordinate = y_coordinates[y];
    smooth_iterations[index] = 0.0f;
    escaped[index] = (uchar)0;

    const double degree_log = (fractal_code == 4) ? log(3.0) : log(2.0);

    if (fractal_code == 0) {
        const double qx = cr_coordinate - 0.25;
        const double q = qx * qx + ci_coordinate * ci_coordinate;
        const int in_main_cardioid =
            q * (q + qx) <= 0.25 * ci_coordinate * ci_coordinate;
        const double bx = cr_coordinate + 1.0;
        const int in_period_two_bulb =
            bx * bx + ci_coordinate * ci_coordinate <= 0.0625;
        if (in_main_cardioid || in_period_two_bulb) return;
    }

    double zr;
    double zi;
    double cr;
    double ci;
    if (fractal_code == 1) {
        zr = cr_coordinate;
        zi = ci_coordinate;
        cr = julia_c_real;
        ci = julia_c_imag;
    } else {
        zr = 0.0;
        zi = 0.0;
        cr = cr_coordinate;
        ci = ci_coordinate;
    }

    double previous_real = 0.0;
    double previous_imag = 0.0;
    for (int iteration = 0; iteration < max_iterations; ++iteration) {
        double next_real;
        double next_imag;

        if (fractal_code == 2) {
            const double ar = fabs(zr);
            const double ai = fabs(zi);
            next_real = ar * ar - ai * ai + cr;
            next_imag = 2.0 * ar * ai + ci;
        } else if (fractal_code == 3) {
            next_real = zr * zr - zi * zi + cr;
            next_imag = -2.0 * zr * zi + ci;
        } else if (fractal_code == 4) {
            next_real = zr * zr * zr - 3.0 * zr * zi * zi + cr;
            next_imag = 3.0 * zr * zr * zi - zi * zi * zi + ci;
        } else if (fractal_code == 5) {
            next_real = fabs(zr * zr - zi * zi) + cr;
            next_imag = 2.0 * zr * zi + ci;
        } else if (fractal_code == 6) {
            next_real = zr * zr - zi * zi + cr
                + phoenix_p_real * previous_real - phoenix_p_imag * previous_imag;
            next_imag = 2.0 * zr * zi + ci
                + phoenix_p_real * previous_imag + phoenix_p_imag * previous_real;
            previous_real = zr;
            previous_imag = zi;
        } else {
            next_real = zr * zr - zi * zi + cr;
            next_imag = 2.0 * zr * zi + ci;
        }

        const double magnitude_squared = next_real * next_real + next_imag * next_imag;
        zr = next_real;
        zi = next_imag;
        if (magnitude_squared > 4.0) {
            const double magnitude = sqrt(magnitude_squared);
            double smooth_value = (double)iteration + 1.0
                - log(log(magnitude)) / degree_log;
            if (smooth_value < 0.0) smooth_value = 0.0;
            else if (smooth_value > (double)max_iterations)
                smooth_value = (double)max_iterations;
            smooth_iterations[index] = (float)smooth_value;
            escaped[index] = (uchar)1;
            break;
        }
    }
}

/* Full-pipeline kernel: computes escape iterations and writes final indexed or
   RGB pixels directly on the device. This avoids transferring two large
   intermediate arrays and avoids CPU-side per-pixel HSV conversion. */
__kernel void fractal_render(
    __global const double *x_coordinates,
    __global const double *y_coordinates,
    __global uchar *output_pixels,
    const int width,
    const int fractal_code,
    const int max_iterations,
    const double julia_c_real,
    const double julia_c_imag,
    const double phoenix_p_real,
    const double phoenix_p_imag,
    const int depth,
    const int color_count,
    const float palette_phase,
    const float palette_cycles,
    __global const uchar *custom_palette_rgb,
    const int custom_palette_count,
    const int red_bits,
    const int green_bits,
    const int blue_bits)
{
    const int x = (int)get_global_id(0);
    const int y = (int)get_global_id(1);
    const int height = (int)get_global_size(1);
    if (x >= width || y >= height) return;

    const int pixel_index = y * width + x;
    const int output_channels = (depth <= 8) ? 1 : 3;
    const int output_index = pixel_index * output_channels;
    const double cr_coordinate = x_coordinates[x];
    const double ci_coordinate = y_coordinates[y];
    const double degree_log = (fractal_code == 4) ? log(3.0) : log(2.0);

    int escaped = 0;
    float smooth_value = 0.0f;

    if (fractal_code == 0) {
        const double qx = cr_coordinate - 0.25;
        const double q = qx * qx + ci_coordinate * ci_coordinate;
        const int in_main_cardioid =
            q * (q + qx) <= 0.25 * ci_coordinate * ci_coordinate;
        const double bx = cr_coordinate + 1.0;
        const int in_period_two_bulb =
            bx * bx + ci_coordinate * ci_coordinate <= 0.0625;
        if (in_main_cardioid || in_period_two_bulb) {
            output_pixels[output_index] = (uchar)0;
            if (output_channels == 3) {
                output_pixels[output_index + 1] = (uchar)0;
                output_pixels[output_index + 2] = (uchar)0;
            }
            return;
        }
    }

    double zr;
    double zi;
    double cr;
    double ci;
    if (fractal_code == 1) {
        zr = cr_coordinate;
        zi = ci_coordinate;
        cr = julia_c_real;
        ci = julia_c_imag;
    } else {
        zr = 0.0;
        zi = 0.0;
        cr = cr_coordinate;
        ci = ci_coordinate;
    }

    double previous_real = 0.0;
    double previous_imag = 0.0;
    for (int iteration = 0; iteration < max_iterations; ++iteration) {
        double next_real;
        double next_imag;

        if (fractal_code == 2) {
            const double ar = fabs(zr);
            const double ai = fabs(zi);
            next_real = ar * ar - ai * ai + cr;
            next_imag = 2.0 * ar * ai + ci;
        } else if (fractal_code == 3) {
            next_real = zr * zr - zi * zi + cr;
            next_imag = -2.0 * zr * zi + ci;
        } else if (fractal_code == 4) {
            next_real = zr * zr * zr - 3.0 * zr * zi * zi + cr;
            next_imag = 3.0 * zr * zr * zi - zi * zi * zi + ci;
        } else if (fractal_code == 5) {
            next_real = fabs(zr * zr - zi * zi) + cr;
            next_imag = 2.0 * zr * zi + ci;
        } else if (fractal_code == 6) {
            next_real = zr * zr - zi * zi + cr
                + phoenix_p_real * previous_real - phoenix_p_imag * previous_imag;
            next_imag = 2.0 * zr * zi + ci
                + phoenix_p_real * previous_imag + phoenix_p_imag * previous_real;
            previous_real = zr;
            previous_imag = zi;
        } else {
            next_real = zr * zr - zi * zi + cr;
            next_imag = 2.0 * zr * zi + ci;
        }

        const double magnitude_squared = next_real * next_real + next_imag * next_imag;
        zr = next_real;
        zi = next_imag;
        if (magnitude_squared > 4.0) {
            const double magnitude = sqrt(magnitude_squared);
            double smooth = (double)iteration + 1.0
                - log(log(magnitude)) / degree_log;
            if (smooth < 0.0) smooth = 0.0;
            else if (smooth > (double)max_iterations)
                smooth = (double)max_iterations;
            smooth_value = (float)smooth;
            escaped = 1;
            break;
        }
    }

    if (depth <= 8) {
        if (!escaped) {
            output_pixels[output_index] = (uchar)0;
        } else if (depth == 1) {
            output_pixels[output_index] = (uchar)1;
        } else {
            const float normalized = clamp(
                smooth_value / (float)max_iterations, 0.0f, 1.0f);
            const int maximum_index = color_count - 2;
            int palette_index = 1 + (int)(normalized * (float)maximum_index);
            if (palette_index > color_count - 1)
                palette_index = color_count - 1;
            output_pixels[output_index] = (uchar)palette_index;
        }
        return;
    }

    if (!escaped) {
        output_pixels[output_index] = (uchar)0;
        output_pixels[output_index + 1] = (uchar)0;
        output_pixels[output_index + 2] = (uchar)0;
        return;
    }

    const float normalized = clamp(
        smooth_value / (float)max_iterations, 0.0f, 1.0f);
    float red;
    float green;
    float blue;
    if (custom_palette_count >= 2) {
        const float palette_position = normalized * (float)(custom_palette_count - 1);
        const int lower = min((int)floor(palette_position), custom_palette_count - 1);
        const int upper = min(lower + 1, custom_palette_count - 1);
        const float blend = palette_position - (float)lower;
        red = mix((float)custom_palette_rgb[lower * 3], (float)custom_palette_rgb[upper * 3], blend) / 255.0f;
        green = mix((float)custom_palette_rgb[lower * 3 + 1], (float)custom_palette_rgb[upper * 3 + 1], blend) / 255.0f;
        blue = mix((float)custom_palette_rgb[lower * 3 + 2], (float)custom_palette_rgb[upper * 3 + 2], blend) / 255.0f;
    } else {
        float hue = fmod(palette_phase + normalized * palette_cycles, 1.0f);
        if (hue < 0.0f) hue += 1.0f;
        const float h6 = hue * 6.0f;
        const int sector = (int)floor(h6);
        const float fraction = h6 - floor(h6);
        const float p = 0.08f;
        const float q = 1.0f - 0.92f * fraction;
        const float t = 0.08f + 0.92f * fraction;
        if (sector == 0) { red = 1.0f; green = t; blue = p; }
        else if (sector == 1) { red = q; green = 1.0f; blue = p; }
        else if (sector == 2) { red = p; green = 1.0f; blue = t; }
        else if (sector == 3) { red = p; green = q; blue = 1.0f; }
        else if (sector == 4) { red = t; green = p; blue = 1.0f; }
        else { red = 1.0f; green = p; blue = q; }
    }

    const int channel_bits[3] = {red_bits, green_bits, blue_bits};
    const float channels[3] = {red, green, blue};
    for (int channel = 0; channel < 3; ++channel) {
        const uchar rgb8 = convert_uchar_sat_rte(clamp(channels[channel], 0.0f, 1.0f) * 255.0f);
        const int levels = (1 << channel_bits[channel]) - 1;
        const float quantized = rint((float)rgb8 * (float)levels / 255.0f);
        const float restored = rint(quantized * 255.0f / (float)levels);
        output_pixels[output_index + channel] = convert_uchar_sat_rte(restored);
    }
}
"""


OPENCL_VIDEO_KERNEL_SOURCE = r"""
inline uint pg_hash_u32(uint value)
{
    value ^= value >> 16;
    value *= 0x7feb352dU;
    value ^= value >> 15;
    value *= 0x846ca68bU;
    value ^= value >> 16;
    return value;
}

inline float3 pg_random_cell_color(
    const int cell_x,
    const int cell_y,
    const int frame_number,
    const int depth,
    const int color_count,
    const int red_bits,
    const int green_bits,
    const int blue_bits,
    __global const uchar *palette,
    const uint seed)
{
    uint base = seed
        ^ ((uint)frame_number * 0x9e3779b9U)
        ^ ((uint)cell_x * 0x85ebca6bU)
        ^ ((uint)cell_y * 0xc2b2ae35U);
    if (depth <= 8) {
        const uint index = pg_hash_u32(base) % (uint)color_count;
        const int offset = (int)index * 3;
        return (float3)(
            (float)palette[offset],
            (float)palette[offset + 1],
            (float)palette[offset + 2]);
    }

    const int red_max = (1 << red_bits) - 1;
    const int green_max = (1 << green_bits) - 1;
    const int blue_max = (1 << blue_bits) - 1;
    const uint rv = pg_hash_u32(base ^ 0x68bc21ebU) % (uint)(red_max + 1);
    const uint gv = pg_hash_u32(base ^ 0x02e5be93U) % (uint)(green_max + 1);
    const uint bv = pg_hash_u32(base ^ 0x967a889bU) % (uint)(blue_max + 1);
    const uint red = (rv * 255U + (uint)(red_max / 2)) / (uint)red_max;
    const uint green = (gv * 255U + (uint)(green_max / 2)) / (uint)green_max;
    const uint blue = (bv * 255U + (uint)(blue_max / 2)) / (uint)blue_max;
    return (float3)((float)red, (float)green, (float)blue);
}

inline float3 pg_grid_sample(
    const float grid_x,
    const float grid_y,
    const int frame_number,
    const int depth,
    const int color_count,
    const int red_bits,
    const int green_bits,
    const int blue_bits,
    const int grid_width,
    const int grid_height,
    __global const uchar *palette,
    const uint seed)
{
    const float clamped_x = clamp(grid_x, 0.0f, (float)(grid_width - 1));
    const float clamped_y = clamp(grid_y, 0.0f, (float)(grid_height - 1));
    const int x0 = (int)floor(clamped_x);
    const int y0 = (int)floor(clamped_y);
    const int x1 = min(x0 + 1, grid_width - 1);
    const int y1 = min(y0 + 1, grid_height - 1);
    const float tx = clamped_x - (float)x0;
    const float ty = clamped_y - (float)y0;
    const float3 c00 = pg_random_cell_color(x0, y0, frame_number, depth,
        color_count, red_bits, green_bits, blue_bits, palette, seed);
    const float3 c10 = pg_random_cell_color(x1, y0, frame_number, depth,
        color_count, red_bits, green_bits, blue_bits, palette, seed);
    const float3 c01 = pg_random_cell_color(x0, y1, frame_number, depth,
        color_count, red_bits, green_bits, blue_bits, palette, seed);
    const float3 c11 = pg_random_cell_color(x1, y1, frame_number, depth,
        color_count, red_bits, green_bits, blue_bits, palette, seed);
    return mix(mix(c00, c10, tx), mix(c01, c11, tx), ty);
}

inline float3 pg_random_source_pixel(
    const int x,
    const int y,
    const int frame_number,
    const int width,
    const int height,
    const int depth,
    const int pixel_size,
    const int bilinear,
    const int color_count,
    const int red_bits,
    const int green_bits,
    const int blue_bits,
    const int grid_width,
    const int grid_height,
    __global const uchar *palette,
    const uint seed)
{
    if (x < 0 || x >= width || y < 0 || y >= height)
        return (float3)(0.0f, 0.0f, 0.0f);

    if (!bilinear) {
        return pg_random_cell_color(
            x / pixel_size, y / pixel_size, frame_number, depth, color_count,
            red_bits, green_bits, blue_bits, palette, seed);
    }

    // Match the pixel-center mapping used by Pillow's bilinear resize.
    const float gx = ((float)x + 0.5f) * (float)grid_width / (float)width - 0.5f;
    const float gy = ((float)y + 0.5f) * (float)grid_height / (float)height - 0.5f;
    return pg_grid_sample(gx, gy, frame_number, depth, color_count,
        red_bits, green_bits, blue_bits, grid_width, grid_height, palette, seed);
}

__kernel void pg_random_rotated_video_frames(
    __global uchar *output_pixels,
    const int width,
    const int height,
    const int depth,
    const int pixel_size,
    const int bilinear,
    const int color_count,
    const int red_bits,
    const int green_bits,
    const int blue_bits,
    const int grid_width,
    const int grid_height,
    __global const uchar *palette,
    const uint seed,
    const int first_frame,
    const int total_frames,
    const float rotation_degrees,
    const float direction_sign)
{
    const int x = (int)get_global_id(0);
    const int y = (int)get_global_id(1);
    const int batch_frame = (int)get_global_id(2);
    const int batch_count = (int)get_global_size(2);
    if (x >= width || y >= height || batch_frame >= batch_count) return;

    const int frame_number = first_frame + batch_frame;
    const float progress = (total_frames <= 1) ? 1.0f
        : (float)frame_number / (float)(total_frames - 1);
    const float angle = rotation_degrees * direction_sign * progress
        * 0.01745329251994329577f;
    const float cs = cos(angle);
    const float sn = sin(angle);
    const float center_x = ((float)width - 1.0f) * 0.5f;
    const float center_y = ((float)height - 1.0f) * 0.5f;
    const float dx = (float)x - center_x;
    const float dy = (float)y - center_y;
    // Inverse transform: positive angle is visually clockwise in image coordinates.
    const float source_x = center_x + cs * dx + sn * dy;
    const float source_y = center_y - sn * dx + cs * dy;
    // Random pixel art is high-frequency by design. Bilinear rotation blends
    // neighboring random colors as soon as the angle becomes non-zero, which
    // visibly washes out the image and reduces contrast from frame 2 onward.
    // Use nearest-neighbor for the geometric rotation so source colors remain
    // crisp. The separate `bilinear` option is still honored by
    // pg_random_source_pixel() when scaling the pixel grid.
    const int nearest_x = (int)floor(source_x + 0.5f);
    const int nearest_y = (int)floor(source_y + 0.5f);
    const float3 result = pg_random_source_pixel(
        nearest_x, nearest_y, frame_number, width, height, depth, pixel_size,
        bilinear, color_count, red_bits, green_bits, blue_bits,
        grid_width, grid_height, palette, seed);

    const int output_index = ((batch_frame * height + y) * width + x) * 3;
    output_pixels[output_index] = convert_uchar_sat_rte(result.x);
    output_pixels[output_index + 1] = convert_uchar_sat_rte(result.y);
    output_pixels[output_index + 2] = convert_uchar_sat_rte(result.z);
}

inline float3 pg_read_rgb(
    __global const uchar *input_pixels,
    __global const uchar *shape_alpha,
    const int apply_shape_mask,
    const int frame_number,
    const int width,
    const int height,
    const int x,
    const int y)
{
    if (x < 0 || x >= width || y < 0 || y >= height)
        return (float3)(0.0f, 0.0f, 0.0f);
    const int index = ((frame_number * height + y) * width + x) * 3;
    float3 color = (float3)((float)input_pixels[index],
        (float)input_pixels[index + 1], (float)input_pixels[index + 2]);
    if (apply_shape_mask != 0) {
        const float alpha = (float)shape_alpha[y * width + x] * (1.0f / 255.0f);
        color *= alpha;
    }
    return color;
}

__kernel void pg_rotate_rgb_video_frames(
    __global const uchar *input_pixels,
    __global const uchar *shape_alpha,
    __global uchar *output_pixels,
    const int apply_shape_mask,
    const int width,
    const int height,
    const int first_frame,
    const int total_frames,
    const float rotation_degrees,
    const float direction_sign)
{
    const int x = (int)get_global_id(0);
    const int y = (int)get_global_id(1);
    const int batch_frame = (int)get_global_id(2);
    const int batch_count = (int)get_global_size(2);
    if (x >= width || y >= height || batch_frame >= batch_count) return;
    const int frame_number = first_frame + batch_frame;
    const float progress = (total_frames <= 1) ? 1.0f
        : (float)frame_number / (float)(total_frames - 1);
    const float angle = rotation_degrees * direction_sign * progress
        * 0.01745329251994329577f;
    const float cs = cos(angle);
    const float sn = sin(angle);
    const float cx = ((float)width - 1.0f) * 0.5f;
    const float cy = ((float)height - 1.0f) * 0.5f;
    const float dx = (float)x - cx;
    const float dy = (float)y - cy;
    const float sx = cx + cs * dx + sn * dy;
    const float sy = cy - sn * dx + cs * dy;
    const int x0 = (int)floor(sx);
    const int y0 = (int)floor(sy);
    const float tx = sx - (float)x0;
    const float ty = sy - (float)y0;
    const float3 c00 = pg_read_rgb(
        input_pixels, shape_alpha, apply_shape_mask,
        batch_frame, width, height, x0, y0);
    float3 result = c00;
    if (fabs(angle) > 1.0e-7f) {
        const float3 c10 = pg_read_rgb(
            input_pixels, shape_alpha, apply_shape_mask,
            batch_frame, width, height, x0 + 1, y0);
        const float3 c01 = pg_read_rgb(
            input_pixels, shape_alpha, apply_shape_mask,
            batch_frame, width, height, x0, y0 + 1);
        const float3 c11 = pg_read_rgb(
            input_pixels, shape_alpha, apply_shape_mask,
            batch_frame, width, height, x0 + 1, y0 + 1);
        result = mix(mix(c00, c10, tx), mix(c01, c11, tx), ty);
    }
    const int output_index = ((batch_frame * height + y) * width + x) * 3;
    output_pixels[output_index] = convert_uchar_sat_rte(result.x);
    output_pixels[output_index + 1] = convert_uchar_sat_rte(result.y);
    output_pixels[output_index + 2] = convert_uchar_sat_rte(result.z);
}
"""

OPENCL_CURSOR_ROTATION_KERNEL_SOURCE = r"""
__kernel void pg_cursor_rotate_rgb(
    __global const uchar *input_pixels,
    __global uchar *output_pixels,
    const int width,
    const int height,
    const float m00, const float m01, const float m02,
    const float m10, const float m11, const float m12)
{
    const int x = (int)get_global_id(0);
    const int y = (int)get_global_id(1);
    if (x >= width || y >= height) return;

    const float ox = (float)x + 0.5f;
    const float oy = (float)y + 0.5f;
    const float sx_edge = m00 * ox + m01 * oy + m02;
    const float sy_edge = m10 * ox + m11 * oy + m12;
    const int period_x = max(1, width * 2);
    const int period_y = max(1, height * 2);
    int sx = ((int)floor(sx_edge)) % period_x;
    int sy = ((int)floor(sy_edge)) % period_y;
    if (sx < 0) sx += period_x;
    if (sy < 0) sy += period_y;
    if (sx >= width) sx = period_x - 1 - sx;
    if (sy >= height) sy = period_y - 1 - sy;

    const int source_index = (sy * width + sx) * 3;
    const int output_index = (y * width + x) * 3;
    output_pixels[output_index] = input_pixels[source_index];
    output_pixels[output_index + 1] = input_pixels[source_index + 1];
    output_pixels[output_index + 2] = input_pixels[source_index + 2];
}
"""


OPENCL_IMAGE_PROCESSING_KERNEL_SOURCE = r"""
__kernel void pg_build_pixel_width_map(
    __global const uchar *width_choices,
    __global int *x_map,
    const int grid_width,
    const int grid_height)
{
    const int y = (int)get_global_id(0);
    if (y >= grid_height) return;
    const int row_offset = y * grid_width;
    int x = 0;
    while (x < grid_width) {
        const int run_width = max(1, (int)width_choices[row_offset + x]);
        const int end_x = min(grid_width, x + run_width);
        for (int xx = x; xx < end_x; ++xx)
            x_map[row_offset + xx] = x;
        x = end_x;
    }
}

__kernel void pg_build_pixel_height_map(
    __global const uchar *height_choices,
    __global int *y_map,
    const int grid_width,
    const int grid_height)
{
    const int x = (int)get_global_id(0);
    if (x >= grid_width) return;
    int y = 0;
    while (y < grid_height) {
        const int run_height = max(1, (int)height_choices[y * grid_width + x]);
        const int end_y = min(grid_height, y + run_height);
        for (int yy = y; yy < end_y; ++yy)
            y_map[x * grid_height + yy] = y;
        y = end_y;
    }
}

__kernel void pg_pixelate_rgb(
    __global const uchar *input_pixels,
    __global uchar *output_pixels,
    __global const int *x_map,
    __global const int *y_map,
    const int width,
    const int height,
    const int pixel_size,
    const int grid_width,
    const int grid_height,
    const int random_width_enabled,
    const int random_height_enabled)
{
    const int x = (int)get_global_id(0);
    const int y = (int)get_global_id(1);
    if (x >= width || y >= height) return;

    const int grid_x = min(grid_width - 1, x / pixel_size);
    const int grid_y = y / pixel_size;
    const int source_grid_y = random_height_enabled
        ? y_map[grid_x * grid_height + grid_y] : grid_y;
    const int source_grid_x = random_width_enabled
        ? x_map[source_grid_y * grid_width + grid_x] : grid_x;
    const int source_x = min(width - 1, source_grid_x * pixel_size);
    const int source_y = min(height - 1, source_grid_y * pixel_size);
    const int source_index = (source_y * width + source_x) * 3;
    const int output_index = (y * width + x) * 3;
    output_pixels[output_index] = input_pixels[source_index];
    output_pixels[output_index + 1] = input_pixels[source_index + 1];
    output_pixels[output_index + 2] = input_pixels[source_index + 2];
}

__kernel void pg_build_pixel_width_map_batch(
    __global const uchar *width_choices,
    __global int *x_map,
    const int grid_width,
    const int grid_height,
    const int batch_count)
{
    const int y = (int)get_global_id(0);
    const int frame = (int)get_global_id(1);
    if (y >= grid_height || frame >= batch_count) return;
    const int row_offset = (frame * grid_height + y) * grid_width;
    int x = 0;
    while (x < grid_width) {
        const int run_width = max(1, (int)width_choices[row_offset + x]);
        const int end_x = min(grid_width, x + run_width);
        for (int xx = x; xx < end_x; ++xx)
            x_map[row_offset + xx] = x;
        x = end_x;
    }
}

__kernel void pg_build_pixel_height_map_batch(
    __global const uchar *height_choices,
    __global int *y_map,
    const int grid_width,
    const int grid_height,
    const int batch_count)
{
    const int x = (int)get_global_id(0);
    const int frame = (int)get_global_id(1);
    if (x >= grid_width || frame >= batch_count) return;
    const int frame_offset = frame * grid_height * grid_width;
    int y = 0;
    while (y < grid_height) {
        const int run_height = max(1, (int)height_choices[frame_offset + y * grid_width + x]);
        const int end_y = min(grid_height, y + run_height);
        for (int yy = y; yy < end_y; ++yy)
            y_map[frame_offset + x * grid_height + yy] = y;
        y = end_y;
    }
}

__kernel void pg_expand_rgb_grid_batch(
    __global const uchar *input_grids,
    __global uchar *output_frames,
    __global const int *x_map,
    __global const int *y_map,
    const int output_width,
    const int output_height,
    const int pixel_size,
    const int grid_width,
    const int grid_height,
    const int batch_count,
    const int random_width_enabled,
    const int random_height_enabled)
{
    const int x = (int)get_global_id(0);
    const int y = (int)get_global_id(1);
    const int frame = (int)get_global_id(2);
    if (x >= output_width || y >= output_height || frame >= batch_count) return;
    const int grid_x = min(grid_width - 1, x / pixel_size);
    const int grid_y = min(grid_height - 1, y / pixel_size);
    const int source_grid_y = random_height_enabled
        ? y_map[frame * grid_height * grid_width + grid_x * grid_height + grid_y]
        : grid_y;
    const int source_grid_x = random_width_enabled
        ? x_map[(frame * grid_height + source_grid_y) * grid_width + grid_x]
        : grid_x;
    const int source_index = ((frame * grid_height + source_grid_y) * grid_width
        + source_grid_x) * 3;
    const int output_index = ((frame * output_height + y) * output_width + x) * 3;
    output_frames[output_index] = input_grids[source_index];
    output_frames[output_index + 1] = input_grids[source_index + 1];
    output_frames[output_index + 2] = input_grids[source_index + 2];
}

__kernel void pg_grayscale_rgb(
    __global const uchar *input_pixels,
    __global uchar *output_pixels,
    const int pixel_count,
    const int levels)
{
    const int index = (int)get_global_id(0);
    if (index >= pixel_count) return;
    const int offset = index * 3;
    const uint red = (uint)input_pixels[offset];
    const uint green = (uint)input_pixels[offset + 1];
    const uint blue = (uint)input_pixels[offset + 2];
    uint luminance = (77u * red + 150u * green + 29u * blue + 128u) >> 8;
    if (levels < 256) {
        const uint intervals = (uint)(levels - 1);
        const uint shade = (luminance * intervals + 127u) / 255u;
        luminance = (shade * 255u + intervals / 2u) / intervals;
    }
    const uchar value = (uchar)luminance;
    output_pixels[offset] = value;
    output_pixels[offset + 1] = value;
    output_pixels[offset + 2] = value;
}
"""


OPENCL_CRT_KERNEL_SOURCE = r"""
inline float3 pg_crt_read_rgb(
    __global const uchar *input_pixels,
    const int frame_index,
    const int width,
    const int height,
    const int x,
    const int y)
{
    const int sx = clamp(x, 0, width - 1);
    const int sy = clamp(y, 0, height - 1);
    const int index = ((frame_index * height + sy) * width + sx) * 3;
    return (float3)(
        (float)input_pixels[index],
        (float)input_pixels[index + 1],
        (float)input_pixels[index + 2]);
}

__kernel void pg_apply_crt_effects(
    __global const uchar *input_pixels,
    __global uchar *output_pixels,
    const int width,
    const int height,
    const int effect_id)
{
    const int x = (int)get_global_id(0);
    const int y = (int)get_global_id(1);
    const int frame_index = (int)get_global_id(2);
    if (x >= width || y >= height) return;

    const float3 original = pg_crt_read_rgb(
        input_pixels, frame_index, width, height, x, y);
    float3 result = original;

    if (effect_id == 15) { // True Scanlines: black every even-numbered (1-based) row
        result = ((y & 1) == 1) ? (float3)(0.0f, 0.0f, 0.0f) : original;
    } else if (effect_id == 16) { // True Scanlines 2x: two image rows, then two black rows
        result = ((y & 3) >= 2) ? (float3)(0.0f, 0.0f, 0.0f) : original;
    } else if (effect_id == 17) { // True Scanlines 1+2: one image row, then two black rows
        result = ((y % 3) != 0) ? (float3)(0.0f, 0.0f, 0.0f) : original;
    } else if (effect_id == 18) { // True Scanlines 2+3: two image rows, then three black rows
        result = ((y % 5) >= 2) ? (float3)(0.0f, 0.0f, 0.0f) : original;
    }

    const int output_index = ((frame_index * height + y) * width + x) * 3;
    output_pixels[output_index] = convert_uchar_sat_rte(result.x);
    output_pixels[output_index + 1] = convert_uchar_sat_rte(result.y);
    output_pixels[output_index + 2] = convert_uchar_sat_rte(result.z);
}
"""


class OpenCLFractalRenderer:
    """OpenCL escape-time renderer; one work-item computes one image pixel."""

    def __init__(self, device):
        if cl is None:
            raise RuntimeError(
                "PyOpenCL is unavailable. Rebuild Pixel Generator with the provided "
                "build_windows.bat and install a current NVIDIA graphics driver. "
                f"Details: {OPENCL_IMPORT_ERROR}"
            )
        self.device = device
        self._crt_lock = threading.Lock()
        self._crt_program = None
        try:
            self.context = cl.Context(devices=[device])
            self.queue = cl.CommandQueue(self.context, device=device)
            self.program = cl.Program(
                self.context, OPENCL_FRACTAL_KERNEL_SOURCE
            ).build(options=["-cl-std=CL1.2"])
            self.kernel = cl.Kernel(self.program, "fractal_escape")
            self.render_kernel = cl.Kernel(self.program, "fractal_render")
        except Exception as exc:
            raise RuntimeError(
                f"Could not initialize OpenCL on {opencl_device_label(device)}. "
                "Update the GPU driver and verify that its OpenCL runtime is installed. "
                f"OpenCL details: {type(exc).__name__}: {exc}"
            ) from exc

    def _ensure_video_kernels(self):
        """Build the lightweight video kernels lazily on the selected OpenCL device."""
        if getattr(self, "video_program", None) is not None:
            return
        try:
            self.video_program = cl.Program(
                self.context, OPENCL_VIDEO_KERNEL_SOURCE
            ).build(options=["-cl-std=CL1.2"])
            self.random_video_kernel = cl.Kernel(
                self.video_program, "pg_random_rotated_video_frames"
            )
            self.rotate_video_kernel = cl.Kernel(
                self.video_program, "pg_rotate_rgb_video_frames"
            )
            self._rotate_shape_mask_key = None
            self._rotate_shape_mask_buffer = None
            self._empty_shape_mask_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY, size=1
            )
        except Exception as exc:
            self.video_program = None
            raise RuntimeError(
                f"Could not compile the OpenCL video kernels on "
                f"{opencl_device_label(self.device)}: {type(exc).__name__}: {exc}"
            ) from exc

    def _ensure_cursor_rotation_kernel(self):
        """Compile the interactive cursor-rotation kernel once per GPU renderer."""
        if getattr(self, "_cursor_rotation_kernel", None) is not None:
            return
        program = cl.Program(
            self.context, OPENCL_CURSOR_ROTATION_KERNEL_SOURCE
        ).build(options=["-cl-std=CL1.2"])
        self._cursor_rotation_program = program
        self._cursor_rotation_kernel = cl.Kernel(program, "pg_cursor_rotate_rgb")

    def rotate_cursor_rgb(self, image, inverse_matrix):
        """Rotate one RGB image on OpenCL, retaining the source buffer between drags."""
        self._ensure_cursor_rotation_kernel()
        # Keep a strong reference to the PIL source so its identity cannot be reused.
        source_is_cached = (
            getattr(self, "_cursor_rotation_source_image", None) is image
        )
        if source_is_cached:
            height, width, channels = self._cursor_rotation_source_shape
        else:
            source_image = image.convert("RGB")
            pixels = np.ascontiguousarray(np.asarray(source_image, dtype=np.uint8))
            height, width, channels = pixels.shape
        if channels != 3 or width < 1 or height < 1:
            raise ValueError("OpenCL cursor rotation requires a non-empty RGB image.")
        required_bytes = int(width * height * 3)
        if (not source_is_cached
                or getattr(self, "_cursor_rotation_source_capacity", 0) < required_bytes):
            self._cursor_rotation_input_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY, size=required_bytes
            )
            cl.enqueue_copy(
                self.queue, self._cursor_rotation_input_buffer,
                pixels, is_blocking=False,
            )
            self._cursor_rotation_source_image = image
            self._cursor_rotation_source_shape = (height, width, channels)
            self._cursor_rotation_source_capacity = required_bytes
        if (getattr(self, "_cursor_rotation_output_buffer", None) is None
                or getattr(self, "_cursor_rotation_output_capacity", 0) < required_bytes):
            self._cursor_rotation_output_buffer = cl.Buffer(
                self.context, cl.mem_flags.WRITE_ONLY, size=required_bytes
            )
            self._cursor_rotation_output_capacity = required_bytes
        inverse = np.asarray(inverse_matrix, dtype=np.float32).reshape(3, 3)
        self._cursor_rotation_kernel(
            self.queue, (width, height), None,
            self._cursor_rotation_input_buffer,
            self._cursor_rotation_output_buffer,
            np.int32(width), np.int32(height),
            np.float32(inverse[0, 0]), np.float32(inverse[0, 1]), np.float32(inverse[0, 2]),
            np.float32(inverse[1, 0]), np.float32(inverse[1, 1]), np.float32(inverse[1, 2]),
        )
        # Allocate from the cached dimensions, not ``pixels``: on cache hits
        # the source array is intentionally not rebuilt or copied from the host.
        # Referencing ``pixels`` here used to raise UnboundLocalError on the
        # second drag update, causing _refresh_image_preview to silently fall
        # back to the CPU renderer.
        output = np.empty((height, width, 3), dtype=np.uint8)
        cl.enqueue_copy(
            self.queue, output, self._cursor_rotation_output_buffer,
            is_blocking=True,
        )
        return Image.fromarray(output, mode="RGB")


    def _ensure_image_processing_kernels(self):
        """Compile GPU pixel-doubling and grayscale kernels once per device."""
        if getattr(self, "_image_processing_program", None) is not None:
            return
        program = cl.Program(
            self.context, OPENCL_IMAGE_PROCESSING_KERNEL_SOURCE
        ).build(options=["-cl-std=CL1.2"])
        self._image_processing_program = program
        self._pixel_width_map_kernel = cl.Kernel(
            program, "pg_build_pixel_width_map"
        )
        self._pixel_height_map_kernel = cl.Kernel(
            program, "pg_build_pixel_height_map"
        )
        self._pixelate_rgb_kernel = cl.Kernel(program, "pg_pixelate_rgb")
        self._grayscale_rgb_kernel = cl.Kernel(program, "pg_grayscale_rgb")
        self._pixel_width_map_batch_kernel = cl.Kernel(
            program, "pg_build_pixel_width_map_batch"
        )
        self._pixel_height_map_batch_kernel = cl.Kernel(
            program, "pg_build_pixel_height_map_batch"
        )
        self._expand_rgb_grid_batch_kernel = cl.Kernel(
            program, "pg_expand_rgb_grid_batch"
        )

    def pixelate_rgb(
        self, image, pixel_size=1, random_pixel_width=False,
        random_width_seed=None, random_pixel_height=False,
        random_height_seed=None,
    ):
        """Pixel-double an RGB image on OpenCL with optional variable run sizes."""
        self._ensure_image_processing_kernels()
        pixel_size = int(pixel_size)
        if not 1 <= pixel_size <= 32:
            raise ValueError("Pixel size must be between 1x1 and 32x32.")
        source_is_cached = (
            getattr(self, "_pixelate_source_image", None) is image
            and getattr(self, "_pixelate_source_buffer", None) is not None
        )
        if source_is_cached:
            height, width = self._pixelate_source_shape
        else:
            source_pixels = np.ascontiguousarray(
                np.asarray(image.convert("RGB"), dtype=np.uint8)
            )
            height, width, channels = source_pixels.shape
            if channels != 3 or width < 1 or height < 1:
                raise ValueError("OpenCL pixel doubling requires a non-empty RGB image.")
        grid_width = (width + pixel_size - 1) // pixel_size
        grid_height = (height + pixel_size - 1) // pixel_size
        required_bytes = int(width * height * 3)
        if (not source_is_cached
                or getattr(self, "_pixelate_source_capacity", 0) < required_bytes):
            self._pixelate_source_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY, size=required_bytes
            )
            cl.enqueue_copy(
                self.queue, self._pixelate_source_buffer,
                source_pixels, is_blocking=False,
            )
            self._pixelate_source_image = image
            self._pixelate_source_shape = (height, width)
            self._pixelate_source_capacity = required_bytes

        if random_pixel_width:
            rng = (
                np.random.Generator(np.random.PCG64DXSM(int(random_width_seed)))
                if random_width_seed is not None else create_random_generator()
            )
            width_choices = np.ascontiguousarray(
                sample_pixel_length_choices(
                    rng, (grid_height, grid_width), _PIXEL_WIDTH_PROBABILITIES
                )
            )
            choices_buffer = cl.Buffer(
                self.context,
                cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
                hostbuf=width_choices,
            )
            x_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_WRITE,
                size=int(grid_width * grid_height * np.dtype(np.int32).itemsize),
            )
            self._pixel_width_map_kernel(
                self.queue, (grid_height,), None,
                choices_buffer, x_map_buffer,
                np.int32(grid_width), np.int32(grid_height),
            )
        else:
            x_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY, size=np.dtype(np.int32).itemsize
            )

        if random_pixel_height:
            rng = (
                np.random.Generator(np.random.PCG64DXSM(int(random_height_seed)))
                if random_height_seed is not None else create_random_generator()
            )
            height_choices = np.ascontiguousarray(
                sample_pixel_length_choices(
                    rng, (grid_height, grid_width), _PIXEL_HEIGHT_PROBABILITIES
                )
            )
            height_buffer = cl.Buffer(
                self.context,
                cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
                hostbuf=height_choices,
            )
            y_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_WRITE,
                size=int(grid_width * grid_height * np.dtype(np.int32).itemsize),
            )
            self._pixel_height_map_kernel(
                self.queue, (grid_width,), None,
                height_buffer, y_map_buffer,
                np.int32(grid_width), np.int32(grid_height),
            )
        else:
            y_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY, size=np.dtype(np.int32).itemsize
            )

        output_bytes = required_bytes
        if (getattr(self, "_pixelate_output_buffer", None) is None
                or getattr(self, "_pixelate_output_capacity", 0) < output_bytes):
            self._pixelate_output_buffer = cl.Buffer(
                self.context, cl.mem_flags.WRITE_ONLY, size=output_bytes
            )
            self._pixelate_output_capacity = output_bytes
        self._pixelate_rgb_kernel(
            self.queue, (width, height), None,
            self._pixelate_source_buffer, self._pixelate_output_buffer,
            x_map_buffer, y_map_buffer,
            np.int32(width), np.int32(height),
            np.int32(pixel_size), np.int32(grid_width), np.int32(grid_height),
            np.int32(bool(random_pixel_width)),
            np.int32(bool(random_pixel_height)),
        )
        output = np.empty((height, width, 3), dtype=np.uint8)
        cl.enqueue_copy(
            self.queue, output, self._pixelate_output_buffer, is_blocking=True
        )
        return Image.fromarray(output, mode="RGB")

    def expand_rgb_grid_batch(
        self, grids, output_width, output_height, pixel_size=1,
        width_choices=None, height_choices=None,
    ):
        """Expand RGB frame grids with optional random horizontal/vertical runs."""
        self._ensure_image_processing_kernels()
        source = np.asarray(grids, dtype=np.uint8)
        if source.ndim != 4 or source.shape[-1] != 3:
            raise ValueError("OpenCL grid expansion expects (N, H, W, 3) RGB grids.")
        source = np.ascontiguousarray(source)
        batch_count, grid_height, grid_width, _channels = source.shape
        output_width, output_height = int(output_width), int(output_height)
        pixel_size = int(pixel_size)
        if min(batch_count, grid_width, grid_height, output_width, output_height, pixel_size) < 1:
            raise ValueError("OpenCL grid expansion dimensions must be positive.")
        expected_grid_width = (output_width + pixel_size - 1) // pixel_size
        expected_grid_height = (output_height + pixel_size - 1) // pixel_size
        if (grid_width, grid_height) != (expected_grid_width, expected_grid_height):
            raise ValueError("Source grid dimensions do not match output resolution and pixel size.")

        random_width_enabled = width_choices is not None
        random_height_enabled = height_choices is not None
        if random_width_enabled:
            width_values = np.ascontiguousarray(np.asarray(width_choices, dtype=np.uint8))
            if width_values.shape != (batch_count, grid_height, grid_width):
                raise ValueError("Random-width choices must match the RGB grid batch.")
            if np.any((width_values < 1) | (width_values > 4)):
                raise ValueError("Random pixel widths must be between 1 and 4.")
            width_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
                hostbuf=width_values,
            )
            x_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_WRITE,
                size=int(batch_count * grid_height * grid_width * np.dtype(np.int32).itemsize),
            )
            self._pixel_width_map_batch_kernel(
                self.queue, (grid_height, batch_count), None,
                width_buffer, x_map_buffer, np.int32(grid_width),
                np.int32(grid_height), np.int32(batch_count),
            )
        else:
            x_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY,
                size=np.dtype(np.int32).itemsize,
            )

        if random_height_enabled:
            height_values = np.ascontiguousarray(np.asarray(height_choices, dtype=np.uint8))
            if height_values.shape != (batch_count, grid_height, grid_width):
                raise ValueError("Random-height choices must match the RGB grid batch.")
            if np.any((height_values < 1) | (height_values > 4)):
                raise ValueError("Random pixel heights must be between 1 and 4.")
            height_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
                hostbuf=height_values,
            )
            y_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_WRITE,
                size=int(batch_count * grid_height * grid_width * np.dtype(np.int32).itemsize),
            )
            self._pixel_height_map_batch_kernel(
                self.queue, (grid_width, batch_count), None,
                height_buffer, y_map_buffer, np.int32(grid_width),
                np.int32(grid_height), np.int32(batch_count),
            )
        else:
            y_map_buffer = cl.Buffer(
                self.context, cl.mem_flags.READ_ONLY,
                size=np.dtype(np.int32).itemsize,
            )

        source_buffer = cl.Buffer(
            self.context, cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
            hostbuf=source,
        )
        output_shape = (batch_count, output_height, output_width, 3)
        output = np.empty(output_shape, dtype=np.uint8)
        output_buffer = cl.Buffer(
            self.context, cl.mem_flags.WRITE_ONLY, size=int(output.nbytes)
        )
        self._expand_rgb_grid_batch_kernel(
            self.queue, (output_width, output_height, batch_count), None,
            source_buffer, output_buffer, x_map_buffer, y_map_buffer,
            np.int32(output_width), np.int32(output_height),
            np.int32(pixel_size), np.int32(grid_width), np.int32(grid_height),
            np.int32(batch_count), np.int32(random_width_enabled),
            np.int32(random_height_enabled),
        )
        cl.enqueue_copy(self.queue, output, output_buffer, is_blocking=True)
        return output

    def grayscale_rgb_batch(self, frames, depth=24):
        """Convert one RGB image or a frame batch to depth-quantized grayscale on GPU."""
        self._ensure_image_processing_kernels()
        array = np.asarray(frames, dtype=np.uint8)
        if array.ndim not in (3, 4) or array.shape[-1] != 3:
            raise ValueError("OpenCL grayscale expects RGB image or RGB frame batch data.")
        contiguous = np.ascontiguousarray(array)
        pixel_count = int(contiguous.size // 3)
        if pixel_count < 1:
            return contiguous.copy()
        levels = min(256, 1 << max(1, min(24, int(depth))))
        byte_count = int(contiguous.nbytes)
        input_buffer = cl.Buffer(
            self.context,
            cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
            hostbuf=contiguous,
        )
        output_buffer = cl.Buffer(
            self.context, cl.mem_flags.WRITE_ONLY, size=byte_count
        )
        self._grayscale_rgb_kernel(
            self.queue, (pixel_count,), None,
            input_buffer, output_buffer,
            np.int32(pixel_count), np.int32(levels),
        )
        output = np.empty_like(contiguous)
        cl.enqueue_copy(self.queue, output, output_buffer, is_blocking=True)
        return output

    def _ensure_crt_kernels(self):
        """Compile the CRT post-processing kernels lazily on this OpenCL device."""
        if self._crt_program is not None:
            return
        try:
            self._crt_program = cl.Program(
                self.context, OPENCL_CRT_KERNEL_SOURCE
            ).build(options=["-cl-std=CL1.2"])
            self.crt_effect_kernel = cl.Kernel(
                self._crt_program, "pg_apply_crt_effects"
            )
        except Exception as exc:
            self._crt_program = None
            raise RuntimeError(
                f"Could not compile CRT shader kernels on "
                f"{opencl_device_label(self.device)}: {type(exc).__name__}: {exc}"
            ) from exc

    def apply_crt_effect_batch(self, rgb_frames, effect):
        """Apply one CRT shader to an H×W×3 frame or N×H×W×3 batch on the GPU."""
        effect_ids = {
            "True Scanlines": 15,
            "True Scanlines 2x": 16,
            "True Scanlines 1+2": 17,
            "True Scanlines 2+3": 18,
        }
        if effect not in effect_ids:
            raise ValueError(f"Unsupported OpenCL CRT shader: {effect!r}")
        frames = np.asarray(rgb_frames, dtype=np.uint8)
        if frames.ndim == 3:
            frames = frames[np.newaxis, ...]
        if frames.ndim != 4 or frames.shape[-1] != 3:
            raise ValueError("CRT shader input must have shape (frames, height, width, 3).")
        frames = np.ascontiguousarray(frames)
        frame_count, height, width, _channels = frames.shape
        if frame_count < 1 or width < 1 or height < 1:
            raise ValueError("CRT shader frames must have positive dimensions.")
        self._ensure_crt_kernels()
        flags = cl.mem_flags
        required_bytes = frames.nbytes
        with self._crt_lock:
            if (getattr(self, "_crt_input_buffer", None) is None
                    or getattr(self, "_crt_buffer_capacity", 0) < required_bytes):
                self._crt_input_buffer = cl.Buffer(
                    self.context, flags.READ_ONLY, size=required_bytes
                )
                self._crt_output_buffer = cl.Buffer(
                    self.context, flags.WRITE_ONLY, size=required_bytes
                )
                self._crt_buffer_capacity = required_bytes
            cl.enqueue_copy(
                self.queue, self._crt_input_buffer, frames, is_blocking=False
            )
            self.crt_effect_kernel(
                self.queue, (width, height, frame_count), None,
                self._crt_input_buffer, self._crt_output_buffer,
                np.int32(width), np.int32(height),
                np.int32(effect_ids[effect]),
            )
            output = np.empty_like(frames)
            cl.enqueue_copy(
                self.queue, output, self._crt_output_buffer, is_blocking=True
            )
        return output

    def render_random_video_batch(
        self, width, height, depth, pixel_size, bilinear, palette,
        seed, first_frame, total_frames, rotation_degrees,
        rotation_direction, batch_frames,
    ):
        """Generate fresh random frames and rotate them in one OpenCL pass."""
        self._ensure_video_kernels()
        width, height, depth = int(width), int(height), int(depth)
        pixel_size = int(pixel_size)
        first_frame, total_frames = int(first_frame), int(total_frames)
        batch_frames = int(batch_frames)
        palette = np.ascontiguousarray(palette, dtype=np.uint8).reshape(-1, 3)
        if width < 1 or height < 1 or batch_frames < 1:
            raise ValueError("OpenCL video frame dimensions and batch size must be positive.")
        grid_width = (width + pixel_size - 1) // pixel_size
        grid_height = (height + pixel_size - 1) // pixel_size
        channel_bits = _depth_channel_bits(depth) if depth > 8 else (8, 8, 8)
        direction_sign = 1.0 if str(rotation_direction) == "Clockwise" else -1.0
        flags = cl.mem_flags
        palette_key = palette.tobytes()
        if getattr(self, "_video_palette_key", None) != palette_key:
            self._video_palette_buffer = cl.Buffer(
                self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=palette
            )
            self._video_palette_key = palette_key
        palette_buffer = self._video_palette_buffer
        required_bytes = batch_frames * width * height * 3
        if (getattr(self, "_random_video_output_buffer", None) is None
                or getattr(self, "_random_video_output_capacity", 0) < required_bytes):
            self._random_video_output_buffer = cl.Buffer(
                self.context, flags.WRITE_ONLY, size=required_bytes
            )
            self._random_video_output_capacity = required_bytes
        output_buffer = self._random_video_output_buffer
        self.random_video_kernel(
            self.queue, (width, height, batch_frames), None,
            output_buffer,
            np.int32(width), np.int32(height), np.int32(depth),
            np.int32(pixel_size), np.int32(bool(bilinear)),
            np.int32(len(palette)),
            np.int32(channel_bits[0]), np.int32(channel_bits[1]),
            np.int32(channel_bits[2]), np.int32(grid_width), np.int32(grid_height),
            palette_buffer, np.uint32(seed), np.int32(first_frame),
            np.int32(total_frames), np.float32(rotation_degrees),
            np.float32(direction_sign),
        )
        output = np.empty((batch_frames, height, width, 3), dtype=np.uint8)
        cl.enqueue_copy(self.queue, output, output_buffer, is_blocking=True)
        return output

    def rotate_rgb_batch(
        self, rgb_frames, first_frame, total_frames,
        rotation_degrees, rotation_direction, screen_shape="Default",
        rotation_safe=False,
    ):
        """Rotate RGB frames and their mask together, optionally fitting the mask inside the canvas."""
        self._ensure_video_kernels()
        frames = np.ascontiguousarray(rgb_frames, dtype=np.uint8)
        if frames.ndim != 4 or frames.shape[-1] != 3:
            raise ValueError("RGB video batch must have shape (frames, height, width, 3).")
        batch_frames, height, width, _channels = frames.shape
        if batch_frames < 1 or width < 1 or height < 1:
            raise ValueError("OpenCL rotation batch must contain at least one image.")
        direction_sign = 1.0 if str(rotation_direction) == "Clockwise" else -1.0
        flags = cl.mem_flags
        required_bytes = frames.nbytes
        if (getattr(self, "_rotate_video_input_buffer", None) is None
                or getattr(self, "_rotate_video_buffer_capacity", 0) < required_bytes):
            self._rotate_video_input_buffer = cl.Buffer(
                self.context, flags.READ_ONLY, size=required_bytes
            )
            self._rotate_video_output_buffer = cl.Buffer(
                self.context, flags.WRITE_ONLY, size=required_bytes
            )
            self._rotate_video_buffer_capacity = required_bytes
        input_buffer = self._rotate_video_input_buffer
        output_buffer = self._rotate_video_output_buffer
        selected_shape = normalize_screen_shape(screen_shape)
        apply_shape_mask = int(selected_shape != "Default")
        if apply_shape_mask:
            mask_rotation_safe = bool(rotation_safe and float(rotation_degrees) > 0.0)
            mask_key = (width, height, selected_shape, mask_rotation_safe)
            if (getattr(self, "_rotate_shape_mask_key", None) != mask_key
                    or getattr(self, "_rotate_shape_mask_buffer", None) is None):
                alpha_mask = np.ascontiguousarray(
                    _screen_shape_alpha_mask(
                        width, height, selected_shape,
                        rotation_safe=mask_rotation_safe,
                    ),
                    dtype=np.uint8,
                )
                self._rotate_shape_mask_buffer = cl.Buffer(
                    self.context, flags.READ_ONLY, size=alpha_mask.nbytes
                )
                cl.enqueue_copy(
                    self.queue, self._rotate_shape_mask_buffer,
                    alpha_mask, is_blocking=True,
                )
                self._rotate_shape_mask_key = mask_key
            shape_mask_buffer = self._rotate_shape_mask_buffer
        else:
            shape_mask_buffer = self._empty_shape_mask_buffer
        cl.enqueue_copy(self.queue, input_buffer, frames, is_blocking=False)
        self.rotate_video_kernel(
            self.queue, (width, height, batch_frames), None,
            input_buffer, shape_mask_buffer, output_buffer, np.int32(apply_shape_mask),
            np.int32(width), np.int32(height), np.int32(first_frame),
            np.int32(total_frames), np.float32(rotation_degrees),
            np.float32(direction_sign),
        )
        output = np.empty_like(frames)
        cl.enqueue_copy(self.queue, output, output_buffer, is_blocking=True)
        return output

    def iter_escape_chunks(
        self,
        x_coordinates,
        y_coordinates,
        fractal_code,
        max_iterations,
        julia_c_real,
        julia_c_imag,
        phoenix_p_real,
        phoenix_p_imag,
        chunk_rows=OPENCL_GPU_CHUNK_ROWS,
    ):
        """Yield (row_start, row_end, smooth, escaped) chunks from the GPU."""
        x_coordinates = np.ascontiguousarray(x_coordinates, dtype=np.float64)
        y_coordinates = np.ascontiguousarray(y_coordinates, dtype=np.float64)
        height = int(y_coordinates.size)
        width = int(x_coordinates.size)
        if width <= 0 or height <= 0:
            raise ValueError("OpenCL fractal dimensions must be positive.")
        chunk_rows = max(1, min(int(chunk_rows), height))
        flags = cl.mem_flags
        x_buffer = cl.Buffer(
            self.context, flags.READ_ONLY | flags.COPY_HOST_PTR,
            hostbuf=x_coordinates,
        )
        y_buffer = cl.Buffer(
            self.context, flags.READ_ONLY | flags.COPY_HOST_PTR,
            hostbuf=y_coordinates,
        )
        maximum_chunk_pixels = width * chunk_rows
        smooth_buffer = cl.Buffer(
            self.context, flags.WRITE_ONLY,
            size=maximum_chunk_pixels * np.dtype(np.float32).itemsize,
        )
        escaped_buffer = cl.Buffer(
            self.context, flags.WRITE_ONLY,
            size=maximum_chunk_pixels * np.dtype(np.uint8).itemsize,
        )

        for row_start in range(0, height, chunk_rows):
            row_end = min(height, row_start + chunk_rows)
            current_rows = row_end - row_start
            smooth = np.empty((current_rows, width), dtype=np.float32)
            escaped = np.empty((current_rows, width), dtype=np.bool_)
            self.kernel(
                self.queue,
                (width, current_rows),
                None,
                x_buffer,
                y_buffer,
                smooth_buffer,
                escaped_buffer,
                np.int32(width),
                np.int32(row_start),
                np.int32(current_rows),
                np.int32(fractal_code),
                np.int32(max_iterations),
                np.float64(julia_c_real),
                np.float64(julia_c_imag),
                np.float64(phoenix_p_real),
                np.float64(phoenix_p_imag),
            )
            cl.enqueue_copy(self.queue, smooth, smooth_buffer, is_blocking=False)
            cl.enqueue_copy(self.queue, escaped, escaped_buffer, is_blocking=False)
            self.queue.finish()
            yield row_start, row_end, smooth, escaped


    def render_final_pixels(
        self,
        x_coordinates,
        y_coordinates,
        fractal_code,
        max_iterations,
        julia_c_real,
        julia_c_imag,
        phoenix_p_real,
        phoenix_p_imag,
        depth,
        color_count,
        palette_phase,
        palette_cycles,
        custom_palette_rgb=None,
    ):
        """Render final palette-index or RGB pixels entirely on the GPU.

        Unlike iter_escape_chunks(), this transfers only the final image back
        to host memory. HSV conversion and bit-depth quantization also happen
        in the OpenCL kernel, avoiding CPU post-processing in the GUI path.
        """
        x_coordinates = np.ascontiguousarray(x_coordinates, dtype=np.float64)
        y_coordinates = np.ascontiguousarray(y_coordinates, dtype=np.float64)
        height = int(y_coordinates.size)
        width = int(x_coordinates.size)
        depth = int(depth)
        color_count = int(color_count)
        if width <= 0 or height <= 0:
            raise ValueError("OpenCL fractal dimensions must be positive.")
        if not 1 <= depth <= 24:
            raise ValueError("Fractal color depth must be between 1 and 24 bits.")

        indexed = depth <= 8
        channels = 1 if indexed else 3
        output_shape = (height, width) if indexed else (height, width, 3)
        output = np.empty(output_shape, dtype=np.uint8)
        flags = cl.mem_flags
        x_buffer = cl.Buffer(
            self.context, flags.READ_ONLY | flags.COPY_HOST_PTR,
            hostbuf=x_coordinates,
        )
        y_buffer = cl.Buffer(
            self.context, flags.READ_ONLY | flags.COPY_HOST_PTR,
            hostbuf=y_coordinates,
        )
        output_buffer = cl.Buffer(
            self.context, flags.WRITE_ONLY, size=width * height * channels
        )
        if custom_palette_rgb is None:
            custom_palette_rgb = np.asarray([[0, 0, 0], [255, 255, 255]], dtype=np.uint8)
            custom_palette_count = 0
        else:
            custom_palette_rgb = np.ascontiguousarray(custom_palette_rgb, dtype=np.uint8)
            if custom_palette_rgb.ndim != 2 or custom_palette_rgb.shape[1] != 3 or custom_palette_rgb.shape[0] < 2:
                raise ValueError("Custom GPU palette must be an RGB table with at least two entries.")
            custom_palette_count = int(custom_palette_rgb.shape[0])
        custom_palette_buffer = cl.Buffer(
            self.context, flags.READ_ONLY | flags.COPY_HOST_PTR, hostbuf=custom_palette_rgb
        )
        channel_bits = _depth_channel_bits(depth) if not indexed else (8, 8, 8)

        self.render_kernel(
            self.queue,
            (width, height),
            None,
            x_buffer,
            y_buffer,
            output_buffer,
            np.int32(width),
            np.int32(fractal_code),
            np.int32(max_iterations),
            np.float64(julia_c_real),
            np.float64(julia_c_imag),
            np.float64(phoenix_p_real),
            np.float64(phoenix_p_imag),
            np.int32(depth),
            np.int32(color_count),
            np.float32(palette_phase),
            np.float32(palette_cycles),
            custom_palette_buffer,
            np.int32(custom_palette_count),
            np.int32(channel_bits[0]),
            np.int32(channel_bits[1]),
            np.int32(channel_bits[2]),
        )
        cl.enqueue_copy(self.queue, output, output_buffer, is_blocking=False)
        self.queue.finish()
        return output


def get_opencl_renderer(device=None):
    """Return a cached renderer, defaulting to the preferred available GPU."""
    if device is None:
        devices, error = list_opencl_gpu_devices()
        if not devices:
            raise RuntimeError(error or "No OpenCL GPU is available.")
        device = devices[0]
    key = (
        str(getattr(device, "vendor", "")),
        str(getattr(device, "name", "")),
        str(getattr(device, "driver_version", "")),
    )
    with _OPENCL_RENDERER_LOCK:
        renderer = _OPENCL_RENDERER_CACHE.get(key)
        if renderer is None:
            renderer = OpenCLFractalRenderer(device)
            _OPENCL_RENDERER_CACHE[key] = renderer
        return renderer


def _render_backend_fingerprint(device):
    """Identify the CPU, GPU, and runtime versions that affect backend tuning."""
    return {
        "processor": platform.processor() or platform.uname().processor or "unknown",
        "machine": platform.machine(),
        "numba_version": str(numba.__version__),
        "numba_threads": int(numba.config.NUMBA_NUM_THREADS),
        "pyopencl_version": str(getattr(cl, "VERSION_TEXT", "unavailable")),
        "gpu_vendor": str(getattr(device, "vendor", "")),
        "gpu_name": str(getattr(device, "name", "")),
        "gpu_driver": str(getattr(device, "driver_version", "")),
        "tuning_version": OPENCL_TUNING_VERSION,
    }


def _render_resolution_tier(width, height):
    pixels = int(width) * int(height)
    if pixels <= 640 * 480:
        return "small"
    if pixels <= 1920 * 1080:
        return "medium"
    return "large"


def _backend_benchmark_dimensions(width, height):
    """Choose a representative benchmark size without making huge previews."""
    width = int(width)
    height = int(height)
    longest = max(width, height)
    if longest <= 640:
        return max(32, width), max(24, height)
    target_longest = 1024 if longest <= 1920 else 1600
    scale = target_longest / float(longest)
    return max(32, int(round(width * scale))), max(24, int(round(height * scale)))


def _benchmark_cpu_escape(
    x_coordinates, y_coordinates, fractal_code, iterations,
    julia_c_real, julia_c_imag, phoenix_p_real, phoenix_p_imag,
):
    for row_start in range(0, len(y_coordinates), 48):
        row_end = min(len(y_coordinates), row_start + 48)
        _fractal_escape_numba(
            x_coordinates, y_coordinates[row_start:row_end], fractal_code,
            iterations, julia_c_real, julia_c_imag,
            phoenix_p_real, phoenix_p_imag,
        )


def _benchmark_opencl_escape(
    renderer, x_coordinates, y_coordinates, fractal_code, iterations,
    julia_c_real, julia_c_imag, phoenix_p_real, phoenix_p_imag,
):
    for _row_start, _row_end, _smooth, _escaped in renderer.iter_escape_chunks(
        x_coordinates, y_coordinates, fractal_code, iterations,
        julia_c_real, julia_c_imag, phoenix_p_real, phoenix_p_imag,
    ):
        pass


def benchmark_fractal_backends(
    width, height, fractal_type, renderer,
    repeats=OPENCL_BENCH_REPEATS, representative=True,
):
    """Benchmark complete CPU and GPU fractal renders, including color output.

    Both paths use the same seeded randomized view and 24-bit output. The GPU
    path includes device launch, final-pixel transfer and PIL image creation;
    the CPU path includes Numba escape calculation and NumPy colorization.
    This measures the work performed by the actual GUI renderer rather than
    comparing escape kernels in isolation.
    """
    if fractal_type not in FRACTAL_CODE_BY_NAME:
        raise ValueError(f"Unknown fractal family: {fractal_type!r}")
    if representative:
        bench_width, bench_height = _backend_benchmark_dimensions(width, height)
    else:
        bench_width, bench_height = max(1, int(width)), max(1, int(height))

    iterations = OPENCL_BENCH_ITERATIONS
    repeats = max(2, int(repeats))
    seed_base = 734921

    # Warm JIT compilation and OpenCL program/kernel execution on a small view.
    for backend in ("CPU", "GPU"):
        generate_fractal_image(
            48, 32, 24,
            fractal_type=fractal_type,
            max_iterations=24,
            rng=create_random_generator(DEFAULT_RANDOM_GENERATOR, seed_base),
            compute_backend=backend,
            opencl_renderer=renderer if backend == "GPU" else None,
        )

    cpu_samples = []
    gpu_samples = []
    for repeat in range(repeats):
        seed = seed_base + repeat
        started = time.perf_counter()
        cpu_image, _ = generate_fractal_image(
            bench_width, bench_height, 24,
            fractal_type=fractal_type,
            max_iterations=iterations,
            rng=create_random_generator(DEFAULT_RANDOM_GENERATOR, seed),
            compute_backend="CPU",
        )
        cpu_samples.append(time.perf_counter() - started)
        del cpu_image

        started = time.perf_counter()
        gpu_image, _ = generate_fractal_image(
            bench_width, bench_height, 24,
            fractal_type=fractal_type,
            max_iterations=iterations,
            rng=create_random_generator(DEFAULT_RANDOM_GENERATOR, seed),
            compute_backend="GPU",
            opencl_renderer=renderer,
        )
        gpu_samples.append(time.perf_counter() - started)
        del gpu_image

    cpu_median = statistics.median(cpu_samples)
    gpu_median = statistics.median(gpu_samples)
    selected = "GPU" if gpu_median < cpu_median * 0.97 else "CPU"
    return {
        "selected_backend": selected,
        "cpu_median_seconds": cpu_median,
        "gpu_median_seconds": gpu_median,
        "gpu_device": opencl_device_label(renderer.device),
        "benchmark_width": bench_width,
        "benchmark_height": bench_height,
        "benchmark_scope": "complete_render_including_colorization_and_image_creation",
        "iterations": iterations,
        "repeats": repeats,
        "cpu_threads": int(numba.get_num_threads()),
        "reason": (
            "GPU was at least 3% faster for the complete rendered image."
            if selected == "GPU"
            else "CPU was faster or the complete-render difference was within the 3% safety margin."
        ),
    }


def auto_select_fractal_backend(width, height, fractal_type):
    """Choose CPU or GPU using a cached, device-specific workload benchmark."""
    thread_info = auto_optimize_numba_threads()
    devices, device_error = list_opencl_gpu_devices()
    if not devices:
        return {
            "backend": "CPU",
            "device": None,
            "cpu_threads": int(thread_info["selected_threads"]),
            "thread_info": thread_info,
            "benchmark": None,
            "reason": device_error or "No supported OpenCL GPU was found.",
            "cached": False,
        }

    try:
        renderer = get_opencl_renderer(devices[0])
    except Exception as exc:
        return {
            "backend": "CPU",
            "device": None,
            "cpu_threads": int(thread_info["selected_threads"]),
            "thread_info": thread_info,
            "benchmark": None,
            "reason": f"OpenCL initialization failed; using CPU: {exc}",
            "cached": False,
        }

    fingerprint = _render_backend_fingerprint(renderer.device)
    fingerprint["selected_cpu_threads"] = int(thread_info["selected_threads"])
    tier = _render_resolution_tier(width, height)
    key = f"{fractal_type}|{int(width)}x{int(height)}|{tier}"
    path = get_render_backend_tuning_path()

    with _RENDER_BACKEND_TUNING_LOCK:
        cached = None
        try:
            with open(path, "r", encoding="utf-8") as settings_file:
                existing_tuning = json.load(settings_file)
            if existing_tuning.get("fingerprint") == fingerprint:
                tuning = existing_tuning
                cached = tuning.get("decisions", {}).get(key)
            else:
                tuning = {"fingerprint": fingerprint, "decisions": {}}
        except (OSError, ValueError, TypeError, AttributeError):
            tuning = {"fingerprint": fingerprint, "decisions": {}}

        if isinstance(cached, dict) and cached.get("selected_backend") in ("CPU", "GPU"):
            use_gpu = cached["selected_backend"] == "GPU"
            return {
                "backend": cached["selected_backend"],
                "device": renderer.device if use_gpu else None,
                "cpu_threads": int(thread_info["selected_threads"]),
                "thread_info": thread_info,
                "benchmark": cached,
                "reason": "Loaded the saved CPU/GPU benchmark for this fractal and resolution.",
                "cached": True,
                "renderer": renderer if use_gpu else None,
            }

        try:
            benchmark = benchmark_fractal_backends(
                width, height, fractal_type, renderer
            )
        except Exception as exc:
            return {
                "backend": "CPU",
                "device": None,
                "cpu_threads": int(thread_info["selected_threads"]),
                "thread_info": thread_info,
                "benchmark": None,
                "reason": f"OpenCL benchmark failed; using CPU: {exc}",
                "cached": False,
            }

        tuning = {
            "fingerprint": fingerprint,
            "decisions": dict(tuning.get("decisions", {})),
        }
        tuning["decisions"][key] = benchmark
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        temporary_path = path + ".tmp"
        try:
            with open(temporary_path, "w", encoding="utf-8") as settings_file:
                json.dump(tuning, settings_file, indent=2)
            os.replace(temporary_path, path)
        except OSError:
            pass
        finally:
            try:
                if os.path.exists(temporary_path):
                    os.remove(temporary_path)
            except OSError:
                pass

    use_gpu = benchmark["selected_backend"] == "GPU"
    return {
        "backend": benchmark["selected_backend"],
        "device": renderer.device if use_gpu else None,
        "cpu_threads": int(thread_info["selected_threads"]),
        "thread_info": thread_info,
        "benchmark": benchmark,
        "reason": benchmark["reason"],
        "cached": False,
        "renderer": renderer if use_gpu else None,
    }


def get_numba_thread_tuning_path():
    """Return the per-user cache path for automatic CPU thread tuning."""
    return os.path.join(
        os.path.dirname(get_window_position_path()), "cpu_thread_tuning.json"
    )


def _visible_numba_cpu_count():
    """Return the logical CPU count available to Numba in this process."""
    try:
        if hasattr(os, "sched_getaffinity"):
            visible = len(os.sched_getaffinity(0))
        elif hasattr(os, "process_cpu_count"):
            visible = os.process_cpu_count()
        else:
            visible = os.cpu_count()
    except (OSError, NotImplementedError):
        visible = os.cpu_count()
    visible = visible or int(numba.config.NUMBA_NUM_THREADS)
    return max(1, min(int(visible), int(numba.config.NUMBA_NUM_THREADS)))


def _numba_thread_tuning_fingerprint():
    """Identify hardware/runtime conditions that affect thread scaling."""
    processor = platform.processor() or platform.uname().processor or "unknown-cpu"
    return {
        "processor": processor,
        "machine": platform.machine(),
        "visible_logical_cpus": _visible_numba_cpu_count(),
        "numba_max_threads": int(numba.config.NUMBA_NUM_THREADS),
        "numba_version": str(numba.__version__),
        "tuning_version": NUMBA_THREAD_TUNING_VERSION,
    }


def _numba_thread_candidates(max_threads=None):
    """Return candidate thread counts, testing each count on common CPUs."""
    maximum = max_threads or _visible_numba_cpu_count()
    maximum = max(1, int(maximum))
    # Test every setting on ordinary desktop CPUs (including the 20 logical
    # threads of Intel hybrid desktop processors). On larger workstations,
    # sample a broad range and always include the machine's maximum.
    if maximum <= 24:
        return list(range(1, maximum + 1))
    candidates = {1, 2, 4, 6, 8, 10, 12, 16, 20, 24, maximum}
    candidates.update(range(28, maximum, 4))
    return sorted(value for value in candidates if 1 <= value <= maximum)


def load_numba_thread_tuning(path=None):
    """Load a compatible thread-count calibration, or return None."""
    path = path or get_numba_thread_tuning_path()
    try:
        with open(path, "r", encoding="utf-8") as settings_file:
            settings = json.load(settings_file)
        selected = settings.get("selected_threads")
        if (
            settings.get("fingerprint") != _numba_thread_tuning_fingerprint()
            or isinstance(selected, bool)
            or not isinstance(selected, int)
            or not 1 <= selected <= _visible_numba_cpu_count()
        ):
            return None
        return settings
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def save_numba_thread_tuning(settings, path=None):
    """Save thread tuning atomically, separate from theme/window preferences."""
    path = path or get_numba_thread_tuning_path()
    selected = settings.get("selected_threads")
    if isinstance(selected, bool) or not isinstance(selected, int):
        raise ValueError("Selected Numba thread count must be an integer.")
    if not 1 <= selected <= _visible_numba_cpu_count():
        raise ValueError("Selected Numba thread count exceeds available CPUs.")
    payload = dict(settings)
    payload["fingerprint"] = _numba_thread_tuning_fingerprint()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    temporary_path = path + ".tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as settings_file:
            json.dump(payload, settings_file, indent=2)
        os.replace(temporary_path, path)
    finally:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except OSError:
            pass


def benchmark_numba_thread_counts(
    benchmark_width=NUMBA_TUNING_BENCH_WIDTH,
    benchmark_rows=NUMBA_TUNING_BENCH_ROWS,
    iterations=NUMBA_TUNING_BENCH_ITERATIONS,
    repeats=NUMBA_TUNING_BENCH_REPEATS,
):
    """Benchmark Numba thread counts on representative row-chunk workloads.

    Two formulas are measured: Julia (quadratic escape-time work) and Phoenix
    (a recurrence with additional arithmetic). A short warm-up is excluded
    from timings. The benchmark uses the production row-chunk height so the
    selected count reflects the renderer's actual parallel scheduling shape.
    """
    maximum = _visible_numba_cpu_count()
    candidates = _numba_thread_candidates(maximum)
    width = max(32, int(benchmark_width))
    rows = max(8, int(benchmark_rows))
    iterations = max(8, int(iterations))
    repeats = max(1, int(repeats))

    x_coordinates = np.linspace(-2.1, 1.2, width, dtype=np.float64)
    y_coordinates = np.linspace(-1.4, 1.4, rows, dtype=np.float64)
    # Include both a common quadratic family and a more arithmetic-heavy
    # recurrence so the chosen count is not tailored solely to one equation.
    workloads = (
        (1, -0.8, 0.156, -0.35, 0.2),
        (6, -0.8, 0.156, -0.35, 0.2),
    )

    measurements = {}
    original_threads = numba.get_num_threads()
    try:
        # Force JIT compilation and initialize Numba's thread pool before any
        # candidate is timed. Compilation time is deliberately not benchmarked.
        numba.set_num_threads(maximum)
        _fractal_escape_numba(
            x_coordinates[:32], y_coordinates[:8], 1, 8, -0.8, 0.156, -0.35, 0.2
        )

        for thread_count in candidates:
            numba.set_num_threads(thread_count)
            family_samples = {"Julia Set": [], "Phoenix": []}

            # Warm up this thread mask so the first launch cost is excluded.
            for fractal_code, jc_r, jc_i, p_r, p_i in workloads:
                _fractal_escape_numba(
                    x_coordinates, y_coordinates, fractal_code, iterations,
                    jc_r, jc_i, p_r, p_i,
                )

            for _ in range(repeats):
                for (fractal_code, jc_r, jc_i, p_r, p_i), family_name in zip(
                    workloads, ("Julia Set", "Phoenix")
                ):
                    started = time.perf_counter()
                    _fractal_escape_numba(
                        x_coordinates, y_coordinates, fractal_code, iterations,
                        jc_r, jc_i, p_r, p_i,
                    )
                    family_samples[family_name].append(time.perf_counter() - started)

            family_medians = {
                name: statistics.median(samples)
                for name, samples in family_samples.items()
            }
            # Both workload families contribute equally to the calibration.
            score = statistics.mean(family_medians.values())
            measurements[str(thread_count)] = {
                "score_seconds": score,
                "julia_median_seconds": family_medians["Julia Set"],
                "phoenix_median_seconds": family_medians["Phoenix"],
            }
    finally:
        numba.set_num_threads(original_threads)

    if not measurements:
        raise RuntimeError("Numba CPU thread calibration produced no measurements.")

    fastest_score = min(item["score_seconds"] for item in measurements.values())
    # Prefer fewer threads when performance is effectively tied (within 2%).
    near_fastest = [
        int(count)
        for count, item in measurements.items()
        if item["score_seconds"] <= fastest_score * 1.02
    ]
    selected_threads = min(near_fastest)
    return {
        "selected_threads": selected_threads,
        "measurements": measurements,
        "benchmark_width": width,
        "benchmark_rows": rows,
        "benchmark_iterations": iterations,
        "benchmark_repeats": repeats,
    }


def auto_optimize_numba_threads(
    path=None,
    force=False,
    benchmark_width=NUMBA_TUNING_BENCH_WIDTH,
    benchmark_rows=NUMBA_TUNING_BENCH_ROWS,
    iterations=NUMBA_TUNING_BENCH_ITERATIONS,
    repeats=NUMBA_TUNING_BENCH_REPEATS,
):
    """Apply a saved thread setting or benchmark and persist the best count.

    Call this from the same worker thread that will execute the fractal kernel:
    Numba's active thread mask is local to the calling Python thread.
    """
    with _NUMBA_THREAD_TUNING_LOCK:
        cached = None if force else load_numba_thread_tuning(path)
        if cached is not None:
            selected = int(cached["selected_threads"])
            numba.set_num_threads(selected)
            return {
                "selected_threads": selected,
                "cached": True,
                "benchmark_seconds": 0.0,
                "measurements": cached.get("measurements", {}),
            }

        started = time.perf_counter()
        result = benchmark_numba_thread_counts(
            benchmark_width=benchmark_width,
            benchmark_rows=benchmark_rows,
            iterations=iterations,
            repeats=repeats,
        )
        result["cached"] = False
        result["benchmark_seconds"] = time.perf_counter() - started
        try:
            save_numba_thread_tuning(result, path)
        except OSError:
            # The selected count still applies for this render if the per-user
            # config folder is read-only; the next process can tune again.
            pass
        numba.set_num_threads(result["selected_threads"])
        return result


def detect_screen_work_area(root):
    """Detect the current display's usable work area in Tk coordinate units.

    Tk supplies the current screen dimensions on every supported platform.
    On Windows, SPI_GETWORKAREA additionally excludes the taskbar so the main
    window is not placed underneath it. The Win32 rectangle is scaled to Tk's
    coordinate units to account for per-process DPI scaling.
    """
    screen_width = max(1, int(root.winfo_screenwidth()))
    screen_height = max(1, int(root.winfo_screenheight()))

    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class RECT(ctypes.Structure):
                _fields_ = [
                    ("left", wintypes.LONG),
                    ("top", wintypes.LONG),
                    ("right", wintypes.LONG),
                    ("bottom", wintypes.LONG),
                ]

            work_rect = RECT()
            user32 = ctypes.windll.user32
            # SPI_GETWORKAREA (0x0030) returns the primary monitor area without
            # taskbars and other reserved desktop bars.
            success = user32.SystemParametersInfoW(
                0x0030, 0, ctypes.byref(work_rect), 0
            )
            if success:
                native_width = max(1, int(user32.GetSystemMetrics(0)))
                native_height = max(1, int(user32.GetSystemMetrics(1)))
                scale_x = screen_width / native_width
                scale_y = screen_height / native_height
                left = int(round(work_rect.left * scale_x))
                top = int(round(work_rect.top * scale_y))
                right = int(round(work_rect.right * scale_x))
                bottom = int(round(work_rect.bottom * scale_y))
                work_width = right - left
                work_height = bottom - top
                if work_width > 0 and work_height > 0:
                    return left, top, work_width, work_height
        except Exception:
            # Keep the application portable if Win32 metrics are unavailable.
            pass

    return 0, 0, screen_width, screen_height


def calculate_startup_window_width(
    work_area,
    edge_margin=8,
    decoration_width=24,
    minimum_width=DEFAULT_MAIN_WINDOW_WIDTH,
    fill_ratio=MAIN_WINDOW_WIDTH_FILL_RATIO,
):
    """Choose a roomy startup width from the monitor's usable horizontal area.

    The studio uses at least ``minimum_width`` where the monitor permits, and
    otherwise fills ``fill_ratio`` of the usable display width. This makes the
    preview workspace meaningfully wider on 1920px and ultrawide displays while
    preserving safe margins and clamping cleanly on smaller monitors.
    """
    _left, _top, work_width, _work_height = (int(value) for value in work_area)
    edge_margin = max(0, int(edge_margin))
    decoration_width = max(0, int(decoration_width))
    available_width = max(1, work_width - (2 * edge_margin) - decoration_width)
    ratio = max(0.50, min(0.98, float(fill_ratio)))
    preferred_width = max(int(minimum_width), int(round(available_width * ratio)))
    return min(available_width, max(520, preferred_width))


def calculate_startup_window_height(
    work_area,
    edge_margin=8,
    decoration_height=52,
    fill_ratio=MAIN_WINDOW_HEIGHT_FILL_RATIO,
):
    """Choose a tall startup workspace using the monitor's usable height.

    The main window fills a consistent proportion of the monitor work area,
    rather than deriving its height from the selected image/output resolution.
    The taskbar and a small safety margin are excluded before applying the
    fill ratio, so the full application remains visible on startup.
    """
    _left, _top, _work_width, work_height = (int(value) for value in work_area)
    edge_margin = max(0, int(edge_margin))
    decoration_height = max(0, int(decoration_height))
    available_height = max(
        1, work_height - (2 * edge_margin) - decoration_height
    )
    ratio = max(0.50, min(0.98, float(fill_ratio)))
    preferred_height = int(round(available_height * ratio))
    return min(available_height, max(360, preferred_height))


def calculate_preview_fit_window_width(
    image_width,
    image_height,
    work_area,
    preview_height,
    non_preview_width,
    minimum_preview_width=320,
    edge_margin=8,
    decoration_width=24,
):
    """Size the full studio around an aspect-correct preview and both sidebars.

    ``non_preview_width`` is measured from the realized Tk layout and includes
    the left navigation rail, right inspector, shell padding, and their gaps.
    The remaining preview column is sized to the image aspect ratio at the
    current usable preview height. The requested width is capped at the normal
    monitor-aware workspace maximum so wide formats still fit smaller screens.
    """
    image_width = int(image_width)
    image_height = int(image_height)
    preview_height = max(1, int(preview_height))
    non_preview_width = max(0, int(non_preview_width))
    minimum_preview_width = max(1, int(minimum_preview_width))
    if image_width <= 0 or image_height <= 0:
        raise ValueError("Image dimensions must be positive.")

    aspect_preview_width = int(round(preview_height * image_width / image_height))
    preview_width = max(minimum_preview_width, aspect_preview_width)
    required_window_width = max(520, non_preview_width + preview_width)
    maximum_window_width = calculate_startup_window_width(
        work_area,
        edge_margin=edge_margin,
        decoration_width=decoration_width,
    )
    return min(maximum_window_width, required_window_width)


def calculate_bounded_window_geometry(
    image_width,
    image_height,
    work_area,
    position=None,
    edge_margin=8,
    decoration_width=24,
    decoration_height=52,
    minimum_window_width=None,
    fixed_window_width=None,
    fixed_window_height=None,
):
    """Calculate window client size and position fully inside a screen work area.

    ``work_area`` is (left, top, width, height). Image dimensions are never
    modified; only the application window/preview is constrained to the
    detected display area. Decoration allowances account for title bar and
    window borders, while a small edge margin protects against rounding.
    """
    image_width = int(image_width)
    image_height = int(image_height)
    left, top, work_width, work_height = (int(value) for value in work_area)
    edge_margin = max(0, int(edge_margin))
    decoration_width = max(0, int(decoration_width))
    decoration_height = max(0, int(decoration_height))

    if image_width <= 0 or image_height <= 0:
        raise ValueError("Image dimensions must be positive.")
    if work_width <= 0 or work_height <= 0:
        raise ValueError("Screen work-area dimensions must be positive.")

    available_width = max(
        1, work_width - (2 * edge_margin) - decoration_width
    )
    available_height = max(
        1, work_height - (2 * edge_margin) - decoration_height
    )

    requested_width = calculate_startup_window_width(
        work_area,
        edge_margin=edge_margin,
        decoration_width=decoration_width,
    )
    if fixed_window_width is not None:
        # The main window width is established at startup and is independent
        # of the selected output resolution. Large image presets must not
        # expand the control panel/window; the preview is fitted separately.
        requested_width = max(520, int(fixed_window_width))
    elif minimum_window_width is not None:
        # Backwards-compatible lower-bound behavior for callers that need it.
        requested_width = max(requested_width, int(minimum_window_width))
    # Fill most of the monitor's usable vertical area at startup. Output image
    # resolution controls rendering/export dimensions, not workspace geometry.
    requested_height = calculate_startup_window_height(
        work_area,
        edge_margin=edge_margin,
        decoration_height=decoration_height,
    )
    if fixed_window_height is not None:
        requested_height = max(360, int(fixed_window_height))
    window_width = min(requested_width, available_width)
    window_height = min(requested_height, available_height)

    if position is None:
        x = left + (work_width - window_width - decoration_width) // 2
        y = top + (work_height - window_height - decoration_height) // 2
    else:
        x, y = (int(value) for value in position)

    min_x = left + edge_margin
    min_y = top + edge_margin
    max_x = max(
        min_x,
        left + work_width - edge_margin - window_width - decoration_width,
    )
    max_y = max(
        min_y,
        top + work_height - edge_margin - window_height - decoration_height,
    )
    x = max(min_x, min(x, max_x))
    y = max(min_y, min(y, max_y))

    return window_width, window_height, x, y


def hidden_subprocess_options():
    """Return subprocess options that suppress child console windows on Windows."""
    if os.name != "nt":
        return {}

    startup_info = subprocess.STARTUPINFO()
    startup_info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup_info.wShowWindow = subprocess.SW_HIDE

    return {
        "startupinfo": startup_info,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def make_random_palette(depth, rng=None):
    """Create an RGB palette using the selected random-number generator."""
    if not 1 <= int(depth) <= 8:
        raise ValueError("Palette depth must be between 1 and 8 bits.")
    if int(depth) == 1:
        return [(0, 0, 0), (255, 255, 255)]
    rng = create_random_generator() if rng is None else rng
    colors = rng.integers(0, 256, size=(1 << int(depth), 3), dtype=np.uint8)
    return [tuple(int(component) for component in color) for color in colors]


def _depth_channel_bits(depth):
    """Distribute 9–24 RGB color bits as evenly as possible across R, G and B."""
    depth = int(depth)
    if not 9 <= depth <= 24:
        raise ValueError("Direct RGB depth must be between 9 and 24 bits.")
    base, remainder = divmod(depth, 3)
    return tuple(base + (1 if channel < remainder else 0) for channel in range(3))


def generate_rgb_pixels(width, height, depth, rng=None):
    """Generate random RGB pixels with exactly the selected available color bits."""
    if rng is None:
        rng = create_random_generator()
    channel_bits = _depth_channel_bits(depth)
    rgb = np.empty((height, width, 3), dtype=np.uint8)

    for channel, bits in enumerate(channel_bits):
        maximum = (1 << bits) - 1
        values = rng.integers(
            0, maximum + 1, size=(height, width), dtype=np.uint8
        )
        if maximum != 255:
            # Scale each channel's available levels across the full 0–255 range.
            values = (
                (values.astype(np.uint16) * 255 + maximum // 2) // maximum
            ).astype(np.uint8)
        rgb[:, :, channel] = values
    return rgb


def generate_pixelated_indices(width, height, color_count, pixel_size=1, rng=None):
    """Generate palette indices and expand each value into a square pixel block."""
    pixel_size = int(pixel_size)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")

    rng = create_random_generator() if rng is None else rng

    grid_width = (width + pixel_size - 1) // pixel_size
    grid_height = (height + pixel_size - 1) // pixel_size
    indices = rng.integers(
        0, color_count, size=(grid_height, grid_width), dtype=np.uint8
    )
    if pixel_size > 1:
        indices = np.repeat(
            np.repeat(indices, pixel_size, axis=0), pixel_size, axis=1
        )[:height, :width]
    return indices


def scale_rgb_grid(rgb_grid, width, height, pixel_size=1, bilinear=False):
    """Scale an RGB sample grid to output dimensions using nearest or bilinear."""
    rgb_grid = np.asarray(rgb_grid, dtype=np.uint8)
    if rgb_grid.ndim != 3 or rgb_grid.shape[2] != 3:
        raise ValueError("RGB grid must have shape (height, width, 3).")

    if bilinear:
        # Bilinear interpolation blends neighboring sample colors. This can
        # introduce intermediate shades beyond the selected source color depth.
        scaled = Image.fromarray(np.ascontiguousarray(rgb_grid), mode="RGB").resize(
            (int(width), int(height)), Image.Resampling.BILINEAR
        )
        return np.asarray(scaled, dtype=np.uint8)

    pixel_size = int(pixel_size)
    expanded = np.repeat(
        np.repeat(rgb_grid, pixel_size, axis=0), pixel_size, axis=1
    )[:height, :width]
    return np.ascontiguousarray(expanded)


@njit(parallel=True, nogil=True, cache=False)
def _apply_random_pixel_width_kernel(values, width_choices):
    """Fast Numba kernel; each row is independent and keeps its original height."""
    height, width = values.shape[:2]
    output = np.empty_like(values)
    if values.ndim == 2:
        for y in prange(height):
            x = 0
            while x < width:
                end = min(width, x + int(width_choices[y, x]))
                color = values[y, x]
                for xx in range(x, end):
                    output[y, xx] = color
                x = end
    else:
        channels = values.shape[2]
        for y in prange(height):
            x = 0
            while x < width:
                end = min(width, x + int(width_choices[y, x]))
                for xx in range(x, end):
                    for channel in range(channels):
                        output[y, xx, channel] = values[y, x, channel]
                x = end
    return output


def apply_random_pixel_width_grid(grid, rng=None):
    """Expand horizontal runs to random widths of 1–4 grid pixels using Numba."""
    values = np.ascontiguousarray(np.asarray(grid))
    if values.ndim not in (2, 3):
        raise ValueError("Pixel-width input must be a 2D or 3D image/grid.")
    rng = create_random_generator() if rng is None else rng
    height, width = values.shape[:2]
    # Generate choices with the application's PCG64DXSM generator, then let
    # Numba perform the expensive row/run expansion without Python pixel loops.
    width_choices = sample_pixel_length_choices(
        rng, (height, width), _PIXEL_WIDTH_PROBABILITIES
    )
    return _apply_random_pixel_width_kernel(values, width_choices)


@njit(parallel=True, nogil=True, cache=False)
def _apply_random_pixel_height_kernel(values, height_choices):
    """Expand vertical runs to random heights of 1–4 grid pixels using Numba."""
    height, width = values.shape[:2]
    output = np.empty_like(values)
    if values.ndim == 2:
        for x in prange(width):
            y = 0
            while y < height:
                end = min(height, y + int(height_choices[y, x]))
                color = values[y, x]
                for yy in range(y, end):
                    output[yy, x] = color
                y = end
    else:
        channels = values.shape[2]
        for x in prange(width):
            y = 0
            while y < height:
                end = min(height, y + int(height_choices[y, x]))
                for yy in range(y, end):
                    for channel in range(channels):
                        output[yy, x, channel] = values[y, x, channel]
                y = end
    return output


def apply_random_pixel_height_grid(grid, rng=None):
    """Expand vertical runs to random heights of 1–4 grid pixels using Numba."""
    values = np.ascontiguousarray(np.asarray(grid))
    if values.ndim not in (2, 3):
        raise ValueError("Pixel-height input must be a 2D or 3D image/grid.")
    rng = create_random_generator() if rng is None else rng
    height, width = values.shape[:2]
    height_choices = sample_pixel_length_choices(
        rng, (height, width), _PIXEL_HEIGHT_PROBABILITIES
    )
    return _apply_random_pixel_height_kernel(values, height_choices)


def apply_random_pixel_height_image(image, rng=None):
    """Apply random vertical heights to a Pillow image, preserving its mode."""
    if not isinstance(image, Image.Image):
        raise TypeError("image must be a Pillow image")
    if image.mode not in ("P", "RGB"):
        image = image.convert("RGB")
    result = Image.fromarray(
        apply_random_pixel_height_grid(np.asarray(image), rng=rng),
        mode=image.mode,
    )
    if image.mode == "P" and image.getpalette() is not None:
        result.putpalette(image.getpalette())
    return result


def apply_random_pixel_width_image(image, rng=None):
    """Apply random horizontal widths to a Pillow image, preserving its mode."""
    if not isinstance(image, Image.Image):
        raise TypeError("image must be a Pillow image")
    if image.mode not in ("P", "RGB"):
        image = image.convert("RGB")
    result = Image.fromarray(
        apply_random_pixel_width_grid(np.asarray(image), rng=rng),
        mode=image.mode,
    )
    if image.mode == "P" and image.getpalette() is not None:
        result.putpalette(image.getpalette())
    return result


def generate_pixelated_rgb(width, height, depth, pixel_size=1, rng=None, bilinear=False):
    """Generate and expand a random RGB grid for 9–24-bit video frames."""
    pixel_size = int(pixel_size)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    grid_width = (width + pixel_size - 1) // pixel_size
    grid_height = (height + pixel_size - 1) // pixel_size
    rgb_grid = generate_rgb_pixels(grid_width, grid_height, depth, rng=rng)
    return scale_rgb_grid(
        rgb_grid, width, height, pixel_size=pixel_size, bilinear=bilinear
    )


def generate_pixel_grid(
    width, height, depth, pixel_size=1, rng=None, palette=None,
    black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT,
):
    """Generate the unexpanded RGB grid for a random-pixel video frame."""
    pixel_size = int(pixel_size)
    depth = int(depth)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    if not 1 <= depth <= 24:
        raise ValueError("Color depth must be between 1 and 24 bits.")
    rng = create_random_generator() if rng is None else rng
    grid_width = (int(width) + pixel_size - 1) // pixel_size
    grid_height = (int(height) + pixel_size - 1) // pixel_size
    black_pixel_percent = normalize_black_pixel_percentage(black_pixel_percent)
    if depth <= 8:
        if palette is None:
            palette = np.asarray(make_random_palette(depth, rng=rng), dtype=np.uint8)
        palette = np.asarray(palette, dtype=np.uint8)
        if black_pixel_percent > 0:
            prepared_palette, black_index, nonblack_indices = (
                _prepare_palette_for_black_distribution(palette)
            )
            if depth == 1:
                # Preserve the native 1-bit black/white 50:50 distribution,
                # then add the selected black bias on top of it.
                choices = rng.integers(
                    0, len(prepared_palette), size=(grid_height, grid_width),
                    dtype=np.uint8,
                )
            else:
                # For higher indexed depths, the selected percentage remains
                # the target black share, as in the original implementation.
                choices = rng.choice(
                    nonblack_indices, size=(grid_height, grid_width), replace=True
                ).astype(np.uint8)
            rgb_grid = np.ascontiguousarray(prepared_palette[choices], dtype=np.uint8)
        else:
            indices = rng.integers(
                0, len(palette), size=(grid_height, grid_width), dtype=np.uint8
            )
            rgb_grid = np.ascontiguousarray(palette[indices], dtype=np.uint8)
    else:
        rgb_grid = np.ascontiguousarray(
            generate_rgb_pixels(grid_width, grid_height, depth, rng=rng), dtype=np.uint8
        )
    if depth <= 8 and black_pixel_percent > 0:
        mask = _sample_black_pixel_mask(rgb_grid.shape[:2], black_pixel_percent, rng)
        rgb_grid[mask] = (0, 0, 0)
        return np.ascontiguousarray(rgb_grid)
    return apply_black_pixel_distribution_to_rgb_grid(
        rgb_grid, black_pixel_percent, rng=rng
    )


def generate_pixelated_frame(
    width, height, depth, pixel_size=1, rng=None, palette=None, bilinear=False,
    random_pixel_width=False, random_pixel_height=False,
    black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT,
):
    """Generate one RGB video frame at the selected color depth and scale mode."""
    pixel_size = int(pixel_size)
    depth = int(depth)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    if not 1 <= depth <= 24:
        raise ValueError("Color depth must be between 1 and 24 bits.")
    rng = create_random_generator() if rng is None else rng

    rgb_grid = generate_pixel_grid(
        width, height, depth, pixel_size=pixel_size, rng=rng, palette=palette,
        black_pixel_percent=black_pixel_percent,
    )

    if random_pixel_width:
        rgb_grid = apply_random_pixel_width_grid(rgb_grid, rng=rng)
    if random_pixel_height:
        rgb_grid = apply_random_pixel_height_grid(rgb_grid, rng=rng)
    return scale_rgb_grid(
        rgb_grid, width, height, pixel_size=pixel_size, bilinear=bilinear
    )


def _generate_pixelated_frame_with_width_mode(
    *args, random_pixel_width=False, random_pixel_height=False, **kwargs
):
    """Preserve the historical adapter while forwarding optional run-size modes."""
    if random_pixel_width:
        kwargs["random_pixel_width"] = True
    if random_pixel_height:
        kwargs["random_pixel_height"] = True
    # Keep the old call contract when the new distribution is disabled. This
    # also preserves compatibility with integrations that replace the frame
    # generator with a legacy callable that doesn't accept this keyword.
    if normalize_black_pixel_percentage(kwargs.get("black_pixel_percent", 0)) == 0:
        kwargs.pop("black_pixel_percent", None)
    return generate_pixelated_frame(*args, **kwargs)


def _hsv_to_rgb_array(hue, saturation=0.92, value=1.0):
    """Convert HSV arrays to uint8 RGB without requiring an extra dependency."""
    hue = np.asarray(hue, dtype=np.float32) % 1.0
    h6 = hue * 6.0
    sector = np.floor(h6).astype(np.int8)
    fraction = h6 - np.floor(h6)
    p = value * (1.0 - saturation)
    q = value * (1.0 - saturation * fraction)
    t = value * (1.0 - saturation * (1.0 - fraction))

    red = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4],
        [value, q, p, p, t], default=value,
    )
    green = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4],
        [t, value, value, q, p], default=p,
    )
    blue = np.select(
        [sector == 0, sector == 1, sector == 2, sector == 3, sector == 4],
        [p, p, t, value, value], default=q,
    )
    rgb = np.stack((red, green, blue), axis=-1).clip(0.0, 1.0)
    return np.rint(rgb * 255.0).astype(np.uint8)


# Numba compiles the per-pixel escape-time loop to native machine code.
# Rows are independent and are distributed across the CPU thread pool. cache=False
# avoids cache-path problems in PyInstaller one-file builds; compilation occurs
# once per process, then the compiled kernel is reused for every fractal render.
FRACTAL_CODE_BY_NAME = {
    "Mandelbrot": 0,
    "Julia Set": 1,
    "Burning Ship": 2,
    "Tricorn (Mandelbar)": 3,
    "Multibrot (Power 3)": 4,
    "Celtic Mandelbrot": 5,
    "Phoenix": 6,
}
NUMBA_ACCELERATION_ENABLED = True


@njit(parallel=True, nogil=True, cache=False)
def _fractal_escape_numba(
    x_coordinates,
    y_coordinates,
    fractal_code,
    max_iterations,
    julia_c_real,
    julia_c_imag,
    phoenix_p_real,
    phoenix_p_imag,
):
    """Return smoothed escape iterations and an escaped mask for every pixel."""
    height = y_coordinates.shape[0]
    width = x_coordinates.shape[0]
    smooth_iterations = np.zeros((height, width), dtype=np.float32)
    escaped = np.zeros((height, width), dtype=np.bool_)
    degree_log = math.log(3.0 if fractal_code == 4 else 2.0)

    for y in prange(height):
        ci_coordinate = y_coordinates[y]
        for x in range(width):
            cr_coordinate = x_coordinates[x]

            # Exact interior tests for the quadratic Mandelbrot set. These
            # skip points known to be inside the main cardioid or period-2 bulb.
            if fractal_code == 0:
                qx = cr_coordinate - 0.25
                q = qx * qx + ci_coordinate * ci_coordinate
                in_main_cardioid = q * (q + qx) <= 0.25 * ci_coordinate * ci_coordinate
                bx = cr_coordinate + 1.0
                in_period_two_bulb = bx * bx + ci_coordinate * ci_coordinate <= 0.0625
                if in_main_cardioid or in_period_two_bulb:
                    continue

            if fractal_code == 1:  # Julia: z0 is the pixel, c is randomized.
                zr = cr_coordinate
                zi = ci_coordinate
                cr = julia_c_real
                ci = julia_c_imag
            else:  # The remaining families use the pixel as c and z0 = 0.
                zr = 0.0
                zi = 0.0
                cr = cr_coordinate
                ci = ci_coordinate

            previous_real = 0.0
            previous_imag = 0.0

            for iteration in range(max_iterations):
                if fractal_code == 2:  # Burning Ship
                    ar = abs(zr)
                    ai = abs(zi)
                    next_real = ar * ar - ai * ai + cr
                    next_imag = 2.0 * ar * ai + ci
                elif fractal_code == 3:  # Tricorn / Mandelbar
                    next_real = zr * zr - zi * zi + cr
                    next_imag = -2.0 * zr * zi + ci
                elif fractal_code == 4:  # Multibrot power 3
                    next_real = zr * zr * zr - 3.0 * zr * zi * zi + cr
                    next_imag = 3.0 * zr * zr * zi - zi * zi * zi + ci
                elif fractal_code == 5:  # Celtic Mandelbrot
                    next_real = abs(zr * zr - zi * zi) + cr
                    next_imag = 2.0 * zr * zi + ci
                elif fractal_code == 6:  # Phoenix
                    next_real = (
                        zr * zr - zi * zi + cr
                        + phoenix_p_real * previous_real
                        - phoenix_p_imag * previous_imag
                    )
                    next_imag = (
                        2.0 * zr * zi + ci
                        + phoenix_p_real * previous_imag
                        + phoenix_p_imag * previous_real
                    )
                    previous_real = zr
                    previous_imag = zi
                else:  # Mandelbrot and Julia
                    next_real = zr * zr - zi * zi + cr
                    next_imag = 2.0 * zr * zi + ci

                magnitude_squared = next_real * next_real + next_imag * next_imag
                zr = next_real
                zi = next_imag

                if magnitude_squared > 4.0:
                    magnitude = math.sqrt(magnitude_squared)
                    smooth_value = (
                        iteration + 1.0
                        - math.log(math.log(magnitude)) / degree_log
                    )
                    if smooth_value < 0.0:
                        smooth_value = 0.0
                    elif smooth_value > max_iterations:
                        smooth_value = float(max_iterations)
                    smooth_iterations[y, x] = smooth_value
                    escaped[y, x] = True
                    break

    return smooth_iterations, escaped


def pan_fractal_view(view_state, delta_x, delta_y, display_width, display_height):
    """Return a panned copy of a fractal view after a screen-space drag."""
    if display_width <= 0 or display_height <= 0:
        raise ValueError("Preview dimensions must be positive.")
    state = dict(view_state)
    span = float(state["horizontal_span"])
    vertical_span = span * float(display_height) / float(display_width)
    state["center_real"] = float(state["center_real"]) - float(delta_x) * span / max(1.0, float(display_width) - 1.0)
    state["center_imag"] = float(state["center_imag"]) - float(delta_y) * vertical_span / max(1.0, float(display_height) - 1.0)
    return state


def normalize_animation_zoom_factor(value):
    """Map the Animation Studio's 0 option to a neutral (1x) viewport.

    A displayed value of 0 means no zoom movement: the current viewport is
    retained for every frame. Positive animation zoom values preserve the
    existing zoom-in behavior.
    """
    try:
        factor = float(value)
    except (TypeError, ValueError):
        raise ValueError("Zoom factor must be 0 (no zoom) or greater than 1 and no more than 10,000.") from None
    if factor == 0.0:
        return 1.0
    if 1.0 < factor <= 10000.0:
        return factor
    raise ValueError("Zoom factor must be 0 (no zoom) or greater than 1 and no more than 10,000.")


def zoom_fractal_view(view_state, cursor_x_ratio, cursor_y_ratio, zoom_factor,
                      image_width, image_height):
    """Zoom toward a normalized preview position while keeping that point fixed."""
    if image_width <= 0 or image_height <= 0:
        raise ValueError("Image dimensions must be positive.")
    if zoom_factor <= 0:
        raise ValueError("Zoom factor must be positive.")
    state = dict(view_state)
    cursor_x = min(1.0, max(0.0, float(cursor_x_ratio)))
    cursor_y = min(1.0, max(0.0, float(cursor_y_ratio)))
    old_span = float(state["horizontal_span"])
    home_span = float(state.get("home_horizontal_span", old_span))
    minimum_span = max(home_span * 1e-8, 1e-14)
    maximum_span = home_span * 50.0
    new_span = min(maximum_span, max(minimum_span, old_span / float(zoom_factor)))

    old_vertical_span = old_span * float(image_height) / float(image_width)
    new_vertical_span = new_span * float(image_height) / float(image_width)
    point_real = float(state["center_real"]) - old_span / 2.0 + cursor_x * old_span
    point_imag = float(state["center_imag"]) - old_vertical_span / 2.0 + cursor_y * old_vertical_span

    state["center_real"] = point_real - (cursor_x - 0.5) * new_span
    state["center_imag"] = point_imag - (cursor_y - 0.5) * new_vertical_span
    state["horizontal_span"] = new_span
    return state


def interpolate_fractal_view_states(start_state, end_state, progress):
    """Interpolate a viewport smoothly, using logarithmic zoom scaling."""
    progress = min(1.0, max(0.0, float(progress)))
    if progress <= 0.0:
        return dict(start_state)
    if progress >= 1.0:
        return dict(end_state)
    state = dict(start_state)
    for key in ("center_real", "center_imag"):
        state[key] = (
            float(start_state[key])
            + (float(end_state[key]) - float(start_state[key])) * progress
        )
    start_span = max(float(start_state["horizontal_span"]), 1e-300)
    end_span = max(float(end_state["horizontal_span"]), 1e-300)
    state["horizontal_span"] = math.exp(
        math.log(start_span)
        + (math.log(end_span) - math.log(start_span)) * progress
    )
    return state


def reset_fractal_view_state(view_state):
    """Return a view to the randomized starting viewport used for this fractal."""
    state = dict(view_state)
    state["center_real"] = float(state["home_center_real"])
    state["center_imag"] = float(state["home_center_imag"])
    state["horizontal_span"] = float(state["home_horizontal_span"])
    return state


def generate_fractal_image(
    width,
    height,
    depth,
    fractal_type=DEFAULT_FRACTAL_TYPE,
    max_iterations=128,
    rows_per_chunk=48,
    rng=None,
    compute_backend="CPU",
    opencl_renderer=None,
    view_state=None,
    return_view_state=False,
    custom_palette=None,
    custom_index_palette=None,
):
    """Generate a randomized or user-positioned view of a fractal family.

    Supported families are Mandelbrot, Julia Set, Burning Ship, Tricorn,
    cubic Multibrot, Celtic Mandelbrot and Phoenix. Each call randomizes its
    viewport and color cycle; Julia and Phoenix also randomize their defining
    complex parameter. Pass a NumPy Generator for repeatable test output.

    ``compute_backend`` may be CPU or GPU. CPU uses Numba; GPU uses OpenCL.
    Pass ``view_state`` to render the same viewport again after zooming or panning.
    When ``return_view_state`` is true, the function returns (image, count, state).
    Depths 1–8 use an indexed palette; depths 16 and 24 use quantized direct RGB.
    """
    width = int(width)
    height = int(height)
    depth = int(depth)
    max_iterations = int(max_iterations)
    rows_per_chunk = int(rows_per_chunk)
    fractal_type = str(fractal_type)

    if fractal_type not in FRACTAL_TYPE_OPTIONS:
        raise ValueError(
            f"Unsupported fractal type {fractal_type!r}. "
            f"Choose one of: {', '.join(FRACTAL_TYPE_OPTIONS)}."
        )
    compute_backend = str(compute_backend).upper()
    if compute_backend not in ("CPU", "GPU"):
        raise ValueError("Fractal compute backend must be CPU or GPU.")
    if compute_backend == "GPU" and opencl_renderer is None:
        opencl_renderer = get_opencl_renderer()
    if width <= 0 or height <= 0:
        raise ValueError("Fractal width and height must be positive.")
    if not 1 <= depth <= 24:
        raise ValueError("Fractal color depth must be between 1 and 24 bits.")
    if max_iterations < 8 or max_iterations > 2048:
        raise ValueError("Fractal iteration count must be between 8 and 2048.")
    if rows_per_chunk < 1:
        raise ValueError("Fractal row chunk size must be positive.")

    rng = create_random_generator() if rng is None else rng
    if custom_palette is None and isinstance(view_state, dict):
        custom_palette = view_state.get("palette_stops")
    if custom_index_palette is None and isinstance(view_state, dict):
        saved_index_palette = view_state.get("custom_index_palette")
        if saved_index_palette is not None:
            # A fractal view can be reused after the user changes color depth.
            # Its stored indexed palette belongs to the depth at which that
            # view was first generated (for example, a 2-color 1-bit palette).
            # Do not reuse it for a different depth: Pillow/OpenCL require the
            # palette to contain exactly 2**depth RGB entries. A palette for
            # another depth is stale, not a rendering error; fall back to the
            # normal palette for the newly selected depth.
            candidate_palette = np.asarray(saved_index_palette, dtype=np.uint8)
            expected_palette_shape = (1 << depth, 3)
            if candidate_palette.shape == expected_palette_shape:
                custom_index_palette = candidate_palette
            else:
                custom_index_palette = None
    custom_palette_stops = normalize_palette_stops(custom_palette) if custom_palette else None
    custom_palette_table = sample_custom_palette(custom_palette_stops, 256) if custom_palette_stops else None

    # Distinct, useful coordinate neighborhoods for each family. Repeated
    # generations select another center, zoom level and color spectrum.
    viewport_catalog = {
        "Mandelbrot": {
            "centers": [
                (-0.75, 0.10), (-0.10, 0.65), (-1.25, 0.00),
                (-0.235125, 0.827215), (-0.745, 0.186),
                (-1.25066, 0.02012), (-0.101096, 0.956286),
                (-0.77468, 0.124), (-0.1592, 1.0317),
                (-1.768, 0.001), (0.285, 0.01), (-0.512, 0.521),
            ],
            "span": 3.5,
            "zoom": (1.5, 45.0),
        },
        "Julia Set": {
            "centers": [
                (0.0, 0.0), (-0.12, 0.08), (0.18, -0.06),
                (0.0, -0.18), (-0.22, 0.14),
            ],
            "span": 3.4,
            "zoom": (0.85, 5.5),
        },
        "Burning Ship": {
            "centers": [
                (-1.74, -0.035), (-1.78, -0.045), (-1.66, -0.08),
                (-1.82, -0.12), (-1.55, -0.04), (-1.90, -0.18),
            ],
            "span": 3.7,
            "zoom": (1.0, 32.0),
        },
        "Tricorn (Mandelbar)": {
            "centers": [
                (-0.25, 0.0), (0.0, 0.0), (0.28, 0.12),
                (-0.45, 0.18), (0.15, -0.28),
            ],
            "span": 4.2,
            "zoom": (1.0, 28.0),
        },
        "Multibrot (Power 3)": {
            "centers": [
                (-0.15, 0.0), (0.15, 0.0), (-0.45, 0.2),
                (0.35, -0.18), (-0.2, 0.5),
            ],
            "span": 3.4,
            "zoom": (1.0, 24.0),
        },
        "Celtic Mandelbrot": {
            "centers": [
                (-0.2, 0.0), (-0.45, 0.15), (0.1, 0.25),
                (-0.65, -0.15), (0.25, -0.25),
            ],
            "span": 3.6,
            "zoom": (1.0, 30.0),
        },
        "Phoenix": {
            "centers": [
                (0.0, 0.0), (-0.15, 0.12), (0.2, -0.1),
                (-0.35, -0.2), (0.3, 0.28),
            ],
            "span": 3.5,
            "zoom": (0.9, 18.0),
        },
    }
    viewport = viewport_catalog[fractal_type]
    if view_state is None:
        centers = viewport["centers"]
        if rng.random() < 0.14:
            center_real = float(centers[0][0]) + float(rng.uniform(-0.12, 0.12))
            center_imag = float(centers[0][1]) + float(rng.uniform(-0.12, 0.12))
            zoom = float(rng.uniform(0.8, 1.5))
        else:
            center_index = int(rng.integers(0, len(centers)))
            center_real, center_imag = centers[center_index]
            jitter = 0.012 if fractal_type == "Mandelbrot" else 0.035
            center_real += float(rng.normal(0.0, jitter))
            center_imag += float(rng.normal(0.0, jitter))
            zoom = float(
                10.0 ** rng.uniform(
                    np.log10(viewport["zoom"][0]), np.log10(viewport["zoom"][1])
                )
            )
        horizontal_span = viewport["span"] / zoom
    else:
        view_state = dict(view_state)
        center_real = float(view_state["center_real"])
        center_imag = float(view_state["center_imag"])
        horizontal_span = float(view_state["horizontal_span"])

    vertical_span = horizontal_span * height / width
    x_coordinates = np.linspace(
        center_real - horizontal_span / 2.0,
        center_real + horizontal_span / 2.0,
        width,
        dtype=np.float64,
    )
    y_coordinates = np.linspace(
        center_imag - vertical_span / 2.0,
        center_imag + vertical_span / 2.0,
        height,
        dtype=np.float64,
    )

    if view_state is None:
        # Julia parameters are chosen from well-known interesting regions of
        # the parameter plane, then retained during interactive exploration.
        julia_parameters = (
            (-0.8, 0.156), (0.285, 0.01), (-0.4, 0.6), (-0.12, 0.74),
            (-0.70176, -0.3842), (0.355, 0.355), (-0.54, 0.54),
            (-0.745, 0.186),
        )
        julia_parameter = julia_parameters[int(rng.integers(0, len(julia_parameters)))]
        julia_c_real = julia_parameter[0] + float(rng.normal(0.0, 0.012))
        julia_c_imag = julia_parameter[1] + float(rng.normal(0.0, 0.012))

        # Phoenix uses z(n+1) = z(n)^2 + c + p*z(n-1).
        phoenix_parameters = ((-0.5, 0.0), (-0.35, 0.2), (-0.25, -0.3), (-0.4, 0.12))
        phoenix_parameter = phoenix_parameters[int(rng.integers(0, len(phoenix_parameters)))]
        phoenix_p_real = phoenix_parameter[0] + float(rng.normal(0.0, 0.015))
        phoenix_p_imag = phoenix_parameter[1] + float(rng.normal(0.0, 0.015))

        palette_phase = float(rng.random())
        palette_cycles = float(rng.uniform(2.2, 5.8))
        view_state_out = {
            "fractal_type": fractal_type,
            "center_real": float(center_real),
            "center_imag": float(center_imag),
            "horizontal_span": float(horizontal_span),
            "home_center_real": float(center_real),
            "home_center_imag": float(center_imag),
            "home_horizontal_span": float(horizontal_span),
            "julia_c_real": float(julia_c_real),
            "julia_c_imag": float(julia_c_imag),
            "phoenix_p_real": float(phoenix_p_real),
            "phoenix_p_imag": float(phoenix_p_imag),
            "palette_phase": float(palette_phase),
            "palette_cycles": float(palette_cycles),
            "palette_stops": list(custom_palette_stops) if custom_palette_stops else None,
            "custom_index_palette": (np.asarray(custom_index_palette, dtype=np.uint8).tolist() if custom_index_palette is not None else None),
        }
    else:
        if view_state.get("fractal_type", fractal_type) != fractal_type:
            raise ValueError("The saved fractal view belongs to a different fractal family.")
        julia_c_real = float(view_state["julia_c_real"])
        julia_c_imag = float(view_state["julia_c_imag"])
        phoenix_p_real = float(view_state["phoenix_p_real"])
        phoenix_p_imag = float(view_state["phoenix_p_imag"])
        palette_phase = float(view_state["palette_phase"])
        palette_cycles = float(view_state["palette_cycles"])
        view_state_out = dict(view_state)
        view_state_out.update({
            "fractal_type": fractal_type,
            "center_real": float(center_real),
            "center_imag": float(center_imag),
            "horizontal_span": float(horizontal_span),
            "palette_stops": list(custom_palette_stops) if custom_palette_stops else None,
            "custom_index_palette": (np.asarray(custom_index_palette, dtype=np.uint8).tolist() if custom_index_palette is not None else None),
        })


    indexed = depth <= 8
    color_count = 1 << depth
    if indexed and custom_index_palette is not None:
        palette_rgb = np.ascontiguousarray(custom_index_palette, dtype=np.uint8)
        if palette_rgb.shape != (color_count, 3):
            raise ValueError(f"Custom indexed palette must have shape ({color_count}, 3).")
    elif depth == 1:
        if custom_palette_stops:
            endpoints = sample_custom_palette(custom_palette_stops, 2)
            palette_rgb = endpoints
        else:
            palette_rgb = np.asarray([(0, 0, 0), (255, 255, 255)], dtype=np.uint8)
    elif indexed:
        palette_rgb = np.zeros((color_count, 3), dtype=np.uint8)
        if custom_palette_stops:
            palette_rgb[1:] = sample_custom_palette(custom_palette_stops, color_count - 1)
        else:
            palette_t = np.linspace(0.0, 1.0, color_count - 1, dtype=np.float32)
            palette_hue = (palette_phase + palette_t * palette_cycles) % 1.0
            palette_rgb[1:] = _hsv_to_rgb_array(palette_hue)
    else:
        palette_rgb = None

    fractal_code = FRACTAL_CODE_BY_NAME[fractal_type]
    output = (
        np.empty((height, width), dtype=np.uint8)
        if indexed
        else np.empty((height, width, 3), dtype=np.uint8)
    )

    if compute_backend == "GPU":
        # The complete OpenCL kernel writes final indexed/RGB pixels directly.
        # Only the final image bytes cross PCIe; no float escape map, boolean
        # mask, HSV conversion or bit-depth quantization runs on the CPU.
        render_arguments = (
            x_coordinates, y_coordinates, fractal_code, max_iterations,
            julia_c_real, julia_c_imag, phoenix_p_real, phoenix_p_imag,
            depth, color_count, palette_phase, palette_cycles,
        )
        if custom_palette_table is not None:
            gpu_pixels = opencl_renderer.render_final_pixels(
                *render_arguments, custom_palette_rgb=custom_palette_table
            )
        else:
            gpu_pixels = opencl_renderer.render_final_pixels(*render_arguments)
        if indexed:
            image = Image.frombytes("P", (width, height), gpu_pixels.tobytes())
            flat_palette = palette_rgb.reshape(-1).tolist()
            flat_palette.extend([0] * (768 - len(flat_palette)))
            image.putpalette(flat_palette)
        else:
            image = Image.fromarray(gpu_pixels, mode="RGB")
        if return_view_state:
            return image, color_count, view_state_out
        return image, color_count

    # CPU retains the existing row-chunked Numba kernel and NumPy color path.
    def _cpu_chunks():
        for chunk_start in range(0, height, rows_per_chunk):
            chunk_end = min(height, chunk_start + rows_per_chunk)
            smooth, escaped_mask = _fractal_escape_numba(
                x_coordinates,
                y_coordinates[chunk_start:chunk_end],
                fractal_code,
                max_iterations,
                julia_c_real,
                julia_c_imag,
                phoenix_p_real,
                phoenix_p_imag,
            )
            yield chunk_start, chunk_end, smooth, escaped_mask
    escape_chunks = _cpu_chunks()

    for row_start, row_end, smooth_iterations, escaped in escape_chunks:
        if depth == 1:
            chunk_output = escaped.astype(np.uint8)
        else:
            normalized = np.clip(
                smooth_iterations / float(max_iterations), 0.0, 1.0
            )
            if indexed:
                chunk_output = np.zeros((row_end - row_start, width), dtype=np.uint8)
                color_indices = 1 + np.minimum(
                    color_count - 2,
                    (normalized[escaped] * (color_count - 2)).astype(np.uint16),
                )
                chunk_output[escaped] = color_indices.astype(np.uint8)
            else:
                if custom_palette_table is not None:
                    palette_position = normalized * float(len(custom_palette_table) - 1)
                    lower = np.floor(palette_position).astype(np.int32)
                    upper = np.minimum(lower + 1, len(custom_palette_table) - 1)
                    blend = (palette_position - lower).astype(np.float32)[..., None]
                    chunk_output = np.rint(
                        custom_palette_table[lower].astype(np.float32) * (1.0 - blend)
                        + custom_palette_table[upper].astype(np.float32) * blend
                    ).clip(0, 255).astype(np.uint8)
                else:
                    hue = (palette_phase + normalized * palette_cycles) % 1.0
                    chunk_output = _hsv_to_rgb_array(hue)
                chunk_output[~escaped] = (0, 0, 0)
                for channel, bits in enumerate(_depth_channel_bits(depth)):
                    levels = (1 << bits) - 1
                    quantized = np.rint(
                        chunk_output[:, :, channel].astype(np.float32) * levels / 255.0
                    )
                    chunk_output[:, :, channel] = np.rint(
                        quantized * 255.0 / levels
                    ).astype(np.uint8)

        output[row_start:row_end] = chunk_output

    if indexed:
        image = Image.frombytes("P", (width, height), output.tobytes())
        flat_palette = palette_rgb.reshape(-1).tolist()
        flat_palette.extend([0] * (768 - len(flat_palette)))
        image.putpalette(flat_palette)
    else:
        image = Image.fromarray(output, mode="RGB")
    if return_view_state:
        return image, color_count, view_state_out
    return image, color_count


def generate_mandelbrot_image(
    width, height, depth, max_iterations=128, rows_per_chunk=48, rng=None
):
    """Backward-compatible wrapper for randomized Mandelbrot generation."""
    return generate_fractal_image(
        width,
        height,
        depth,
        fractal_type="Mandelbrot",
        max_iterations=max_iterations,
        rows_per_chunk=rows_per_chunk,
        rng=rng,
    )

def generate_random_image(
    width, height, depth, custom_palette=None, rng=None,
    black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT, pixel_size=1,
    return_source_image=False,
):
    """Generate an indexed or true-color image using the selected random source.

    When ``return_source_image`` is true, also return a pristine copy from before
    black-distribution processing so the UI can update that effect live.
    """
    depth = int(depth)
    if not 1 <= depth <= 24:
        raise ValueError("Color depth must be between 1 and 24 bits.")
    rng = create_random_generator() if rng is None else rng

    if depth <= 8:
        palette = (np.asarray(custom_palette, dtype=np.uint8).tolist() if custom_palette is not None else make_random_palette(depth, rng=rng))
        if len(palette) != (1 << depth):
            raise ValueError(f"Custom palette must contain exactly {1 << depth} colors for {depth}-bit mode.")
        indices = generate_pixelated_indices(width, height, len(palette), 1, rng=rng)
        flat_palette = [component for color in palette for component in color]
        flat_palette.extend([0] * (768 - len(flat_palette)))
        source_image = Image.frombytes("P", (width, height), indices.tobytes())
        source_image.putpalette(flat_palette)
        image = apply_black_pixel_distribution_to_image(
            source_image, black_pixel_percent, rng=rng, pixel_size=pixel_size, depth=depth
        )
        if return_source_image:
            return image, len(palette), source_image
        return image, len(palette)

    rgb = generate_rgb_pixels(width, height, depth, rng=rng)
    source_image = Image.fromarray(rgb, mode="RGB")
    image = apply_black_pixel_distribution_to_image(
        source_image, black_pixel_percent, rng=rng, pixel_size=pixel_size, depth=depth
    )
    if return_source_image:
        return image, 1 << depth, source_image
    return image, 1 << depth


def pan_random_image(image, dx, dy, depth, rng=None):
    """Move a random image and generate fresh pixels in the newly exposed area.

    ``dx`` and ``dy`` are source-image pixel offsets: positive values move the
    existing image right/down, while negative values move it left/up. Indexed
    images retain their palette and receive fresh random palette indices;
    true-color images receive fresh pixels at the selected RGB bit depth.
    """
    if not isinstance(image, Image.Image):
        raise TypeError("image must be a Pillow image")
    depth = int(depth)
    if not 1 <= depth <= 24:
        raise ValueError("Color depth must be between 1 and 24 bits.")
    if image.mode not in ("P", "RGB"):
        raise ValueError("Random image panning supports indexed and RGB images.")

    width, height = image.size
    dx = max(-width, min(width, int(dx)))
    dy = max(-height, min(height, int(dy)))
    if dx == 0 and dy == 0:
        return image.copy()

    rng = create_random_generator() if rng is None else rng

    if image.mode == "P":
        source = np.asarray(image, dtype=np.uint8)
        palette_size = 1 << min(depth, 8)

        def random_region(region_width, region_height):
            return rng.integers(
                0, palette_size,
                size=(region_height, region_width),
                dtype=np.uint8,
            )

        output = source.copy()
        if dx > 0:
            output[:, :dx] = random_region(dx, height)
        elif dx < 0:
            output[:, width + dx:] = random_region(-dx, height)
        if dy > 0:
            output[:dy, :] = random_region(width, dy)
        elif dy < 0:
            output[height + dy:, :] = random_region(width, -dy)
    else:
        source = np.asarray(image.convert("RGB"), dtype=np.uint8)

        def random_region(region_width, region_height):
            return generate_rgb_pixels(
                region_width, region_height, depth, rng=rng
            )

        output = source.copy()
        if dx > 0:
            output[:, :dx, :] = random_region(dx, height)
        elif dx < 0:
            output[:, width + dx:, :] = random_region(-dx, height)
        if dy > 0:
            output[:dy, :, :] = random_region(width, dy)
        elif dy < 0:
            output[height + dy:, :, :] = random_region(width, -dy)

    # Paste the portion of the original image that remains inside the frame.
    source_x0 = max(0, -dx)
    source_x1 = min(width, width - dx)
    source_y0 = max(0, -dy)
    source_y1 = min(height, height - dy)
    dest_x0 = max(0, dx)
    dest_x1 = min(width, width + dx)
    dest_y0 = max(0, dy)
    dest_y1 = min(height, height + dy)
    if source_x1 > source_x0 and source_y1 > source_y0:
        output[dest_y0:dest_y1, dest_x0:dest_x1] = source[
            source_y0:source_y1, source_x0:source_x1
        ]

    result = Image.fromarray(np.ascontiguousarray(output), mode=image.mode)
    if image.mode == "P":
        palette = image.getpalette()
        if palette is not None:
            result.putpalette(palette)
        result.info.update(image.info)
    return result


def pixelate_image(
    image, pixel_size=1, bilinear=False, random_pixel_width=False,
    random_width_seed=None, random_pixel_height=False, random_height_seed=None,
):
    """Apply pixel blocks, optional variable run sizes, and bilinear smoothing.

    The nearest-neighbour RGB/RGBA/grayscale path uses Pillow's native affine
    sampler and integer nearest-neighbour enlargement. This produces the same
    top-left sample from every pixel block as the former NumPy repeat path,
    but avoids creating large intermediate NumPy arrays at 4K and above.
    """
    pixel_size = int(pixel_size)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    width, height = image.size

    if random_pixel_width or random_pixel_height:
        # Work on the sampled grid so variable runs scale with pixel doubling.
        source_pixels = np.asarray(image)
        sampled = source_pixels[::pixel_size, ::pixel_size]
        if random_pixel_width:
            width_rng = (
                np.random.Generator(np.random.PCG64DXSM(int(random_width_seed)))
                if random_width_seed is not None else create_random_generator()
            )
            sampled = apply_random_pixel_width_grid(sampled, rng=width_rng)
        if random_pixel_height:
            height_rng = (
                np.random.Generator(np.random.PCG64DXSM(int(random_height_seed)))
                if random_height_seed is not None else create_random_generator()
            )
            sampled = apply_random_pixel_height_grid(sampled, rng=height_rng)
        expanded = np.repeat(
            np.repeat(sampled, pixel_size, axis=0), pixel_size, axis=1
        )[:height, :width]
        result = Image.fromarray(np.ascontiguousarray(expanded), mode=image.mode)
        if image.mode == "P" and image.getpalette() is not None:
            result.putpalette(image.getpalette())
        return result

    if pixel_size == 1:
        return image

    if bilinear:
        source_pixels = np.asarray(image)
        sampled = source_pixels[::pixel_size, ::pixel_size]
        if image.mode == "P":
            palette = image.getpalette()
            if palette is None:
                raise ValueError("Indexed source image is missing its color palette.")
            palette_rgb = np.asarray(palette[:768], dtype=np.uint8).reshape(-1, 3)
            sampled_rgb = palette_rgb[sampled]
        elif image.mode == "RGB":
            sampled_rgb = sampled
        else:
            sampled_rgb = np.asarray(image.convert("RGB"))[::pixel_size, ::pixel_size]
        return Image.fromarray(
            np.ascontiguousarray(sampled_rgb.astype(np.uint8)), mode="RGB"
        ).resize((width, height), Image.Resampling.BILINEAR)

    if image.mode in ("RGB", "RGBA", "L"):
        grid_width = (width + pixel_size - 1) // pixel_size
        grid_height = (height + pixel_size - 1) // pixel_size
        # Pillow's affine transform samples destination pixel centers. The
        # half-block offset makes those samples land exactly on source
        # coordinates 0, pixel_size, 2*pixel_size, ... (same as [::p, ::p]).
        sample_offset = -(pixel_size - 1) / 2.0
        sampled = image.transform(
            (grid_width, grid_height),
            Image.Transform.AFFINE,
            (pixel_size, 0, sample_offset, 0, pixel_size, sample_offset),
            resample=Image.Resampling.NEAREST,
        )
        expanded = sampled.resize(
            (grid_width * pixel_size, grid_height * pixel_size),
            Image.Resampling.NEAREST,
        )
        if expanded.size != image.size:
            expanded = expanded.crop((0, 0, width, height))
        return expanded

    # Retain the original indexed/less-common mode path, including palette
    # preservation, for maximum compatibility.
    source_pixels = np.asarray(image)
    sampled = source_pixels[::pixel_size, ::pixel_size]
    expanded = np.repeat(
        np.repeat(sampled, pixel_size, axis=0), pixel_size, axis=1
    )[:height, :width]
    if image.mode == "P":
        result = Image.fromarray(expanded.astype(np.uint8), mode="P")
        palette = image.getpalette()
        if palette is not None:
            result.putpalette(palette)
        return result
    return Image.fromarray(expanded.astype(np.uint8), mode=image.mode)


# GUI-controlled final grayscale pass.  Kept at the shared RGB effect boundary so
# previews and every random/fractal export path use identical processing.
GRAYSCALE_MODE_ENABLED = False
GRAYSCALE_COLOR_DEPTH = 1


def apply_grayscale_to_rgb_array(frame):
    """Convert RGB data to grayscale, retaining the selected depth's level count."""
    array = np.asarray(frame, dtype=np.uint8)
    if array.ndim not in (3, 4) or array.shape[-1] != 3:
        raise ValueError("Grayscale input must be an RGB image or RGB frame batch.")
    values = array.astype(np.uint16)
    # Integer approximation of 0.2126 R + 0.7152 G + 0.0722 B.
    luminance = (77 * values[..., 0] + 150 * values[..., 1] +
                 29 * values[..., 2] + 128) >> 8
    depth = max(1, min(24, int(GRAYSCALE_COLOR_DEPTH)))
    levels = min(256, 1 << depth)
    if levels < 256:
        indices = (luminance * (levels - 1) + 127) // 255
        luminance = (indices * 255 + (levels - 1) // 2) // (levels - 1)
    return np.repeat(luminance[..., np.newaxis], 3, axis=-1).astype(np.uint8)


SCREEN_EFFECT_OPTIONS = (
    "None", "Gaussian Blur", "Soft Blur", "Sharpen", "Strong Sharpen",
    "Posterize", "Grayscale", "Sepia", "Invert", "Edge Detect",
    "Emboss", "High Contrast", "Vignette", "Vintage",
    "True Scanlines", "True Scanlines 2x", "True Scanlines 1+2",
    "True Scanlines 2+3",
)

SCREEN_SHAPE_OPTIONS = (
    "Default", "Circle", "Ellipse", "Star", "Kite", "Triangle", "Square",
    "Hexagon", "Pentagon", "Octagon", "Rhombus", "Trapezium", "Rectangle",
    "Parallelogram", "Semi-circle", "Heart", "Crescent",
)


def normalize_screen_shape(shape="Default"):
    """Validate a screen-shape selection used by previews and exports."""
    selected = str(shape or "Default").strip()
    if selected not in SCREEN_SHAPE_OPTIONS:
        raise ValueError(
            "Unsupported screen shape. Choose one of: " + ", ".join(SCREEN_SHAPE_OPTIONS)
        )
    return selected


def _regular_polygon_vertices(sides, rotation_degrees=-90.0):
    """Return regular-polygon vertices normalized into a 0..1 square."""
    angles = np.deg2rad(
        rotation_degrees + np.arange(sides, dtype=np.float64) * (360.0 / sides)
    )
    x = 0.5 + 0.5 * np.cos(angles)
    y = 0.5 + 0.5 * np.sin(angles)
    return list(zip(x.tolist(), y.tolist()))


def _heart_vertices(samples=160):
    """Return a smooth, symmetric heart outline with its point facing down."""
    t = np.linspace(0.0, 2.0 * np.pi, samples, endpoint=False)
    x = 16.0 * np.sin(t) ** 3
    y = 13.0 * np.cos(t) - 5.0 * np.cos(2.0 * t) - 2.0 * np.cos(3.0 * t) - np.cos(4.0 * t)
    # Mathematical y is positive upward; image coordinates are positive downward.
    x = (x - x.min()) / (x.max() - x.min())
    y = 1.0 - (y - y.min()) / (y.max() - y.min())
    return list(zip(x.tolist(), y.tolist()))


@lru_cache(maxsize=192)
def _screen_shape_alpha_mask(width, height, shape="Default", rotation_safe=False):
    """Return a cached antialiased L-mode mask; optionally fit it for arbitrary-angle rotation."""
    width, height = int(width), int(height)
    selected = normalize_screen_shape(shape)
    rotation_safe = bool(rotation_safe)
    if width <= 0 or height <= 0:
        raise ValueError("Screen shape dimensions must be positive.")
    if selected == "Default":
        result = np.full((height, width), 255, dtype=np.uint8)
        result.setflags(write=False)
        return result

    # Draw at 4x resolution and downsample for clean, antialiased silhouettes.
    scale = 4
    high_width, high_height = width * scale, height * scale
    mask = Image.new("L", (high_width, high_height), 0)
    draw = ImageDraw.Draw(mask)
    inset = 0.01
    if selected == "Circle":
        diameter = min(high_width, high_height) * (1.0 - inset * 2.0)
        left = (high_width - diameter) / 2.0
        top = (high_height - diameter) / 2.0
        draw.ellipse((left, top, left + diameter, top + diameter), fill=255)
    elif selected == "Ellipse":
        draw.ellipse(
            (
                high_width * inset, high_height * inset,
                high_width * (1.0 - inset), high_height * (1.0 - inset),
            ),
            fill=255,
        )
    else:
        # Each shape has a natural width/height ratio. Fit that geometry into
        # the available canvas with a uniform scale so no silhouette is stretched.
        aspects = {
            "Star": 1.047, "Kite": 0.72, "Triangle": 1.12, "Square": 1.0,
            "Hexagon": 0.87, "Pentagon": 1.05, "Octagon": 1.0,
            "Rhombus": 1.0, "Trapezium": 1.75, "Rectangle": 1.45,
            "Parallelogram": 1.90, "Semi-circle": 1.90, "Heart": 1.15,
            "Crescent": 0.50,
        }
        aspect = aspects[selected]
        shape_height = min(high_height * 0.94, (high_width * 0.94) / aspect)
        shape_width = shape_height * aspect
        left = (high_width - shape_width) / 2.0
        top = (high_height - shape_height) / 2.0

        if selected == "Star":
            # Symmetric five-point star matching the user's reference image.
            center_x, center_y = (high_width - 1) / 2.0, (high_height - 1) / 2.0
            half_height = min(high_height, high_width / 1.047) * 0.49
            reference_vertices = (
                (0.000, -1.000), (0.251, -0.236), (1.047, -0.236),
                (0.403, 0.236), (0.649, 1.000), (0.000, 0.529),
                (-0.649, 1.000), (-0.403, 0.236), (-1.047, -0.236),
                (-0.251, -0.236),
            )
            points = [
                (center_x + relative_x * half_height,
                 center_y + relative_y * half_height)
                for relative_x, relative_y in reference_vertices
            ]
            draw.polygon(points, fill=255)
        elif selected == "Crescent":
            # Two equal circles offset horizontally create a centered crescent
            # with its concave opening facing right, like the supplied diagram.
            diameter = shape_height
            center_x = (high_width - 1) / 2.0
            outer_left = center_x - diameter * 0.37
            draw.ellipse(
                (outer_left, top, outer_left + diameter, top + diameter),
                fill=255,
            )
            cut_left = outer_left + diameter * 0.50
            draw.ellipse(
                (cut_left, top, cut_left + diameter, top + diameter),
                fill=0,
            )
        else:
            if selected == "Kite":
                vertices = ((0.50, 0.00), (0.87, 0.28), (0.50, 1.00), (0.13, 0.28))
            elif selected == "Triangle":
                vertices = ((0.50, 0.00), (1.00, 1.00), (0.00, 1.00))
            elif selected == "Square":
                vertices = ((0.00, 0.00), (1.00, 0.00), (1.00, 1.00), (0.00, 1.00))
            elif selected == "Hexagon":
                vertices = _regular_polygon_vertices(6, -90.0)
            elif selected == "Pentagon":
                vertices = _regular_polygon_vertices(5, -90.0)
            elif selected == "Octagon":
                vertices = _regular_polygon_vertices(8, -67.5)
            elif selected == "Rhombus":
                vertices = ((0.50, 0.00), (1.00, 0.50), (0.50, 1.00), (0.00, 0.50))
            elif selected == "Trapezium":
                vertices = ((0.22, 0.00), (0.78, 0.00), (1.00, 1.00), (0.00, 1.00))
            elif selected == "Rectangle":
                vertices = ((0.00, 0.00), (1.00, 0.00), (1.00, 1.00), (0.00, 1.00))
            elif selected == "Parallelogram":
                vertices = ((0.24, 0.00), (1.00, 0.00), (0.76, 1.00), (0.00, 1.00))
            elif selected == "Semi-circle":
                arc_angles = np.linspace(np.pi, 0.0, 100)
                vertices = [(0.0, 1.0)] + [
                    (0.5 + 0.5 * float(np.cos(angle)),
                     1.0 - 0.5 * float(np.sin(angle)))
                    for angle in arc_angles
                ] + [(1.0, 1.0)]
            elif selected == "Heart":
                vertices = _heart_vertices()
            else:
                raise ValueError(f"No mask geometry is defined for {selected!r}.")

            points = [
                (left + float(x) * shape_width, top + float(y) * shape_height)
                for x, y in vertices
            ]
            draw.polygon(points, fill=255)

    result = np.asarray(
        mask.resize((width, height), Image.Resampling.LANCZOS), dtype=np.uint8
    ).copy()
    if selected in {
        "Star", "Kite", "Triangle", "Square", "Hexagon", "Pentagon", "Octagon",
        "Rhombus", "Trapezium", "Rectangle", "Parallelogram", "Semi-circle", "Heart",
    }:
        # The silhouettes in this set are mirrored around the vertical centerline.
        # Average mirrored columns to eliminate half-pixel raster asymmetry.
        mirrored = np.fliplr(result)
        result = (
            (result.astype(np.uint16) + mirrored.astype(np.uint16) + 1) // 2
        ).astype(np.uint8)

    if rotation_safe and selected not in {"Default", "Circle"}:
        # An asymmetric silhouette's alpha centroid can differ significantly
        # from the canvas center (for example, a triangle or heart). Rotating
        # that mask around the canvas center makes it appear to drift vertically
        # and can clip its tips. Re-center the silhouette on its alpha centroid,
        # then fit its full radial extent inside the frame's inscribed circle.
        # This makes the mask share the image's rotation pivot and keeps it fully
        # visible for every angle through 720 degrees. Circle is already centered
        # and rotation-invariant, so it retains its normal size.
        ys, xs = np.nonzero(result)
        if xs.size:
            weights = result[ys, xs].astype(np.float64)
            weight_sum = float(weights.sum())
            source_center_x = float(np.dot(xs.astype(np.float64), weights) / weight_sum)
            source_center_y = float(np.dot(ys.astype(np.float64), weights) / weight_sum)
            target_center_x = (width - 1) * 0.5
            target_center_y = (height - 1) * 0.5
            dx = xs.astype(np.float64) - source_center_x
            dy = ys.astype(np.float64) - source_center_y
            max_radius = float(np.sqrt(np.max(dx * dx + dy * dy)))
            safe_radius = max(1.0, min(width, height) * 0.5 - 4.0)
            shrink = min(1.0, safe_radius / max(max_radius, 1.0e-12))
            inverse_scale = 1.0 / shrink
            # PIL's affine transform maps output coordinates back into source
            # coordinates. The inverse mapping below moves the source alpha
            # centroid to the canvas center and applies the uniform shrink.
            affine = (
                inverse_scale, 0.0, source_center_x - inverse_scale * target_center_x,
                0.0, inverse_scale, source_center_y - inverse_scale * target_center_y,
            )
            result_image = Image.fromarray(result, mode="L").transform(
                (width, height),
                Image.Transform.AFFINE,
                affine,
                resample=Image.Resampling.BICUBIC,
                fillcolor=0,
            )
            result = np.asarray(result_image, dtype=np.uint8).copy()

    result.setflags(write=False)
    return result


@njit(parallel=True, nogil=True, fastmath=True, cache=False)
def _apply_screen_shape_mask_numba(frames, alpha):
    """Apply one cached 8-bit alpha mask to RGB batches without float temporaries."""
    frame_count, height, width, _channels = frames.shape
    pixels_per_frame = height * width
    total_pixels = frame_count * pixels_per_frame
    source_flat = frames.reshape(-1)
    output = np.empty_like(frames)
    output_flat = output.reshape(-1)
    alpha_flat = alpha.reshape(-1)

    # A flat pixel loop parallelizes well and performs only integer arithmetic.
    # (value * alpha + 127) // 255 is rounded 8-bit alpha multiplication.
    for flat_pixel in prange(total_pixels):
        alpha_value = int(alpha_flat[flat_pixel % pixels_per_frame])
        source_index = flat_pixel * 3
        output_flat[source_index] = (int(source_flat[source_index]) * alpha_value + 127) // 255
        output_flat[source_index + 1] = (int(source_flat[source_index + 1]) * alpha_value + 127) // 255
        output_flat[source_index + 2] = (int(source_flat[source_index + 2]) * alpha_value + 127) // 255
    return output


def apply_screen_shape_to_rgb_array(frame, screen_shape="Default", rotation_safe=False):
    """Mask one RGB frame; rotation_safe fits the silhouette for arbitrary-angle rotation."""
    array = np.asarray(frame, dtype=np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError("RGB frame must have shape (height, width, 3).")
    selected = normalize_screen_shape(screen_shape)
    contiguous = np.ascontiguousarray(array)
    if selected == "Default":
        return contiguous.copy()
    alpha = _screen_shape_alpha_mask(
        contiguous.shape[1], contiguous.shape[0], selected,
        rotation_safe=rotation_safe,
    )
    result = _apply_screen_shape_mask_numba(
        contiguous[np.newaxis, ...], np.ascontiguousarray(alpha)
    )[0]
    return np.ascontiguousarray(result)


def apply_screen_shape_to_rgb_batch(frames, screen_shape="Default", rotation_safe=False):
    """Apply one screen-shape mask to an RGB batch, optionally fitting it for rotation."""
    array = np.asarray(frames, dtype=np.uint8)
    if array.ndim == 3:
        array = array[np.newaxis, ...]
    if array.ndim != 4 or array.shape[-1] != 3:
        raise ValueError("RGB frame batch must have shape (frames, height, width, 3).")
    selected = normalize_screen_shape(screen_shape)
    array = np.ascontiguousarray(array)
    if selected == "Default":
        return array.copy()
    alpha = _screen_shape_alpha_mask(
        array.shape[2], array.shape[1], selected,
        rotation_safe=rotation_safe,
    )
    result = _apply_screen_shape_mask_numba(
        array, np.ascontiguousarray(alpha)
    )
    return np.ascontiguousarray(result)


def apply_screen_shape(image, screen_shape="Default", rotation_safe=False):
    """Return an RGB image clipped to the selected silhouette, optionally fitted for rotation."""
    selected = normalize_screen_shape(screen_shape)
    rgb = image.convert("RGB")
    if selected == "Default":
        return rgb.copy()
    result = apply_screen_shape_to_rgb_array(
        np.asarray(rgb, dtype=np.uint8), selected, rotation_safe=rotation_safe
    )
    return Image.fromarray(result, mode="RGB")


@njit(parallel=True, nogil=True, fastmath=True, cache=False)
def _affine_transform_rgb_reflect(source, inverse):
    """Sample an inverse affine transform with mirrored edge extension.

    Mirroring the source beyond its edges ensures every output pixel is filled
    after cursor-centered rotation, without introducing black/empty corners.
    """
    height, width, channels = source.shape
    output = np.empty_like(source)
    period_x = max(1, width * 2)
    period_y = max(1, height * 2)

    for y in prange(height):
        output_y = y + 0.5
        for x in range(width):
            output_x = x + 0.5
            source_x_edge = (
                inverse[0, 0] * output_x
                + inverse[0, 1] * output_y
                + inverse[0, 2]
            )
            source_y_edge = (
                inverse[1, 0] * output_x
                + inverse[1, 1] * output_y
                + inverse[1, 2]
            )

            source_x = int(math.floor(source_x_edge)) % period_x
            source_y = int(math.floor(source_y_edge)) % period_y
            if source_x >= width:
                source_x = period_x - 1 - source_x
            if source_y >= height:
                source_y = period_y - 1 - source_y

            for channel in range(channels):
                output[y, x, channel] = source[source_y, source_x, channel]

    return output


def _cursor_rotation_inverse_matrix(operations, width, height):
    """Compose cursor-centred rotations and return their inverse affine matrix."""
    if width < 1 or height < 1:
        return None
    forward = np.eye(3, dtype=np.float64)
    for operation in operations:
        try:
            angle_degrees, pivot_x_ratio, pivot_y_ratio = operation
            angle_degrees = float(angle_degrees)
            pivot_x_ratio = min(1.0, max(0.0, float(pivot_x_ratio)))
            pivot_y_ratio = min(1.0, max(0.0, float(pivot_y_ratio)))
        except (TypeError, ValueError):
            raise ValueError("Cursor rotation operations must contain angle and normalized pivot coordinates.")
        if not math.isfinite(angle_degrees):
            raise ValueError("Cursor rotation angle must be finite.")
        if abs(angle_degrees) < 1e-12:
            continue
        radians = math.radians(angle_degrees)
        cosine = math.cos(radians)
        sine = math.sin(radians)
        pivot_x = pivot_x_ratio * max(0, width - 1) + 0.5
        pivot_y = pivot_y_ratio * max(0, height - 1) + 0.5
        around_pivot = np.array(
            [
                [cosine, -sine, pivot_x - cosine * pivot_x + sine * pivot_y],
                [sine, cosine, pivot_y - sine * pivot_x - cosine * pivot_y],
                [0.0, 0.0, 1.0],
            ], dtype=np.float64,
        )
        forward = around_pivot @ forward
    if np.allclose(forward, np.eye(3, dtype=np.float64), atol=1e-12):
        return None
    return np.ascontiguousarray(np.linalg.inv(forward), dtype=np.float64)


def apply_cursor_rotation_operations(image, operations):
    """CPU fallback for cursor-centred image rotation with mirrored edge extension."""
    source = image.convert("RGB")
    if not operations:
        return source.copy()
    width, height = source.size
    inverse = _cursor_rotation_inverse_matrix(operations, width, height)
    if inverse is None:
        return source.copy()
    transformed = _affine_transform_rgb_reflect(
        np.ascontiguousarray(np.asarray(source, dtype=np.uint8)), inverse
    )
    return Image.fromarray(transformed, mode="RGB")


def _apply_screen_effect_cpu(image, effect="None"): 
    """Apply one named screen effect to a PIL image without mutating its source."""
    effect = str(effect or "None")
    if effect not in SCREEN_EFFECT_OPTIONS:
        raise ValueError(f"Unsupported screen effect: {effect!r}")
    if effect == "None":
        return image.copy()
    rgb = image.convert("RGB")
    if effect == "Gaussian Blur":
        return rgb.filter(ImageFilter.GaussianBlur(radius=2.0))
    if effect == "Soft Blur":
        return rgb.filter(ImageFilter.GaussianBlur(radius=0.8))
    if effect == "Sharpen":
        return rgb.filter(ImageFilter.SHARPEN)
    if effect == "Strong Sharpen":
        return rgb.filter(ImageFilter.UnsharpMask(radius=2.0, percent=180, threshold=2))
    if effect == "Posterize":
        return ImageOps.posterize(rgb, bits=3)
    if effect == "Grayscale":
        return ImageOps.grayscale(rgb).convert("RGB")
    if effect == "Sepia":
        source = np.asarray(rgb, dtype=np.float32)
        matrix = np.array(
            [[0.393, 0.769, 0.189], [0.349, 0.686, 0.168], [0.272, 0.534, 0.131]],
            dtype=np.float32,
        )
        return Image.fromarray(np.clip(source @ matrix.T, 0, 255).astype(np.uint8), mode="RGB")
    if effect == "Invert":
        return ImageOps.invert(rgb)
    if effect == "Edge Detect":
        return rgb.filter(ImageFilter.FIND_EDGES)
    if effect == "Emboss":
        return rgb.filter(ImageFilter.EMBOSS)
    if effect == "High Contrast":
        return ImageEnhance.Contrast(rgb).enhance(1.8)
    if effect == "Vignette":
        source = np.asarray(rgb, dtype=np.float32)
        height, width = source.shape[:2]
        y, x = np.ogrid[-1.0:1.0:complex(height), -1.0:1.0:complex(width)]
        distance = np.sqrt((x * 0.82) ** 2 + y ** 2)
        mask = np.clip(1.0 - 0.48 * np.maximum(0.0, distance - 0.20) ** 1.5, 0.48, 1.0)
        result = np.clip(source * mask[..., np.newaxis], 0, 255).astype(np.uint8)
        return Image.fromarray(result, mode="RGB")
    if effect == "Vintage":
        vintage = apply_screen_effect(rgb, "Sepia")
        vintage = ImageEnhance.Color(vintage).enhance(0.72)
        return ImageEnhance.Contrast(vintage).enhance(0.92)

    if effect in {
        "True Scanlines", "True Scanlines 2x", "True Scanlines 1+2",
        "True Scanlines 2+3",
    }:
        # Preserve image rows exactly and set designated scanline rows to zero.
        source = np.asarray(rgb, dtype=np.uint8).copy()
        row_indices = np.arange(source.shape[0])
        if effect == "True Scanlines":
            black_rows = (row_indices % 2) == 1
        elif effect == "True Scanlines 2x":
            # Pattern repeats every four rows: image, image, black, black.
            black_rows = (row_indices % 4) >= 2
        elif effect == "True Scanlines 1+2":
            # Pattern repeats every three rows: image, black, black.
            black_rows = (row_indices % 3) != 0
        else:
            # Pattern repeats every five rows: image, image, black, black, black.
            black_rows = (row_indices % 5) >= 2
        source[black_rows, :, :] = 0
        return Image.fromarray(source, mode="RGB")

    return rgb


CRT_SCREEN_EFFECTS = frozenset({
    "True Scanlines", "True Scanlines 2x", "True Scanlines 1+2",
    "True Scanlines 2+3",
})
_OPENCL_CRT_LAST_ERROR = None
_OPENCL_CRT_LAST_BACKEND = "CPU"


def _apply_screen_effect_cpu_array(frame, effect):
    image = Image.fromarray(np.ascontiguousarray(frame, dtype=np.uint8), mode="RGB")
    return np.ascontiguousarray(
        np.asarray(_apply_screen_effect_cpu(image, effect), dtype=np.uint8)
    )


_OPENCL_GRAYSCALE_LAST_BACKEND = "CPU"
_OPENCL_GRAYSCALE_LAST_ERROR = None


def _apply_grayscale_with_opencl_or_cpu(frames):
    """Prefer OpenCL for the final grayscale conversion, with exact CPU fallback."""
    global _OPENCL_GRAYSCALE_LAST_BACKEND, _OPENCL_GRAYSCALE_LAST_ERROR
    if not GRAYSCALE_MODE_ENABLED:
        _OPENCL_GRAYSCALE_LAST_BACKEND = "None"
        return np.asarray(frames, dtype=np.uint8).copy()
    try:
        renderer = get_opencl_renderer()
        result = renderer.grayscale_rgb_batch(frames, GRAYSCALE_COLOR_DEPTH)
        _OPENCL_GRAYSCALE_LAST_BACKEND = "OpenCL GPU"
        _OPENCL_GRAYSCALE_LAST_ERROR = None
        return np.ascontiguousarray(result, dtype=np.uint8)
    except Exception as exc:
        _OPENCL_GRAYSCALE_LAST_BACKEND = "CPU fallback"
        _OPENCL_GRAYSCALE_LAST_ERROR = f"{type(exc).__name__}: {exc}"
        return apply_grayscale_to_rgb_array(frames)


def apply_screen_effect_to_rgb_batch(frames, effect="None", apply_grayscale=None):
    """Apply an effect to an N×H×W×3 batch, using OpenCL for CRT effects when available.

    The main Renderer preference controls image/fractal generation. CRT shaders use
    the available OpenCL GPU independently, even when CPU is the selected renderer.
    CPU processing remains a compatible fallback on systems without OpenCL.
    ``apply_grayscale=None`` preserves the legacy global grayscale behavior; callers
    with already-quantized source colors can pass False to avoid another workspace's
    global grayscale state leaking into this post-processing pass.
    """
    global _OPENCL_CRT_LAST_ERROR, _OPENCL_CRT_LAST_BACKEND
    array = np.asarray(frames, dtype=np.uint8)
    if array.ndim == 3:
        array = array[np.newaxis, ...]
    if array.ndim != 4 or array.shape[-1] != 3:
        raise ValueError("RGB frame batch must have shape (frames, height, width, 3).")
    array = np.ascontiguousarray(array)
    selected = str(effect or "None")
    if selected not in SCREEN_EFFECT_OPTIONS:
        raise ValueError(f"Unsupported screen effect: {selected!r}")
    use_grayscale = GRAYSCALE_MODE_ENABLED if apply_grayscale is None else bool(apply_grayscale)
    if selected == "None":
        _OPENCL_CRT_LAST_BACKEND = "None"
        result = array.copy()
        return _apply_grayscale_with_opencl_or_cpu(result) if use_grayscale else result
    if selected in CRT_SCREEN_EFFECTS and _OPENCL_CRT_LAST_ERROR is None:
        try:
            renderer = get_opencl_renderer()
            result = renderer.apply_crt_effect_batch(array, selected)
            _OPENCL_CRT_LAST_BACKEND = "OpenCL GPU"
            result = np.ascontiguousarray(result, dtype=np.uint8)
            return _apply_grayscale_with_opencl_or_cpu(result) if use_grayscale else result
        except Exception as exc:
            _OPENCL_CRT_LAST_ERROR = (
                f"{type(exc).__name__}: {exc}"
            )
    if selected in CRT_SCREEN_EFFECTS:
        _OPENCL_CRT_LAST_BACKEND = "CPU fallback"
    else:
        _OPENCL_CRT_LAST_BACKEND = "CPU"
    result = np.stack(
        [_apply_screen_effect_cpu_array(frame, selected) for frame in array], axis=0
    )
    return _apply_grayscale_with_opencl_or_cpu(result) if use_grayscale else result


def apply_screen_effect(image, effect="None", apply_grayscale=None):
    """Apply a screen effect; CRT shaders prefer OpenCL and fall back to CPU."""
    selected = str(effect or "None")
    if selected not in SCREEN_EFFECT_OPTIONS:
        raise ValueError(f"Unsupported screen effect: {selected!r}")
    frame = np.asarray(image.convert("RGB"), dtype=np.uint8)
    result = apply_screen_effect_to_rgb_batch(
        frame, selected, apply_grayscale=apply_grayscale
    )[0]
    return Image.fromarray(result, mode="RGB")


def apply_voxel_appearance(image, screen_effect="None", screen_shape="Default"):
    """Apply 2D appearance controls to an RGBA voxel render without losing alpha.

    Screen effects operate on the RGB channels, while the selected silhouette is
    multiplied into the voxel renderer's existing alpha channel. The transparent
    field around the 3D object therefore remains transparent for PNG export.
    """
    source = image.convert("RGBA")
    rgba = np.asarray(source, dtype=np.uint8).copy()
    selected_effect = str(screen_effect or "None")
    if selected_effect not in SCREEN_EFFECT_OPTIONS:
        raise ValueError(f"Unsupported screen effect: {selected_effect!r}")
    if selected_effect != "None":
        effected = apply_screen_effect(
            Image.fromarray(rgba[:, :, :3], mode="RGB"), selected_effect,
            apply_grayscale=False,
        )
        rgba[:, :, :3] = np.asarray(effected, dtype=np.uint8)

    selected_shape = normalize_screen_shape(screen_shape)
    if selected_shape != "Default":
        mask = _screen_shape_alpha_mask(
            rgba.shape[1], rgba.shape[0], selected_shape
        )
        alpha = rgba[:, :, 3].astype(np.uint16)
        rgba[:, :, 3] = ((alpha * mask.astype(np.uint16) + 127) // 255).astype(np.uint8)

    return Image.fromarray(rgba, mode="RGBA")


def composite_voxel_png_on_black(image):
    """Return an opaque RGB image with transparent voxel pixels on pure black.

    The live 3D preview remains RGBA/transparent so it can be shown over the
    application's dark canvas. PNG export is intentionally different: a fully
    opaque black background avoids viewers replacing transparent areas with a
    white or gray checkerboard. Partially transparent voxel edges are
    alpha-composited against black to avoid halos.
    """
    rgba = image.convert("RGBA")
    black = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
    black.alpha_composite(rgba)
    return black.convert("RGB")


def encode_voxel_rotation_video(
    output_path,
    scene,
    view_state,
    duration_seconds=VIDEO_DEFAULT_SECONDS,
    fps=VIDEO_DEFAULT_FPS,
    bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS,
    rotation_degrees=0,
    rotation_direction="Clockwise",
    voxel_backend="Automatic",
    encoder_mode="Automatic",
    video_codec=VIDEO_DEFAULT_CODEC,
    cancel_control=None,
    screen_effect="None",
    screen_shape="Default",
    progress_callback=None,
    rotation_x_degrees=0,
    rotation_z_degrees=0,
):
    """Generate and render a fresh random 3D voxel scene for every MP4 frame.

    The encoder produces exactly ``duration_seconds * fps`` individually
    generated frames. Each frame receives new voxel positions and colors
    inside the same invisible object boundary, using the selected voxel shape,
    size, color depth, grayscale mode and custom low-bit palette. The camera
    orientation is preserved; independent X, Y and Z rotation amounts are
    progressive additional effects and all default to zero. A shared direction
    selector controls the sign of all enabled axes. Frames are generated/rendered one at a time and streamed
    to FFmpeg, avoiding a large in-memory frame stack. Transparent pixels are
    composited over black, matching the 3D PNG export convention.

    The requested FPS is the encoded playback rate. Rendering may take longer
    than real time for large resolutions or voxel budgets; the resulting file
    still contains exactly duration × FPS distinct generated scenes.
    """
    if cancel_control is not None:
        cancel_control.check()
    if not isinstance(scene, dict):
        raise ValueError("Generate a 3D voxel object before exporting a video.")
    try:
        width, height = (int(value) for value in scene["output_size"])
        duration_seconds = int(duration_seconds)
        fps = int(fps)
        rotation_degrees = float(rotation_degrees)  # Y-axis compatibility name
        rotation_x_degrees = float(rotation_x_degrees)
        rotation_z_degrees = float(rotation_z_degrees)
        bitrate_kbps = int(bitrate_kbps)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValueError("The 3D scene or video settings are invalid.") from None
    if not VIDEO_MIN_SECONDS <= duration_seconds <= VIDEO_MAX_SECONDS:
        raise ValueError("Video duration must be between 1 and 60 seconds.")
    if fps not in VIDEO_FPS_OPTIONS:
        raise ValueError("Frame rate must be 30, 60 or 120 FPS.")
    if not -360.0 <= rotation_degrees <= 360.0:
        raise ValueError("Object Y rotation must be between -360 and 360 degrees.")
    if not -360.0 <= rotation_x_degrees <= 360.0:
        raise ValueError("Object X rotation must be between -360 and 360 degrees.")
    if not -360.0 <= rotation_z_degrees <= 360.0:
        raise ValueError("Object Z rotation must be between -360 and 360 degrees.")
    if rotation_direction not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")
    validate_video_dimensions(width, height, video_codec)
    if bitrate_kbps <= 0:
        raise ValueError("Video bitrate must be a positive value.")
    bitrate_kbps = _video_bitrate_for_resolution(width, height, bitrate_kbps)
    total_frames = duration_seconds * fps
    selected_shape = normalize_screen_shape(screen_shape)

    requested_backend = str(voxel_backend or "Automatic").strip()
    if requested_backend not in ("Automatic", "OpenCL GPU", "CPU"):
        raise ValueError("3D renderer must be Automatic, OpenCL GPU or CPU.")
    renderer = None
    selected_backend = "CPU"
    fallback_reason = None
    if requested_backend in ("Automatic", "OpenCL GPU"):
        try:
            renderer = get_opencl_renderer()
            selected_backend = "GPU"
        except Exception as exc:
            if requested_backend == "OpenCL GPU":
                raise RuntimeError(
                    f"OpenCL GPU rendering was selected, but the GPU is unavailable: {exc}"
                ) from exc
            fallback_reason = str(exc)

    encoder_info = select_video_encoder(
        video_codec,
        encoder_mode=str(encoder_mode or "Automatic"),
    )
    ffmpeg_exe = encoder_info["ffmpeg"]
    command = [
        ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
        "-filter_threads", str(_ffmpeg_thread_count()),
        "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{width}x{height}", "-framerate", str(fps),
        "-i", "pipe:0", "-an", "-vf", _ffmpeg_video_output_filter(),
        "-frames:v", str(total_frames),
        *_video_encoder_arguments(
            encoder_info, bitrate_kbps, width, height, fps, quality_mode=False
        ),
        "-r", str(fps), "-movflags", "+faststart", output_path,
    ]
    # One fresh entropy-seeded PCG64DXSM stream is consumed continuously across
    # frames. Every call to generate_voxel_scene draws a new coordinate sample
    # and a new set of voxel colors while retaining the same selected 3D setup.
    frame_rng = create_random_generator()
    frame_scene_options = {
        "output_width": width,
        "output_height": height,
        "object_shape": str(scene.get("object_shape", "Sphere")),
        "voxel_shape": str(scene.get("voxel_shape", "Cube")),
        "voxel_size": int(scene.get("voxel_size", 4)),
        "color_depth": int(scene.get("color_depth", 24)),
        "grayscale": bool(scene.get("grayscale", False)),
        "black_pixel_percent": int(scene.get("black_pixel_percent", 0)),
        "rng": frame_rng,
        "low_bit_palette": scene.get("low_bit_palette"),
        "max_voxels": scene.get("render_voxel_budget"),
    }

    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE, bufsize=0, **hidden_subprocess_options(),
    )
    if cancel_control is not None:
        cancel_control.attach_process(process)

    view_state = dict(view_state) if isinstance(view_state, dict) else {}
    base_orientation = view_orientation_matrix(view_state)
    zoom = float(view_state.get("zoom", 1.0))
    pan_x = float(view_state.get("pan_x", 0.0))
    pan_y = float(view_state.get("pan_y", 0.0))
    direction_sign = 1.0 if rotation_direction == "Clockwise" else -1.0
    try:
        # Apply independent world-axis rotations in a fixed X -> Y -> Z order.
        # The same normalized progress drives all three axes, and one sampled
        # zoom ceiling keeps every combined pose safely inside the output frame.
        def orientation_at_progress(progress):
            orientation = base_orientation
            for axis, axis_degrees in (
                ("X", rotation_x_degrees),
                ("Y", rotation_degrees),
                ("Z", rotation_z_degrees),
            ):
                if axis_degrees:
                    orientation = apply_world_axis_rotation(
                        orientation, axis, axis_degrees * direction_sign * progress
                    )
            return orientation

        safe_zoom = zoom
        if rotation_x_degrees > 0.0 or rotation_degrees > 0.0 or rotation_z_degrees > 0.0:
            for sample_index in range(73):
                if cancel_control is not None:
                    cancel_control.check()
                progress = sample_index / 72.0
                orientation = orientation_at_progress(progress)
                safe_zoom = min(
                    safe_zoom,
                    maximum_zoom_for_scene(scene, orientation_matrix=orientation),
                )

        for frame_number in range(total_frames):
            if cancel_control is not None:
                cancel_control.check()
            # Render a distinct orientation for every output frame. Dividing
            # by total_frames (rather than total_frames - 1) avoids duplicating
            # the starting pose as the final frame of a seamless full turn.
            progress = frame_number / max(1, total_frames)
            orientation = orientation_at_progress(progress)
            # B-mode animation: generate a completely fresh voxel arrangement
            # and fresh voxel colors for every output frame. Object shape,
            # voxel shape/size, color settings and custom low-bit palette stay
            # constant across the clip.
            frame_scene = generate_voxel_scene(**frame_scene_options)
            if int(frame_scene.get("occupied_voxels", 0)) <= 0:
                raise RuntimeError(
                    "A 3D video frame contained no voxels. Choose a smaller voxel size "
                    "or a higher output resolution."
                )
            try:
                frame_rgba, _render_info = render_voxel_scene(
                    frame_scene,
                    orientation_matrix=orientation,
                    zoom=safe_zoom,
                    pan_x=pan_x,
                    pan_y=pan_y,
                    backend=selected_backend,
                    opencl_renderer=renderer,
                )
            except Exception as exc:
                if requested_backend != "Automatic" or selected_backend != "GPU":
                    raise
                selected_backend = "CPU"
                renderer = None
                fallback_reason = str(exc)
                frame_rgba, _render_info = render_voxel_scene(
                    frame_scene,
                    orientation_matrix=orientation,
                    zoom=safe_zoom,
                    pan_x=pan_x,
                    pan_y=pan_y,
                    backend="CPU",
                    opencl_renderer=None,
                )
            if cancel_control is not None:
                cancel_control.check()
            frame_rgba = apply_voxel_appearance(
                frame_rgba,
                screen_effect=screen_effect,
                screen_shape=selected_shape,
            )
            frame_rgb = composite_voxel_png_on_black(frame_rgba)
            _write_all_to_pipe(process.stdin, np.asarray(frame_rgb, dtype=np.uint8).tobytes())
            if progress_callback and (
                (frame_number + 1) % 2 == 0 or frame_number + 1 == total_frames
            ):
                progress_callback(frame_number + 1)

        process.stdin.close()
        error_text = process.stderr.read().decode("utf-8", errors="replace")
        process.stderr.close()
        return_code = process.wait()
        if return_code != 0:
            raise RuntimeError(
                "FFmpeg failed to encode the 3D voxel video."
                + (f"\n\nFFmpeg details:\n{error_text}" if error_text else "")
            )
        if cancel_control is not None:
            cancel_control.check()
            cancel_control.detach_process(process)
        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("FFmpeg finished, but no 3D MP4 file was created.")
        if progress_callback:
            progress_callback(total_frames)
        return {
            "frames": total_frames,
            "width": width,
            "height": height,
            "backend": selected_backend,
            "device": opencl_device_label(renderer.device) if renderer is not None else None,
            "encoder": encoder_info["encoder"],
            "encoder_label": encoder_info.get("label", encoder_info["encoder"]),
            "encoder_fallback_reason": encoder_info.get("fallback_reason"),
            "fallback_reason": fallback_reason,
            "codec": encoder_info["codec"],
            "animation_mode": "random_scene_per_frame",
            "randomized_frames": total_frames,
            "rotation_axis": "Y",  # Legacy compatibility for existing result consumers.
            "rotation_degrees": rotation_degrees,
            "rotation_x_degrees": rotation_x_degrees,
            "rotation_y_degrees": rotation_degrees,
            "rotation_z_degrees": rotation_z_degrees,
            "rotation_axes": {
                "X": rotation_x_degrees,
                "Y": rotation_degrees,
                "Z": rotation_z_degrees,
            },
        }
    except Exception:
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        except Exception:
            pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        _remove_incomplete_video_file(output_path)
        if cancel_control is not None:
            cancel_control.detach_process(process)
            if cancel_control.cancelled:
                raise VideoExportCancelled("3D video export cancelled. Incomplete output removed.")
        raise


def apply_screen_effect_to_rgb_array(frame, effect="None"):
    """Apply an effect to an H×W×3 uint8 frame and return contiguous RGB."""
    array = np.asarray(frame, dtype=np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError("RGB frame must have shape (height, width, 3).")
    return np.ascontiguousarray(
        apply_screen_effect_to_rgb_batch(array, effect)[0], dtype=np.uint8
    )


def _write_all_to_pipe(pipe, data):
    """Write every byte to an unbuffered FFmpeg stdin pipe.

    ``Popen(..., bufsize=0)`` exposes a raw pipe whose ``write`` method may
    accept fewer bytes than requested. That matters for 4K RGB frames (about
    24.9 MB each): ignoring a short write shifts rawvideo frame boundaries and
    can create visible corruption. Keep writing until the complete frame or
    batch has been accepted, and fail clearly if the pipe stops making progress.
    """
    view = memoryview(data).cast("B")
    total = len(view)
    offset = 0
    while offset < total:
        written = pipe.write(view[offset:])
        if written is None:
            raise BlockingIOError("FFmpeg input pipe did not accept frame data.")
        if written <= 0:
            raise BrokenPipeError("FFmpeg input pipe closed before the full frame was written.")
        offset += written
    return total


def _opencl_video_batch_size(width, height):
    """Choose a batch that keeps GPU allocations bounded on 1080p and 4K."""
    bytes_per_frame = max(1, int(width) * int(height) * 3)
    target_batch_bytes = 32 * 1024 * 1024
    return max(1, min(4, target_batch_bytes // bytes_per_frame))


def _ffmpeg_video_output_filter():
    """Format frames already rotated on the GPU for broadly compatible HEVC."""
    return "pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p"


_VIDEO_ENCODER_CACHE = None
_VIDEO_ENCODER_CACHE_LOCK = threading.Lock()


def normalize_video_codec(codec):
    """Normalize user-facing codec labels to the internal h264/hevc keys."""
    value = str(codec).strip().lower().replace(" ", "")
    if value in ("h264", "h.264", "avc", "h.264/avc"):
        return "h264"
    if value in ("h265", "h.265", "hevc", "h.265/hevc"):
        return "hevc"
    raise ValueError("Video codec must be H.264 or H.265/HEVC.")


def video_codec_label(codec):
    return "H.264/AVC" if normalize_video_codec(codec) == "h264" else "H.265/HEVC"


def video_max_pixels_for_codec(codec):
    """Return the application's per-frame export limit for the selected codec.

    H.264 retains the existing 4K UHD safety limit. HEVC uses the maximum
    luma picture size specified for Levels 6.0–6.2, which admits 7680×4320
    (8K UHD) while correctly rejecting an 8192×8192 square frame.
    """
    return (
        VIDEO_MAX_PIXELS_HEVC
        if normalize_video_codec(codec) == "hevc"
        else VIDEO_MAX_PIXELS_H264
    )


def video_resolution_limit_message(codec):
    """Return a codec-specific, user-facing explanation of the frame limit."""
    if normalize_video_codec(codec) == "hevc":
        return (
            "H.265/HEVC video export is limited to 35,651,584 pixels per frame "
            "(HEVC Level 6.x maximum; 7680 × 4320 / 8K UHD is supported). "
            "Reduce the selected width or height if it exceeds this limit."
        )
    return (
        "H.264/AVC video export is limited to 8,294,400 pixels per frame "
        "(up to 3840 × 2160 / 4K UHD). Reduce the selected width or height."
    )


def validate_video_dimensions(width, height, codec):
    """Validate positive frame dimensions against the chosen codec's limit."""
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError("Video width and height must be positive.")
    limit = video_max_pixels_for_codec(codec)
    if width * height > limit:
        raise ValueError(video_resolution_limit_message(codec))
    return width, height


def _ffmpeg_binary_candidates():
    """Return system FFmpeg first, followed by the imageio-bundled fallback."""
    candidates = []
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        candidates.append(system_ffmpeg)
    try:
        bundled_ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled_ffmpeg:
            candidates.append(bundled_ffmpeg)
    except Exception:
        pass
    unique = []
    seen = set()
    for candidate in candidates:
        normalized = os.path.normcase(os.path.abspath(candidate))
        if normalized not in seen and os.path.isfile(candidate):
            seen.add(normalized)
            unique.append(candidate)
    return unique


def _ffmpeg_encoder_listing(ffmpeg_exe):
    """Read FFmpeg's available encoder list, raising a useful error on failure."""
    result = subprocess.run(
        [ffmpeg_exe, "-hide_banner", "-encoders"],
        capture_output=True, text=True, timeout=30, check=False,
        **hidden_subprocess_options(),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"Could not inspect FFmpeg encoders: {detail}")
    return result.stdout


def _probe_nvenc_encoder(ffmpeg_exe, encoder_name, quality_mode=False):
    """Initialize the requested NVENC rate-control mode before selecting it.

    A successful normal VBR probe does not guarantee the driver's 1x1
    constrained VBR-CQ path is usable. Probe the quality path separately and
    choose the CPU encoder before opening the real frame pipe when NVENC cannot
    initialize it.
    """
    probe_width = 256
    probe_height = 256
    # Exercise several quality-mode frames during capability detection, not
    # just encoder initialization on a single frame. This catches rate-control
    # or GOP failures before the application's real frame pipe is opened.
    probe_frames = 8 if quality_mode else 1
    test_frame = bytes(probe_width * probe_height * 3) * probe_frames
    if quality_mode and encoder_name == "h264_nvenc":
        # Probe the same strict 4K/120 CBR profile used by production exports.
        # Do not mix -cq with -b:v: NVENC VBR-CQ is quality-driven and does not
        # reliably honor the requested average target for this random-noise input.
        bitrate = VIDEO_H264_4K120_CBR_BITRATE_KBPS
        gop_size = _h264_quality_mode_gop_frames(120)
        encoder_args = [
            "-c:v", encoder_name, "-preset", "p5", "-tune", "hq",
            "-rc", "cbr", "-b:v", f"{bitrate}k", "-maxrate", f"{bitrate}k",
            "-bufsize", f"{VIDEO_H264_4K120_CBR_BUFFER_KBPS}k",
            "-g", str(gop_size), "-bf", "0", "-no-scenecut", "1",
            "-strict_gop", "1", "-rc-lookahead", "0",
            "-spatial-aq", "0", "-temporal-aq", "0",
        ]
    elif quality_mode and encoder_name == "hevc_nvenc":
        # Probe the same bounded VBR-CQ path used by every 1x1 HEVC export.
        # CQ controls quality while maxrate/VBV cap the peak; -b:v 0 avoids
        # turning the ceiling into an average-bitrate target.
        maxrate = VIDEO_HEVC_QUALITY_MODE_MAXRATE_KBPS
        encoder_args = [
            "-c:v", encoder_name, "-preset", "p5", "-tune", "hq",
            "-rc", "vbr", "-cq", str(VIDEO_HEVC_QUALITY_MODE_CQ),
            "-b:v", "0", "-maxrate", f"{maxrate}k",
            "-bufsize", f"{maxrate}k",
            "-g", "0", "-bf", "0", "-rc-lookahead", "0",
            "-spatial-aq", "0", "-temporal-aq", "0",
        ]
    else:
        encoder_args = [
            "-c:v", encoder_name, "-preset", "p5", "-tune", "hq",
            "-rc", "vbr", "-b:v", "1000k", "-maxrate", "1000k",
            "-bufsize", "2000k",
        ]
    command = [
        ffmpeg_exe, "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{probe_width}x{probe_height}", "-framerate", "30", "-i", "pipe:0",
        "-frames:v", str(probe_frames), "-an", *encoder_args,
        "-pix_fmt", "yuv420p", "-f", "null", "-",
    ]
    try:
        result = subprocess.run(
            command, input=test_frame, capture_output=True, text=False,
            timeout=20, check=False, **hidden_subprocess_options(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"NVENC probe could not run: {exc}"
    if result.returncode == 0:
        return True, None
    detail = (result.stderr or result.stdout or b"").decode(
        "utf-8", errors="replace"
    ).strip()
    detail = detail[:500] if detail else ""
    return False, detail or f"NVENC probe exited with code {result.returncode}."


def _probe_hevc_nvenc(ffmpeg_exe, quality_mode=False):
    """Backward-compatible HEVC NVENC probe wrapper."""
    return _probe_nvenc_encoder(ffmpeg_exe, "hevc_nvenc", quality_mode=quality_mode)


def _probe_h264_nvenc(ffmpeg_exe, quality_mode=False):
    """Probe the NVIDIA H.264 encoder."""
    return _probe_nvenc_encoder(ffmpeg_exe, "h264_nvenc", quality_mode=quality_mode)


def select_video_encoder(
    codec=VIDEO_DEFAULT_CODEC, force_refresh=False, quality_mode=False,
    encoder_mode="Automatic",
):
    """Select an FFmpeg encoder, honoring an explicit CPU-renderer choice.

    Automatic prefers a working NVENC encoder and falls back to libx264/libx265.
    CPU skips NVENC entirely and selects the software encoder, so the Renderer
    dropdown's CPU option also guarantees CPU-only video encoding.
    """
    global _VIDEO_ENCODER_CACHE
    codec_key = normalize_video_codec(codec)
    nvenc_name = "h264_nvenc" if codec_key == "h264" else "hevc_nvenc"
    software_name = "libx264" if codec_key == "h264" else "libx265"
    pretty_codec = video_codec_label(codec)
    probe = _probe_h264_nvenc if codec_key == "h264" else _probe_hevc_nvenc
    quality_mode = bool(quality_mode)
    normalized_encoder_mode = str(encoder_mode).strip().capitalize()
    if normalized_encoder_mode not in ("Automatic", "Cpu", "Gpu"):
        raise ValueError("Video encoder mode must be Automatic, CPU or GPU.")
    force_cpu = normalized_encoder_mode == "Cpu"
    cache_key = (codec_key, quality_mode, normalized_encoder_mode)

    with _VIDEO_ENCODER_CACHE_LOCK:
        if not isinstance(_VIDEO_ENCODER_CACHE, dict):
            _VIDEO_ENCODER_CACHE = {}
        if cache_key in _VIDEO_ENCODER_CACHE and not force_refresh:
            return dict(_VIDEO_ENCODER_CACHE[cache_key])

        candidates = _ffmpeg_binary_candidates()
        if not candidates:
            raise RuntimeError(
                "FFmpeg was not found. Install FFmpeg or reinstall imageio-ffmpeg."
            )

        inspected = []
        nvenc_failures = []
        listing_errors = []
        for ffmpeg_exe in candidates:
            try:
                listing = _ffmpeg_encoder_listing(ffmpeg_exe)
            except Exception as exc:
                listing_errors.append(f"{ffmpeg_exe}: {exc}")
                continue
            inspected.append((ffmpeg_exe, listing))

        # An explicit CPU renderer selection must not probe or select NVENC.
        # This is separate from Automatic mode, which continues to prefer NVENC.
        if not force_cpu:
            for ffmpeg_exe, listing in inspected:
                if nvenc_name not in listing:
                    continue
                available, reason = probe(ffmpeg_exe, quality_mode=quality_mode)
                if available:
                    selected = {
                        "ffmpeg": ffmpeg_exe,
                        "encoder": nvenc_name,
                        "codec": pretty_codec,
                        "codec_key": codec_key,
                        "encoder_mode": normalized_encoder_mode,
                        "label": f"NVIDIA NVENC hardware encoder ({pretty_codec})",
                        "hardware": True,
                        "fallback_reason": None,
                    }
                    _VIDEO_ENCODER_CACHE[cache_key] = dict(selected)
                    return selected
                nvenc_failures.append(f"{ffmpeg_exe}: {reason}")

        for ffmpeg_exe, listing in inspected:
            if software_name not in listing:
                continue
            reasons = [] if force_cpu else (nvenc_failures or (
                [f"NVENC is not included (missing {nvenc_name}) in the available FFmpeg builds."]
                if not any(nvenc_name in item[1] for item in inspected) else []
            ))
            fallback_reason = "; ".join(reasons) if reasons else None
            selected = {
                "ffmpeg": ffmpeg_exe,
                "encoder": software_name,
                "codec": pretty_codec,
                "codec_key": codec_key,
                "encoder_mode": normalized_encoder_mode,
                "label": f"CPU software encoder ({software_name} {pretty_codec})",
                "hardware": False,
                "fallback_reason": fallback_reason,
            }
            _VIDEO_ENCODER_CACHE[cache_key] = dict(selected)
            return selected

        details = (nvenc_failures if not force_cpu else []) + listing_errors
        detail_text = "\n".join(details)
        if force_cpu:
            requirement = f"the CPU software encoder {software_name}"
        else:
            requirement = f"a working NVIDIA {nvenc_name} encoder or the CPU {software_name} encoder"
        raise RuntimeError(
            f"No usable {pretty_codec} encoder was found. FFmpeg needs {requirement}."
            + (f"\n\nEncoder diagnostics:\n{detail_text}" if detail_text else "")
        )


def select_hevc_encoder(force_refresh=False, quality_mode=False):
    """Backward-compatible selector for the H.265/HEVC encoder."""
    return select_video_encoder(
        "H.265/HEVC", force_refresh=force_refresh, quality_mode=quality_mode
    )


def select_h264_encoder(force_refresh=False, quality_mode=False):
    """Select the H.264/AVC NVENC encoder or its libx264 CPU fallback."""
    return select_video_encoder(
        "H.264", force_refresh=force_refresh, quality_mode=quality_mode
    )


def _h264_quality_mode_maxrate_kbps(width=None, height=None, fps=None):
    """Return the shared 500 Mbit/s ceiling for every 1x1 H.264 resolution.

    The same constrained-quality ceiling is used by x264 and NVENC at all
    output dimensions and frame rates. Non-1x1 exports continue using the
    separate resolution-based fixed-bitrate profiles.
    """
    return int(VIDEO_H264_QUALITY_MODE_DEFAULT_MAXRATE_KBPS)


def _h264_uses_strict_cbr_4k120(width=None, height=None, fps=None):
    """Use strict bitrate control for random 4K120 H.264 exports.

    Measurements from actual MediaInfo reports showed that the previous
    CRF/VBR-CQ + VBV profile exceeded its advertised ceiling. At this demanding
    workload, use a real 500 Mbit/s CBR target for both x264 and NVENC instead
    of combining quality-priority mode with an average-rate target.
    """
    try:
        width, height, fps = int(width), int(height), int(fps)
    except (TypeError, ValueError):
        return False
    return max(width, height) == 3840 and min(width, height) == 2160 and fps >= 120


def _h264_quality_mode_average_target_kbps(width=None, height=None, fps=None):
    """Return the explicit average target for the 4K/120 H.264 CBR profile."""
    if _h264_uses_strict_cbr_4k120(width, height, fps):
        return int(VIDEO_H264_4K120_CBR_BITRATE_KBPS)
    return 0


def _h264_quality_mode_gop_frames(fps=None):
    """Use a long GOP for 1x1 H.264 rather than encoding every frame as I."""
    try:
        fps = max(1, int(fps))
    except (TypeError, ValueError):
        fps = VIDEO_DEFAULT_FPS
    return fps * int(VIDEO_H264_QUALITY_MODE_GOP_SECONDS)


def _hevc_quality_mode_maxrate_kbps(width=None, height=None, fps=None):
    """Return the shared 500 Mbit/s ceiling for every 1x1 HEVC resolution.

    CPU x265 and NVENC use the same quality-driven VBV cap. Extremely small
    outputs retain a conservative floor/cap calculation to avoid initializing
    an unnecessarily large VBV for tiny frames.
    """
    maxrate = int(VIDEO_HEVC_QUALITY_MODE_MAXRATE_KBPS)
    if width is not None and height is not None and fps is not None:
        try:
            width, height, fps = int(width), int(height), int(fps)
        except (TypeError, ValueError):
            return maxrate
        if width > 0 and height > 0 and fps > 0 and width * height < 640 * 360:
            safe_limit = max(500, int(width * height * fps / 1000))
            maxrate = min(maxrate, safe_limit)
    return maxrate


def _libx264_cpu_preset(width=None, height=None, fps=None):
    """Choose a less artifact-prone x264 preset for demanding 4K120 exports.

    The old ultrafast preset prioritizes speed over compression efficiency. At
    4K/120 with a fixed 300 Mbit/s ceiling, its weak compression can create
    visible blocking/ringing that is not present with the NVENC p5 path. Since
    this is an offline export (not a live capture), prefer better compression
    efficiency for this workload and allow the export to take longer.
    """
    try:
        width = int(width)
        height = int(height)
        fps = int(fps)
    except (TypeError, ValueError):
        return "ultrafast"
    if width >= 3840 and height >= 2160 and fps >= 120:
        return "fast"
    return "ultrafast"


def _video_encoder_arguments(
    encoder_info, bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS,
    width=None, height=None, fps=None, quality_mode=False,
):
    """Build fixed-bitrate or constrained-constant-quality encoder arguments.

    Random 1x1 images contain independent high-frequency pixels in every frame.
    Constrained quality mode retains a quality target but applies a VBV ceiling
    to prevent extreme multi-gigabit output. H.264 uses NVENC VBR-CQ or x264
    CRF+VBV; HEVC retains its existing VBR-CQ/CRF VBV strategy.
    """
    encoder = encoder_info["encoder"]
    codec_key = encoder_info.get("codec_key")
    if codec_key is None:
        codec_key = "h264" if encoder in ("h264_nvenc", "libx264") else "hevc"
    tag = "avc1" if codec_key == "h264" else "hvc1"
    format_args = ["-pix_fmt", "yuv420p", "-tag:v", tag]

    if quality_mode:
        qp = str(VIDEO_QUALITY_MODE_QP)
        if encoder == "h264_nvenc":
            gop_size = _h264_quality_mode_gop_frames(fps)
            if _h264_uses_strict_cbr_4k120(width, height, fps):
                # Strict CBR is used only for 4K120 1x1 H.264. The previous
                # VBR-CQ mode produced a measured 1,008 Mbit/s average even
                # though MediaInfo declared a 500 Mbit/s maximum. With -rc cbr
                # and b:v=maxrate=500M, the requested rate is unambiguous.
                bitrate = VIDEO_H264_4K120_CBR_BITRATE_KBPS
                return [
                    "-c:v", encoder, "-preset", "p5", "-tune", "hq",
                    "-rc", "cbr", "-b:v", f"{bitrate}k",
                    "-maxrate", f"{bitrate}k",
                    "-bufsize", f"{VIDEO_H264_4K120_CBR_BUFFER_KBPS}k",
                    "-g", str(gop_size), "-bf", "0", "-no-scenecut", "1",
                    "-strict_gop", "1", "-rc-lookahead", "0",
                    "-spatial-aq", "0", "-temporal-aq", "0", *format_args,
                ]
            maxrate = _h264_quality_mode_maxrate_kbps(width, height, fps)
            return [
                "-c:v", encoder, "-preset", "p5", "-tune", "hq",
                "-rc", "vbr", "-cq", qp,
                "-b:v", "0", "-maxrate", f"{maxrate}k",
                "-bufsize", f"{VIDEO_H264_QUALITY_MODE_VBV_BUFFER_KBPS}k",
                "-g", str(gop_size), "-bf", "0", "-no-scenecut", "1",
                "-strict_gop", "1", "-rc-lookahead", "0",
                "-spatial-aq", "0", "-temporal-aq", "0", *format_args,
            ]
        if encoder == "hevc_nvenc":
            # Intra-only VBR-CQ prevents frame-to-frame temporal decisions.
            # CQ remains the quality target; maxrate is the shared 500 Mbit/s
            # ceiling. A one-second VBV buffer limits large short-term bursts.
            maxrate = _hevc_quality_mode_maxrate_kbps(width, height, fps)
            return [
                "-c:v", encoder, "-preset", "p5", "-tune", "hq",
                "-rc", "vbr", "-cq", str(VIDEO_HEVC_QUALITY_MODE_CQ),
                "-b:v", "0", "-maxrate", f"{maxrate}k",
                "-bufsize", f"{maxrate}k",
                "-g", "0", "-bf", "0", "-rc-lookahead", "0",
                "-spatial-aq", "0", "-temporal-aq", "0", *format_args,
            ]
        if encoder == "libx264":
            preset = _libx264_cpu_preset(width, height, fps)
            maxrate = _h264_quality_mode_maxrate_kbps(width, height, fps)
            gop_size = _h264_quality_mode_gop_frames(fps)
            if _h264_uses_strict_cbr_4k120(width, height, fps):
                # CRF+VBV has no average-rate target and showed 545 Mbit/s in
                # MediaInfo. Switch 4K120 to real CBR with a one-second VBV,
                # disable MB-tree (the source has no useful temporal reuse),
                # and keep variance AQ to reduce frame-to-frame quality swings.
                bitrate = VIDEO_H264_4K120_CBR_BITRATE_KBPS
                x264_params = (
                    f"keyint={gop_size}:min-keyint={gop_size}:scenecut=0:"
                    "bframes=0:aq-mode=1:mbtree=0:vbv-init=0.5:"
                    "nal-hrd=cbr:force-cfr=1"
                )
                return [
                    "-c:v", "libx264", "-preset", preset, "-threads", "0",
                    "-b:v", f"{bitrate}k", "-minrate", f"{bitrate}k",
                    "-maxrate", f"{bitrate}k",
                    "-bufsize", f"{VIDEO_H264_4K120_CBR_BUFFER_KBPS}k",
                    "-g", str(gop_size), "-bf", "0",
                    "-x264-params", x264_params, *format_args,
                ]
            x264_params = (
                f"keyint={gop_size}:min-keyint={gop_size}:scenecut=0:"
                "bframes=0:aq-mode=1:vbv-init=0.9"
            )
            return [
                "-c:v", "libx264", "-preset", preset, "-threads", "0",
                "-crf", qp, "-maxrate", f"{maxrate}k",
                "-bufsize", f"{VIDEO_H264_QUALITY_MODE_VBV_BUFFER_KBPS}k",
                "-g", str(gop_size), "-bf", "0",
                "-x264-params", x264_params,
                *format_args,
            ]
        if encoder == "libx265":
            # CPU fallback mirrors the HEVC NVENC quality strategy: all-I
            # frames, no AQ/B-frames, CRF 20 and the same 500 Mbit/s ceiling.
            # Use a one-second VBV buffer with 50% initial fullness to limit
            # startup bursts on short, noise-heavy exports.
            maxrate = _hevc_quality_mode_maxrate_kbps(width, height, fps)
            params = (
                "log-level=error:pools=8:frame-threads=4:"
                "keyint=1:min-keyint=1:scenecut=0:bframes=0:aq-mode=0:"
                f"vbv-maxrate={maxrate}:vbv-bufsize={maxrate}:vbv-init=0.5"
            )
            return [
                "-c:v", "libx265", "-preset", "ultrafast", "-threads", "0",
                "-crf", str(VIDEO_HEVC_QUALITY_MODE_CQ), "-g", "1", "-bf", "0",
                "-x265-params", params, *format_args,
            ]
        raise ValueError(f"Unsupported video encoder: {encoder!r}")

    bitrate_kbps = int(bitrate_kbps)
    if bitrate_kbps <= 0:
        raise ValueError("Video bitrate must be a positive number of kbit/s.")
    # Tiny CPU HEVC outputs need a practical VBV ceiling to initialize reliably.
    # At normal image sizes the caller-selected fixed bitrate target is unchanged.
    if (
        encoder == "libx265" and width is not None and height is not None
        and fps is not None and int(width) * int(height) < 640 * 360
    ):
        safe_small_frame_limit = max(500, int(int(width) * int(height) * int(fps) / 1000))
        bitrate_kbps = min(bitrate_kbps, safe_small_frame_limit)
    common_rate = [
        "-b:v", f"{bitrate_kbps}k",
        "-maxrate", f"{bitrate_kbps}k",
        "-bufsize", f"{bitrate_kbps * 2}k",
        *format_args,
    ]
    if encoder in ("h264_nvenc", "hevc_nvenc"):
        return [
            "-c:v", encoder, "-preset", "p5", "-tune", "hq", "-rc", "vbr",
            *common_rate,
        ]
    if encoder == "libx264":
        # Use a more compression-efficient preset for offline 4K120 exports.
        # This reduces visible artifacts at the same bitrate; the trade-off is
        # increased CPU time, not lost output frames or a changed output FPS.
        preset = _libx264_cpu_preset(width, height, fps)
        return [
            "-c:v", "libx264", "-preset", preset, "-threads", "0",
            *common_rate,
        ]
    if encoder == "libx265":
        return [
            "-c:v", "libx265", "-preset", "ultrafast", "-threads", "0",
            "-x265-params", "log-level=error:pools=8:frame-threads=4",
            *common_rate,
        ]
    raise ValueError(f"Unsupported video encoder: {encoder!r}")


def _hevc_encoder_arguments(encoder_info, bitrate_kbps, width=None, height=None, fps=None):
    """Backward-compatible wrapper for HEVC encoder argument creation."""
    return _video_encoder_arguments(encoder_info, bitrate_kbps, width, height, fps)


def encode_random_h264_video(
    output_path,
    width,
    height,
    depth,
    duration_seconds=VIDEO_DEFAULT_SECONDS,
    fps=VIDEO_DEFAULT_FPS,
    bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS,
    pixel_size=1,
    progress_callback=None,
    bilinear=False,
    rotation_degrees=0,
    rotation_direction="Clockwise",
    compute_backend="CPU",
    video_codec=VIDEO_DEFAULT_CODEC,
    cancel_control=None,
    custom_palette=None,
    screen_effect="None",
    random_generator=DEFAULT_RANDOM_GENERATOR,
    random_seed=None,
    screen_shape="Default",
    random_pixel_width=False,
    random_pixel_height=False,
    black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT,
):
    """Create an H.264 or H.265 MP4 using PCG64DXSM for every random frame."""
    screen_shape = normalize_screen_shape(screen_shape)
    width, height, depth = int(width), int(height), int(depth)
    duration_seconds = int(duration_seconds)
    fps = int(fps)
    if not VIDEO_MIN_SECONDS <= duration_seconds <= VIDEO_MAX_SECONDS:
        raise ValueError("Video duration must be between 1 and 60 seconds.")
    if fps not in VIDEO_FPS_OPTIONS:
        raise ValueError("Frame rate must be 30, 60, or 120 fps.")
    bitrate_kbps = int(bitrate_kbps)
    if bitrate_kbps <= 0:
        raise ValueError("Video bitrate must be a positive value.")
    bitrate_kbps = _video_bitrate_for_resolution(width, height, bitrate_kbps)
    pixel_size = int(pixel_size)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    quality_mode = _random_video_uses_quality_mode(pixel_size, width, height)
    if not 1 <= depth <= 24:
        raise ValueError("Color depth must be between 1 and 24 bits.")
    black_pixel_percent = normalize_black_pixel_percentage(black_pixel_percent)
    validate_video_dimensions(width, height, video_codec)
    if not 0 <= float(rotation_degrees) <= VIDEO_MAX_ROTATION_DEGREES:
        raise ValueError("Rotation angle must be between 0 and 720 degrees.")
    if str(rotation_direction) not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")

    requested_backend = str(compute_backend).strip().capitalize()
    if requested_backend not in ("Automatic", "Cpu", "Gpu"):
        raise ValueError("Video renderer must be Automatic, CPU or GPU.")
    renderer = None
    selected_backend = "CPU"
    gpu_fallback_reason = None
    if requested_backend in ("Automatic", "Gpu"):
        try:
            renderer = get_opencl_renderer()
            renderer._ensure_video_kernels()
            selected_backend = "GPU"
        except Exception as exc:
            if requested_backend == "Gpu":
                raise RuntimeError(f"GPU video export was selected, but OpenCL is unavailable: {exc}") from exc
            gpu_fallback_reason = str(exc)

    total_frames = fps * duration_seconds
    gpu_pixel_expansion = (
        not bool(bilinear) and (
            pixel_size > 1 or bool(random_pixel_width) or bool(random_pixel_height)
            or black_pixel_percent > 0
        )
    )
    gpu_grayscale = bool(GRAYSCALE_MODE_ENABLED)
    if (selected_backend == "GPU" and float(rotation_degrees) <= 0.0
            and screen_shape == "Default" and not gpu_pixel_expansion
            and not gpu_grayscale):
        # PCG64DXSM source generation is CPU-based. Keep the truthful CPU path
        # when no GPU post-processing operation has been requested.
        selected_backend = "CPU"
        renderer = None
        gpu_fallback_reason = (
            "PCG64DXSM frame generation is CPU-based; no OpenCL pixel "
            "expansion, grayscale, masking, or rotation work was requested."
        )
    rng = create_random_generator(random_generator, random_seed)
    palette = (
        np.asarray(
            custom_palette if custom_palette is not None else make_random_palette(depth, rng=rng),
            dtype=np.uint8,
        ) if depth <= 8 else None
    )
    # PCG64DXSM generates each source frame on the CPU. OpenCL accelerates
    # progressive rotation of those frames on the GPU.
    if selected_backend == "GPU" or screen_shape != "Default":
        # GPU or masked paths process frames before piping them to FFmpeg.
        filter_text = _ffmpeg_video_output_filter()
    else:
        filter_text = build_ffmpeg_rotation_filter(
            rotation_degrees, rotation_direction, total_frames, fps,
            bilinear=False,
        )

    if cancel_control is not None:
        cancel_control.check()

    # Quality mode must be probed with its exact rate-control mode before export.
    encoder_info = select_video_encoder(
        video_codec, quality_mode=quality_mode,
        encoder_mode="CPU" if requested_backend == "Cpu" else "Automatic",
    )
    if not quality_mode:
        bitrate_kbps = _random_pixel_cpu_h264_bitrate_kbps(
            pixel_size, encoder_info, bitrate_kbps
        )
    ffmpeg_exe = encoder_info["ffmpeg"]
    command = [
        ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{width}x{height}", "-framerate", str(fps),
        "-i", "pipe:0", "-an",
        "-filter_threads", str(_ffmpeg_thread_count()), "-vf", filter_text,
        "-frames:v", str(total_frames),
        *_video_encoder_arguments(
            encoder_info, bitrate_kbps, width, height, fps, quality_mode=quality_mode
        ),
        "-r", str(fps), "-movflags", "+faststart", output_path,
    ]
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE, bufsize=0, text=False,
        **hidden_subprocess_options(),
    )
    if cancel_control is not None:
        cancel_control.attach_process(process)
    try:
        if selected_backend == "GPU":
            batch_size = _opencl_video_batch_size(width, height)
            for first_frame in range(0, total_frames, batch_size):
                if cancel_control is not None:
                    cancel_control.check()
                batch_count = min(batch_size, total_frames - first_frame)
                if gpu_pixel_expansion and hasattr(renderer, "expand_rgb_grid_batch"):
                    grids = []
                    width_maps = [] if random_pixel_width else None
                    height_maps = [] if random_pixel_height else None
                    for _ in range(batch_count):
                        grid = generate_pixel_grid(
                            width, height, depth, pixel_size=pixel_size,
                            rng=rng, palette=palette,
                            black_pixel_percent=black_pixel_percent,
                        )
                        grids.append(grid)
                        if random_pixel_width:
                            width_maps.append(sample_pixel_length_choices(
                                rng, grid.shape[:2], _PIXEL_WIDTH_PROBABILITIES
                            ))
                        if random_pixel_height:
                            height_maps.append(sample_pixel_length_choices(
                                rng, grid.shape[:2], _PIXEL_HEIGHT_PROBABILITIES
                            ))
                    expansion_options = {
                        "width_choices": (np.stack(width_maps, axis=0)
                                          if width_maps is not None else None),
                    }
                    if height_maps is not None:
                        expansion_options["height_choices"] = np.stack(height_maps, axis=0)
                    frames = renderer.expand_rgb_grid_batch(
                        np.stack(grids, axis=0), width, height,
                        pixel_size=pixel_size, **expansion_options,
                    )
                else:
                    frames = np.stack([
                        _generate_pixelated_frame_with_width_mode(
                            width, height, depth, pixel_size=pixel_size,
                            rng=rng, palette=palette, bilinear=bilinear,
                            random_pixel_width=random_pixel_width,
                            random_pixel_height=random_pixel_height,
                            black_pixel_percent=black_pixel_percent,
                        )
                        for _ in range(batch_count)
                    ], axis=0)
                if hasattr(renderer, "rotate_rgb_batch") and (
                        rotation_degrees > 0 or screen_shape != "Default"):
                    if rotation_degrees > 0 or screen_shape != "Default":
                        # The OpenCL rotation kernel samples the source mask and
                        # image together, so the silhouette rotates synchronously.
                        frames = renderer.rotate_rgb_batch(
                            frames, first_frame, total_frames,
                            float(rotation_degrees), rotation_direction,
                            screen_shape=screen_shape,
                            rotation_safe=rotation_degrees > 0,
                        )
                elif screen_shape != "Default":
                    # Compatibility fallback for renderer adapters without the
                    # masked OpenCL kernel: mask first, then rotate the pair.
                    frames = apply_screen_shape_to_rgb_batch(
                        frames, screen_shape, rotation_safe=rotation_degrees > 0
                    )
                    if rotation_degrees > 0:
                        frames = np.stack([
                            np.asarray(rotate_video_frame(
                                Image.fromarray(frame, mode="RGB"),
                                first_frame + offset, total_frames,
                                rotation_degrees, rotation_direction,
                            ), dtype=np.uint8)
                            for offset, frame in enumerate(frames)
                        ], axis=0)
                elif black_pixel_percent == 0 and hasattr(renderer, "render_random_video_batch"):
                    # Backward-compatible path for older/fake OpenCL renderer
                    # objects that provide generation but not batch rotation.
                    legacy_seed = int(rng.integers(0, 2**32, dtype=np.uint32))
                    frames = renderer.render_random_video_batch(
                        width, height, depth, pixel_size, bool(bilinear), palette,
                        legacy_seed, first_frame, total_frames,
                        float(rotation_degrees), rotation_direction, batch_count,
                    )
                elif rotation_degrees > 0:
                    # Preserve rotation for limited renderer adapters.
                    frames = np.stack([
                        np.asarray(
                            rotate_video_frame(
                                Image.fromarray(frame, mode="RGB"), first_frame + offset,
                                total_frames, rotation_degrees, rotation_direction,
                            ), dtype=np.uint8,
                        )
                        for offset, frame in enumerate(frames)
                    ], axis=0)
                if cancel_control is not None:
                    cancel_control.check()
                if screen_effect != "None" or GRAYSCALE_MODE_ENABLED:
                    frames = apply_screen_effect_to_rgb_batch(frames, screen_effect)
                _write_all_to_pipe(process.stdin, np.ascontiguousarray(frames).tobytes())
                if progress_callback:
                    progress_callback(first_frame + batch_count)
        else:
            if screen_shape != "Default":
                # Apply the cached silhouette to the source first. Rotating this
                # already-masked frame makes the image and mask move together.
                batch_size = _opencl_video_batch_size(width, height)
                for first_frame in range(0, total_frames, batch_size):
                    if cancel_control is not None:
                        cancel_control.check()
                    batch_count = min(batch_size, total_frames - first_frame)
                    frames = np.stack([
                        _generate_pixelated_frame_with_width_mode(
                            width, height, depth, pixel_size=pixel_size,
                            rng=rng, palette=palette, bilinear=bilinear,
                            random_pixel_width=random_pixel_width,
                            random_pixel_height=random_pixel_height,
                            black_pixel_percent=black_pixel_percent,
                        )
                        for _ in range(batch_count)
                    ], axis=0)
                    frames = apply_screen_shape_to_rgb_batch(
                        frames, screen_shape, rotation_safe=rotation_degrees > 0
                    )
                    if rotation_degrees > 0:
                        frames = np.stack([
                            np.asarray(
                                rotate_video_frame(
                                    Image.fromarray(frame, mode="RGB"),
                                    first_frame + offset, total_frames,
                                    rotation_degrees, rotation_direction,
                                ), dtype=np.uint8,
                            )
                            for offset, frame in enumerate(frames)
                        ], axis=0)
                    if screen_effect != "None" or GRAYSCALE_MODE_ENABLED:
                        frames = apply_screen_effect_to_rgb_batch(frames, screen_effect)
                    if cancel_control is not None:
                        cancel_control.check()
                    _write_all_to_pipe(process.stdin, np.ascontiguousarray(frames).tobytes())
                    if progress_callback:
                        progress_callback(first_frame + batch_count)
            elif screen_effect in CRT_SCREEN_EFFECTS:
                # Random pixels are still generated on CPU with PCG64DXSM. Group
                # the CRT post-process into small batches for efficient OpenCL use.
                batch_size = _opencl_video_batch_size(width, height)
                for first_frame in range(0, total_frames, batch_size):
                    if cancel_control is not None:
                        cancel_control.check()
                    batch_count = min(batch_size, total_frames - first_frame)
                    frames = np.stack([
                        _generate_pixelated_frame_with_width_mode(
                            width, height, depth, pixel_size=pixel_size,
                            rng=rng, palette=palette, bilinear=bilinear,
                            random_pixel_width=random_pixel_width,
                            random_pixel_height=random_pixel_height,
                            black_pixel_percent=black_pixel_percent,
                        )
                        for _ in range(batch_count)
                    ], axis=0)
                    frames = apply_screen_effect_to_rgb_batch(frames, screen_effect)
                    if cancel_control is not None:
                        cancel_control.check()
                    _write_all_to_pipe(process.stdin, np.ascontiguousarray(frames).tobytes())
                    if progress_callback:
                        progress_callback(first_frame + batch_count)
            elif gpu_pixel_expansion and selected_backend == "GPU" and hasattr(renderer, "expand_rgb_grid_batch"):
                batch_size = _opencl_video_batch_size(width, height)
                for first_frame in range(0, total_frames, batch_size):
                    if cancel_control is not None:
                        cancel_control.check()
                    batch_count = min(batch_size, total_frames - first_frame)
                    grids = []
                    width_maps = [] if random_pixel_width else None
                    height_maps = [] if random_pixel_height else None
                    for _ in range(batch_count):
                        grid = generate_pixel_grid(
                            width, height, depth, pixel_size=pixel_size,
                            rng=rng, palette=palette,
                        )
                        grids.append(grid)
                        if random_pixel_width:
                            width_maps.append(rng.integers(
                                1, 5, size=grid.shape[:2], dtype=np.uint8
                            ))
                        if random_pixel_height:
                            height_maps.append(rng.integers(
                                1, 5, size=grid.shape[:2], dtype=np.uint8
                            ))
                    expansion_options = {
                        "width_choices": (np.stack(width_maps, axis=0)
                                          if width_maps is not None else None),
                    }
                    if height_maps is not None:
                        expansion_options["height_choices"] = np.stack(height_maps, axis=0)
                    frames = renderer.expand_rgb_grid_batch(
                        np.stack(grids, axis=0), width, height,
                        pixel_size=pixel_size, **expansion_options,
                    )
                    if screen_effect != "None" or GRAYSCALE_MODE_ENABLED:
                        frames = apply_screen_effect_to_rgb_batch(frames, screen_effect)
                    _write_all_to_pipe(process.stdin, np.ascontiguousarray(frames).tobytes())
                    if progress_callback:
                        progress_callback(first_frame + batch_count)
            else:
                for frame_number in range(1, total_frames + 1):
                    if cancel_control is not None:
                        cancel_control.check()
                    frame = _generate_pixelated_frame_with_width_mode(
                        width, height, depth, pixel_size=pixel_size,
                        rng=rng, palette=palette, bilinear=bilinear,
                        random_pixel_width=random_pixel_width,
                        random_pixel_height=random_pixel_height,
                        black_pixel_percent=black_pixel_percent,
                    )
                    if screen_effect != "None" or GRAYSCALE_MODE_ENABLED:
                        frame = apply_screen_effect_to_rgb_array(frame, screen_effect)
                    frame_bytes = np.ascontiguousarray(frame).tobytes()
                    if cancel_control is not None:
                        cancel_control.check()
                    _write_all_to_pipe(process.stdin, frame_bytes)
                    if progress_callback and (
                        frame_number % 5 == 0 or frame_number == total_frames
                    ):
                        progress_callback(frame_number)

        process.stdin.close()
        error_text = process.stderr.read().decode("utf-8", errors="replace")
        process.stderr.close()
        return_code = process.wait()
        if return_code != 0:
            raise RuntimeError(
                "FFmpeg failed to encode the video."
                + (f"\n\nFFmpeg details:\n{error_text}" if error_text else "")
            )
        if cancel_control is not None:
            cancel_control.check()
            cancel_control.detach_process(process)
        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("FFmpeg finished, but no MP4 file was created.")
        return {
            "frames": total_frames, "backend": selected_backend,
            "device": opencl_device_label(renderer.device) if renderer else None,
            "fallback_reason": gpu_fallback_reason,
            "frame_generation_backend": "CPU (PCG64DXSM)",
            "pixel_processing_backend": (
                "OpenCL GPU" if selected_backend == "GPU" and gpu_pixel_expansion
                else "OpenCL GPU" if selected_backend == "GPU" and gpu_grayscale
                else "OpenCL GPU" if selected_backend == "GPU" and rotation_degrees > 0
                else "CPU"
            ),
            "encoder": encoder_info["encoder"],
            "encoder_label": encoder_info["label"],
            "encoder_fallback_reason": encoder_info["fallback_reason"],
            "codec": encoder_info["codec"],
            "quality_mode": quality_mode,
            "rate_control": (
                (
                    f"NVENC CBR {VIDEO_H264_4K120_CBR_BITRATE_KBPS / 1000:g} Mbit/s, long GOP"
                    if encoder_info["encoder"] == "h264_nvenc" and _h264_uses_strict_cbr_4k120(width, height, fps) else
                    f"NVENC VBR-CQ {VIDEO_QUALITY_MODE_QP}, max {_h264_quality_mode_maxrate_kbps(width, height, fps) / 1000:g} Mbit/s, long GOP"
                    if encoder_info["encoder"] == "h264_nvenc" else
                    f"NVENC VBR-CQ {VIDEO_HEVC_QUALITY_MODE_CQ}, max {_hevc_quality_mode_maxrate_kbps(width, height, fps) / 1000:g} Mbit/s (intra-only)"
                    if encoder_info["encoder"] == "hevc_nvenc" else
                    f"CPU CBR {VIDEO_H264_4K120_CBR_BITRATE_KBPS / 1000:g} Mbit/s, long GOP"
                    if encoder_info["encoder"] == "libx264" and _h264_uses_strict_cbr_4k120(width, height, fps) else
                    f"CPU CRF {VIDEO_QUALITY_MODE_QP}, max {_h264_quality_mode_maxrate_kbps(width, height, fps) / 1000:g} Mbit/s, long GOP"
                    if encoder_info["encoder"] == "libx264" else
                    f"CPU CRF {VIDEO_HEVC_QUALITY_MODE_CQ}, max {_hevc_quality_mode_maxrate_kbps(width, height, fps) / 1000:g} Mbit/s (intra-only)"
                    if encoder_info["encoder"] == "libx265" else
                    "Constrained constant-quality mode"
                ) if quality_mode else
                f"Fixed target {bitrate_kbps // 1000} Mbit/s"
            ),
        }
    except Exception as exc:
        # FFmpeg may reject an encoder/rate-control combination and exit before
        # the frame writer finishes. Preserve stderr so the user sees the real
        # cause instead of the unhelpful Windows [Errno 32] Broken pipe message.
        broken_pipe = isinstance(exc, BrokenPipeError) or (
            isinstance(exc, OSError) and getattr(exc, "errno", None) == 32
        )
        ffmpeg_return_code = process.poll()
        ffmpeg_error_text = ""
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        except Exception:
            pass
        if broken_pipe:
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            ffmpeg_return_code = process.poll()
            try:
                if process.stderr and not process.stderr.closed:
                    ffmpeg_error_text = process.stderr.read().decode(
                        "utf-8", errors="replace"
                    ).strip()
            except Exception:
                pass
        for stream_name in ("stdout", "stderr"):
            stream = getattr(process, stream_name, None)
            try:
                if stream and not stream.closed:
                    stream.close()
            except Exception:
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        _remove_incomplete_video_file(output_path)
        if cancel_control is not None:
            cancel_control.detach_process(process)
            if cancel_control.cancelled:
                raise VideoExportCancelled("Video export cancelled. Incomplete output removed.") from exc
        if broken_pipe:
            detail = ffmpeg_error_text or "FFmpeg exited without returning diagnostic text."
            raise RuntimeError(
                "FFmpeg stopped accepting video frames before export completed "
                f"(exit code {ffmpeg_return_code}).\n\nFFmpeg details:\n{detail}"
            ) from exc
        raise



def progressive_rotation_angle(frame_index, total_frames, rotation_degrees, direction):
    """Return the per-frame angle for a smooth 0-to-target video rotation."""
    total_frames = int(total_frames)
    frame_index = int(frame_index)
    rotation_degrees = float(rotation_degrees)
    direction = str(direction)
    if total_frames < 1:
        raise ValueError("A video must contain at least one frame.")
    if not 0.0 <= rotation_degrees <= VIDEO_MAX_ROTATION_DEGREES:
        raise ValueError("Rotation angle must be between 0 and 720 degrees.")
    if direction not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")
    progress = frame_index / max(1, total_frames - 1)
    sign = -1.0 if direction == "Clockwise" else 1.0
    # Pillow uses positive angles for counterclockwise rotation.
    return sign * rotation_degrees * min(1.0, max(0.0, progress))


def rotate_video_frame(image, frame_index, total_frames, rotation_degrees=0, direction="Clockwise"):
    """Rotate a frame smoothly around its center without changing output size."""
    angle = progressive_rotation_angle(
        frame_index, total_frames, rotation_degrees, direction
    )
    if abs(angle) < 1e-12:
        return image
    return image.rotate(
        angle,
        resample=Image.Resampling.BICUBIC,
        expand=False,
        fillcolor=(0, 0, 0),
    )



def build_ffmpeg_rotation_filter(
    rotation_degrees, direction, total_frames, fps, bilinear=True
):
    """Build a progressive FFmpeg rotation filter for the full video stream.

    Bilinear interpolation is the smooth default for fractal imagery. Random
    pixel exports pass bilinear=False to preserve crisp source colors.
    """
    rotation_degrees = float(rotation_degrees)
    direction = str(direction)
    total_frames = int(total_frames)
    fps = int(fps)
    if not 0.0 <= rotation_degrees <= VIDEO_MAX_ROTATION_DEGREES:
        raise ValueError("Rotation angle must be between 0 and 720 degrees.")
    if direction not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")
    if total_frames < 1 or fps < 1:
        raise ValueError("Frame count and frame rate must be positive.")

    filters = []
    if rotation_degrees > 0.0 and total_frames > 1:
        # FFmpeg's rotate filter uses image coordinates (positive Y points down),
        # so a positive angle is visually clockwise. This is the opposite sign
        # convention from Pillow's Image.rotate(), used by rotate_video_frame().
        sign = 1.0 if direction == "Clockwise" else -1.0
        final_radians = math.radians(rotation_degrees) * sign
        # FFmpeg's t is seconds; scale it so the final frame reaches the exact
        # selected angle (frame index / (total_frames - 1)).
        angle_expr = f"({final_radians:.15g})*t*{fps}/{total_frames - 1}"
        filters.append(
            "rotate=angle='" + angle_expr + "':ow=iw:oh=ih:"
            "fillcolor=black:bilinear=" + ("1" if bilinear else "0")
        )
    filters.extend((
        "pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "format=yuv420p",
    ))
    return ",".join(filters)


def _ffmpeg_thread_count():
    """Return the logical CPU count for FFmpeg's threaded filters/encoder."""
    return max(1, int(os.cpu_count() or 1))

def encode_rotating_image_h264_video(
    output_path,
    source_image,
    duration_seconds=VIDEO_DEFAULT_SECONDS,
    fps=VIDEO_DEFAULT_FPS,
    bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS,
    rotation_degrees=0,
    rotation_direction="Clockwise",
    progress_callback=None,
    compute_backend="CPU",
    video_codec=VIDEO_DEFAULT_CODEC,
    cancel_control=None,
):
    """Export a still image as a rotating H.264 or H.265 MP4."""
    duration_seconds, fps = int(duration_seconds), int(fps)
    if not VIDEO_MIN_SECONDS <= duration_seconds <= VIDEO_MAX_SECONDS:
        raise ValueError("Video duration must be between 1 and 60 seconds.")
    if fps not in VIDEO_FPS_OPTIONS:
        raise ValueError("Frame rate must be 30, 60 or 120 FPS.")
    if not 0 <= float(rotation_degrees) <= VIDEO_MAX_ROTATION_DEGREES:
        raise ValueError("Rotation angle must be between 0 and 720 degrees.")
    if str(rotation_direction) not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")
    image = source_image.convert("RGB")
    width, height = image.size
    validate_video_dimensions(width, height, video_codec)
    bitrate_kbps = _video_bitrate_for_resolution(width, height, bitrate_kbps)

    requested_backend = str(compute_backend).strip().capitalize()
    if requested_backend not in ("Automatic", "Cpu", "Gpu"):
        raise ValueError("Video renderer must be Automatic, CPU or GPU.")
    renderer = None
    selected_backend = "CPU"
    gpu_fallback_reason = None
    if requested_backend in ("Automatic", "Gpu"):
        try:
            renderer = get_opencl_renderer()
            renderer._ensure_video_kernels()
            selected_backend = "GPU"
        except Exception as exc:
            if requested_backend == "Gpu":
                raise RuntimeError(f"GPU rotation was selected, but OpenCL is unavailable: {exc}") from exc
            gpu_fallback_reason = str(exc)

    total_frames = duration_seconds * fps
    if cancel_control is not None:
        cancel_control.check()
    encoder_info = select_video_encoder(
        video_codec,
        encoder_mode="CPU" if requested_backend == "Cpu" else "Automatic",
    )
    if selected_backend == "CPU":
        result = _encode_rotating_still_with_ffmpeg(
            output_path, image, duration_seconds, fps, bitrate_kbps,
            rotation_degrees, rotation_direction, progress_callback,
            encoder_info=encoder_info, video_codec=video_codec,
            cancel_control=cancel_control,
        )
        result["fallback_reason"] = gpu_fallback_reason
        result["encoder_fallback_reason"] = encoder_info["fallback_reason"]
        return result

    ffmpeg_exe = encoder_info["ffmpeg"]
    command = [
        ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{width}x{height}", "-framerate", str(fps),
        "-i", "pipe:0", "-an", "-filter_threads", str(_ffmpeg_thread_count()),
        "-vf", _ffmpeg_video_output_filter(), "-frames:v", str(total_frames),
        *_video_encoder_arguments(encoder_info, bitrate_kbps, width, height, fps),
        "-r", str(fps), "-movflags", "+faststart", output_path,
    ]
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE, bufsize=0, **hidden_subprocess_options(),
    )
    if cancel_control is not None:
        cancel_control.attach_process(process)
    try:
        source = np.asarray(image, dtype=np.uint8)
        batch_size = _opencl_video_batch_size(width, height)
        for first_frame in range(0, total_frames, batch_size):
            if cancel_control is not None:
                cancel_control.check()
            batch_count = min(batch_size, total_frames - first_frame)
            batch = np.repeat(source[np.newaxis, ...], batch_count, axis=0)
            rotated = renderer.rotate_rgb_batch(
                batch, first_frame, total_frames,
                float(rotation_degrees), rotation_direction,
            )
            if cancel_control is not None:
                cancel_control.check()
            _write_all_to_pipe(process.stdin, rotated.tobytes())
            if progress_callback:
                progress_callback(first_frame + batch_count)
        process.stdin.close()
        error_text = process.stderr.read().decode("utf-8", errors="replace")
        process.stderr.close()
        return_code = process.wait()
        if return_code != 0:
            raise RuntimeError("FFmpeg failed to encode the video." + (f"\n\nFFmpeg details:\n{error_text}" if error_text else ""))
        if cancel_control is not None:
            cancel_control.check()
            cancel_control.detach_process(process)
        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("FFmpeg finished, but no MP4 file was created.")
        if progress_callback:
            progress_callback(total_frames)
        return {
            "frames": total_frames, "width": width, "height": height,
            "backend": selected_backend, "device": opencl_device_label(renderer.device),
            "encoder": encoder_info["encoder"], "encoder_label": encoder_info["label"],
            "encoder_fallback_reason": encoder_info["fallback_reason"],
            "codec": encoder_info["codec"],
        }
    except Exception:
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        except Exception:
            pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        _remove_incomplete_video_file(output_path)
        if cancel_control is not None:
            cancel_control.detach_process(process)
            if cancel_control.cancelled:
                raise VideoExportCancelled("Video export cancelled. Incomplete output removed.")
        raise


def _encode_rotating_still_with_ffmpeg(
    output_path, image, duration_seconds, fps, bitrate_kbps,
    rotation_degrees, rotation_direction, progress_callback=None,
    encoder_info=None, video_codec=VIDEO_DEFAULT_CODEC, cancel_control=None,
):
    """Loop a still RGB image inside FFmpeg, rotate it and encode the chosen codec."""
    width, height = image.size
    bitrate_kbps = _video_bitrate_for_resolution(width, height, bitrate_kbps)
    total_frames = int(duration_seconds) * int(fps)
    if cancel_control is not None:
        cancel_control.check()
    encoder_info = encoder_info or select_video_encoder(video_codec)
    ffmpeg_exe = encoder_info["ffmpeg"]
    video_filter = build_ffmpeg_rotation_filter(
        rotation_degrees, rotation_direction, total_frames, fps
    )
    with tempfile.TemporaryDirectory(prefix="pixel_generator_hevc_") as temp_dir:
        still_path = os.path.join(temp_dir, "source_frame.png")
        image.save(still_path, format="PNG", optimize=False)
        command = [
            ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
            "-filter_threads", str(_ffmpeg_thread_count()),
            "-loop", "1", "-framerate", str(fps), "-i", still_path,
            "-an", "-vf", video_filter, "-frames:v", str(total_frames),
            *_video_encoder_arguments(encoder_info, bitrate_kbps, width, height, fps),
            "-r", str(fps), "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", output_path,
        ]
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1,
            **hidden_subprocess_options(),
        )
        if cancel_control is not None:
            cancel_control.attach_process(process)
        try:
            for line in process.stdout:
                key, separator, value = line.strip().partition("=")
                if separator and key == "frame" and progress_callback:
                    try:
                        progress_callback(min(total_frames, int(value)))
                    except ValueError:
                        pass
            error_text = process.stderr.read()
            process.stdout.close()
            process.stderr.close()
            return_code = process.wait()
            if cancel_control is not None:
                cancel_control.check()
                cancel_control.detach_process(process)
            if return_code != 0:
                raise RuntimeError("FFmpeg failed to encode the video." + (f"\n\nFFmpeg details:\n{error_text}" if error_text else ""))
            if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
                raise RuntimeError("FFmpeg finished, but no MP4 file was created.")
            if progress_callback:
                progress_callback(total_frames)
            return {
                "frames": total_frames, "width": width, "height": height,
                "backend": "CPU", "encoder": encoder_info["encoder"],
                "encoder_label": encoder_info["label"],
                "encoder_fallback_reason": encoder_info["fallback_reason"],
                "codec": encoder_info["codec"],
            }
        except Exception:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            _remove_incomplete_video_file(output_path)
            if cancel_control is not None:
                cancel_control.detach_process(process)
                if cancel_control.cancelled:
                    raise VideoExportCancelled("Video export cancelled. Incomplete output cleanup attempted.")
            raise


def resolve_fractal_render_backend(width, height, fractal_type, rendering_mode):
    """Resolve one backend once for long-running batch/animation jobs."""
    mode = str(rendering_mode)
    if mode == "Automatic":
        info = auto_select_fractal_backend(width, height, fractal_type)
        return info["backend"], info.get("renderer"), info
    if mode == "GPU":
        renderer = get_opencl_renderer()
        return "GPU", renderer, {
            "backend": "GPU", "renderer": renderer, "device": renderer.device,
            "cpu_threads": None, "reason": "GPU rendering selected manually.",
        }
    if mode == "CPU":
        thread_info = auto_optimize_numba_threads()
        return "CPU", None, {
            "backend": "CPU", "renderer": None, "device": None,
            "cpu_threads": int(thread_info["selected_threads"]),
            "thread_info": thread_info, "reason": "CPU rendering selected manually.",
        }
    raise ValueError(f"Unsupported rendering mode: {mode!r}")


def encode_fractal_zoom_animation(
    output_path,
    width,
    height,
    depth,
    fractal_type,
    start_view_state,
    duration_seconds=ANIMATION_DEFAULT_SECONDS,
    fps=ANIMATION_DEFAULT_FPS,
    zoom_factor=25.0,
    target_x=0.5,
    target_y=0.5,
    pixel_size=1,
    bilinear=False,
    rendering_mode=DEFAULT_RENDERING_MODE,
    progress_callback=None,
    bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS,
    rotation_degrees=0,
    rotation_direction="Clockwise",
    video_codec=VIDEO_DEFAULT_CODEC,
    cancel_control=None,
    screen_effect="None",
    screen_shape="Default",
):
    """Render an H.264 or H.265 zoom journey through the current fractal viewport."""
    screen_shape = normalize_screen_shape(screen_shape)
    width, height, depth = int(width), int(height), int(depth)
    duration_seconds, fps = int(duration_seconds), int(fps)
    bitrate_kbps = _video_bitrate_for_resolution(width, height, bitrate_kbps)
    if not VIDEO_MIN_SECONDS <= duration_seconds <= VIDEO_MAX_SECONDS:
        raise ValueError("Animation duration must be between 1 and 60 seconds.")
    if fps not in VIDEO_FPS_OPTIONS:
        raise ValueError("Animation frame rate must be 30, 60 or 120 FPS.")
    validate_video_dimensions(width, height, video_codec)
    if not isinstance(start_view_state, dict):
        raise ValueError("Generate or load a fractal before creating an animation.")
    animation_zoom_factor = normalize_animation_zoom_factor(zoom_factor)
    if not 1 <= int(pixel_size) <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    if not 0 <= float(rotation_degrees) <= VIDEO_MAX_ROTATION_DEGREES:
        raise ValueError("Rotation angle must be between 0 and 720 degrees.")
    if str(rotation_direction) not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")
    if cancel_control is not None:
        cancel_control.check()

    backend, renderer, render_info = resolve_fractal_render_backend(
        width, height, fractal_type, rendering_mode
    )
    if backend == "GPU":
        try:
            renderer._ensure_video_kernels()
        except Exception:
            if str(rendering_mode) != "Automatic":
                raise
            backend, renderer, render_info = resolve_fractal_render_backend(
                width, height, fractal_type, "CPU"
            )
    start_state = dict(start_view_state)
    end_state = zoom_fractal_view(
        start_state, float(target_x), float(target_y), animation_zoom_factor, width, height
    )
    total_frames = duration_seconds * fps
    if cancel_control is not None:
        cancel_control.check()
    encoder_info = select_video_encoder(
        video_codec,
        encoder_mode="CPU" if str(rendering_mode).strip().capitalize() == "Cpu" else "Automatic",
    )
    ffmpeg_exe = encoder_info["ffmpeg"]

    gpu_rotation = backend == "GPU"
    cpu_shape_rotation = screen_shape != "Default" and not gpu_rotation and rotation_degrees > 0
    video_filter = (
        _ffmpeg_video_output_filter() if gpu_rotation or screen_shape != "Default" else
        build_ffmpeg_rotation_filter(rotation_degrees, rotation_direction, total_frames, fps)
    )
    command = [
        ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error",
        "-filter_threads", str(_ffmpeg_thread_count()),
        "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{width}x{height}", "-framerate", str(fps),
        "-i", "pipe:0", "-an", "-vf", video_filter,
        "-frames:v", str(total_frames),
        *_video_encoder_arguments(encoder_info, bitrate_kbps, width, height, fps),
        "-r", str(fps), "-movflags", "+faststart", output_path,
    ]
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE, bufsize=0, **hidden_subprocess_options(),
    )
    if cancel_control is not None:
        cancel_control.attach_process(process)
    try:
        for frame_number in range(total_frames):
            if cancel_control is not None:
                cancel_control.check()
            progress = frame_number / max(1, total_frames - 1)
            frame_state = interpolate_fractal_view_states(start_state, end_state, progress)
            image, _count = generate_fractal_image(
                width, height, depth, fractal_type=fractal_type,
                compute_backend=backend, opencl_renderer=renderer,
                view_state=frame_state,
            )
            frame = pixelate_image(image, pixel_size, bilinear=bilinear).convert("RGB")
            frame = apply_screen_effect(frame, screen_effect)
            if gpu_rotation:
                rotated = renderer.rotate_rgb_batch(
                    np.asarray(frame, dtype=np.uint8)[np.newaxis, ...],
                    frame_number, total_frames, rotation_degrees, rotation_direction,
                    screen_shape=screen_shape,
                    rotation_safe=rotation_degrees > 0,
                )[0]
                if cancel_control is not None:
                    cancel_control.check()
                _write_all_to_pipe(process.stdin, rotated.tobytes())
            else:
                # Mask the source frame first; the subsequent rotation moves
                # both the picture and its screen silhouette synchronously.
                if screen_shape != "Default":
                    frame = apply_screen_shape(
                        frame, screen_shape, rotation_safe=rotation_degrees > 0
                    )
                if cpu_shape_rotation:
                    frame = rotate_video_frame(
                        frame, frame_number, total_frames,
                        rotation_degrees, rotation_direction,
                    )
                if cancel_control is not None:
                    cancel_control.check()
                _write_all_to_pipe(process.stdin, frame.tobytes())
            if progress_callback and ((frame_number + 1) % 2 == 0 or frame_number + 1 == total_frames):
                progress_callback(frame_number + 1)
        process.stdin.close()
        error_text = process.stderr.read().decode("utf-8", errors="replace")
        process.stderr.close()
        return_code = process.wait()
        if return_code != 0:
            raise RuntimeError("FFmpeg failed to encode the fractal animation." + (f"\n\nFFmpeg details:\n{error_text}" if error_text else ""))
        if cancel_control is not None:
            cancel_control.check()
            cancel_control.detach_process(process)
        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("FFmpeg finished, but no animation MP4 was created.")
        return {
            "backend": backend, "device": render_info.get("device"),
            "frames": total_frames, "encoder": encoder_info["encoder"],
            "encoder_label": encoder_info["label"],
            "encoder_fallback_reason": encoder_info["fallback_reason"],
            "codec": encoder_info["codec"],
        }
    except Exception:
        try:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
        except Exception:
            pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        _remove_incomplete_video_file(output_path)
        if cancel_control is not None:
            cancel_control.detach_process(process)
            if cancel_control.cancelled:
                raise VideoExportCancelled("Fractal animation cancelled. Incomplete output removed.")
        raise

def format_gif_resolution(resolution):
    """Format a GIF resolution tuple for the selector and status text."""
    width, height = normalize_gif_resolution(resolution)
    return f"{width}×{height}"


def normalize_gif_resolution(resolution):
    """Validate and return one of the 13 supported GIF resolution presets."""
    try:
        if isinstance(resolution, str):
            parts = resolution.lower().replace("×", "x").split("x")
            if len(parts) != 2:
                raise ValueError
            width, height = (int(part.strip()) for part in parts)
        else:
            width, height = (int(value) for value in resolution)
    except (TypeError, ValueError):
        raise ValueError("Select one of the supported GIF resolutions.") from None

    selected = (width, height)
    if selected not in GIF_RESOLUTION_OPTIONS:
        available = ", ".join(
            f"{w}×{h}" for w, h in GIF_RESOLUTION_OPTIONS
        )
        raise ValueError(f"Unsupported GIF resolution. Choose one of: {available}.")
    return selected


def normalize_gif_fps(fps):
    """Validate a supported GIF frame rate (25 or 50 FPS)."""
    try:
        selected = int(fps)
    except (TypeError, ValueError):
        raise ValueError("GIF frame rate must be 25 or 50 FPS.") from None
    if selected not in GIF_FPS_OPTIONS or str(fps).strip() != str(selected):
        raise ValueError("GIF frame rate must be 25 or 50 FPS.")
    return selected


def gif_frame_durations_ms(frame_count, total_duration_ms):
    """Return centisecond-compatible delays totaling the requested duration.

    GIF stores frame delays in 10 ms units. The supported 25-FPS and 50-FPS
    options map exactly to 40-ms and 20-ms frame delays.
    """
    frame_count = int(frame_count)
    total_duration_ms = int(total_duration_ms)
    if frame_count <= 0 or total_duration_ms <= 0 or total_duration_ms % 10:
        raise ValueError(
            "GIF frame count and duration must be positive; duration must use 10 ms units."
        )

    total_centiseconds = total_duration_ms // 10
    base_ticks, extra_ticks = divmod(total_centiseconds, frame_count)
    if base_ticks < 1:
        raise ValueError("GIF frame delay must be at least 10 ms.")

    durations = []
    accumulator = 0
    for _ in range(frame_count):
        ticks = base_ticks
        accumulator += extra_ticks
        if accumulator >= frame_count:
            ticks += 1
            accumulator -= frame_count
        durations.append(ticks * 10)
    return durations


def _write_gif_frames_preserving_duplicates(output_path, frames, durations_ms):
    """Write every GIF frame, even when adjacent frames look identical.

    Pillow's high-level ``save_all`` writer coalesces consecutive identical
    frames by adding their delays together. That optimization is normally
    harmless, but tiny canvases and large pixel blocks can produce many
    repeated frames; our exporter validates the selected GIF frame count. Writing
    full-canvas frames directly through Pillow's GIF frame encoder preserves
    the requested frame count and keeps the rendered animation unchanged.

    All frames must be palette-indexed with the same global palette.
    """
    if not frames or len(frames) != len(durations_ms):
        raise ValueError("GIF frames and frame durations must have matching, non-zero lengths.")

    first = frames[0]
    if first.mode != "P":
        raise ValueError("GIF frames must use indexed-color (P) mode.")
    expected_size = first.size
    expected_palette = first.getpalette()
    if not expected_palette:
        raise ValueError("GIF frames must have a shared color palette.")

    for index, frame in enumerate(frames):
        if frame.mode != "P" or frame.size != expected_size:
            raise ValueError("All GIF frames must share the same indexed mode and dimensions.")
        if frame.getpalette() != expected_palette:
            raise ValueError("All GIF frames must use the same global color palette.")

    # Pillow's lower-level frame writer emits each full frame as a separate
    # image descriptor. Unlike Image.save(save_all=True), it does not merge
    # adjacent identical frames. A global palette keeps the GIF compact.
    global_info = {"loop": 0}
    with open(output_path, "wb") as gif_file:
        for header_block in GifImagePlugin._get_global_header(first, global_info):
            gif_file.write(header_block)

        for frame, duration_ms in zip(frames, durations_ms):
            GifImagePlugin._write_frame_data(
                gif_file,
                frame.copy(),
                (0, 0),
                {
                    "duration": int(duration_ms),
                    "disposal": 2,
                    "optimize": False,
                },
            )

        gif_file.write(b";")  # GIF trailer
        gif_file.flush()


def encode_random_gif(
    output_path,
    depth,
    pixel_size=1,
    duration_seconds=GIF_DEFAULT_SECONDS,
    progress_callback=None,
    bilinear=False,
    resolution=GIF_DEFAULT_RESOLUTION,
    custom_palette=None,
    screen_effect="None",
    random_generator=DEFAULT_RANDOM_GENERATOR,
    random_seed=None,
    rotation_degrees=0,
    rotation_direction="Clockwise",
    fps=GIF_DEFAULT_FPS,
    screen_shape="Default",
    random_pixel_width=False,
    random_pixel_height=False,
    black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT,
):
    """Export a GIF whose frame stream comes from PCG64DXSM."""
    screen_shape = normalize_screen_shape(screen_shape)
    depth = int(depth)
    pixel_size = int(pixel_size)
    duration_seconds = int(duration_seconds)
    gif_width, gif_height = normalize_gif_resolution(resolution)
    fps = normalize_gif_fps(fps)
    if not 1 <= depth <= 24:
        raise ValueError("Color depth must be between 1 and 24 bits.")
    black_pixel_percent = normalize_black_pixel_percentage(black_pixel_percent)
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    if not GIF_MIN_SECONDS <= duration_seconds <= GIF_MAX_SECONDS:
        raise ValueError(
            f"GIF duration must be between {GIF_MIN_SECONDS} and {GIF_MAX_SECONDS} seconds."
        )
    if not 0 <= float(rotation_degrees) <= VIDEO_MAX_ROTATION_DEGREES:
        raise ValueError("Rotation angle must be between 0 and 720 degrees.")
    if str(rotation_direction) not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")

    total_frames = duration_seconds * fps
    total_duration_ms = duration_seconds * 1000

    def rotate_frame_array(frame, frame_index):
        if float(rotation_degrees) <= 0.0:
            return np.ascontiguousarray(frame, dtype=np.uint8)
        image = Image.fromarray(np.ascontiguousarray(frame, dtype=np.uint8), mode="RGB")
        rotated = rotate_video_frame(
            image, frame_index, total_frames,
            rotation_degrees=rotation_degrees,
            direction=rotation_direction,
        )
        return np.ascontiguousarray(np.asarray(rotated, dtype=np.uint8))

    rng = create_random_generator(random_generator, random_seed)
    palette = (
        np.asarray(custom_palette if custom_palette is not None else make_random_palette(depth, rng=rng), dtype=np.uint8)
        if depth <= 8 else None
    )
    if depth <= 8 and black_pixel_percent > 0:
        palette, _black_index, _nonblack_indices = _prepare_palette_for_black_distribution(palette)
    # Keep memory predictable even at the 30-second / 1,500-frame maximum by
    # sampling small thumbnails for a shared palette, then regenerating frames
    # from their per-frame seeds for final encoding.
    sample_width = min(64, gif_width)
    sample_height = min(36, gif_height)
    frame_seeds = rng.integers(
        0, np.iinfo(np.uint64).max, size=total_frames, dtype=np.uint64
    )
    palette_samples = Image.new(
        "RGB", (sample_width, sample_height * total_frames)
    )

    if screen_effect in CRT_SCREEN_EFFECTS:
        palette_batch_size = 8
        for batch_start in range(0, total_frames, palette_batch_size):
            batch_seeds = frame_seeds[batch_start:batch_start + palette_batch_size]
            raw_frames = np.stack([
                _generate_pixelated_frame_with_width_mode(
                    gif_width, gif_height, depth, pixel_size=pixel_size,
                    rng=create_random_generator(random_generator, int(seed)),
                    palette=palette, bilinear=bilinear,
                    random_pixel_width=random_pixel_width,
                    random_pixel_height=random_pixel_height,
                    black_pixel_percent=black_pixel_percent,
                )
                for seed in batch_seeds
            ], axis=0)
            raw_frames = apply_screen_shape_to_rgb_batch(
                raw_frames, screen_shape, rotation_safe=float(rotation_degrees) > 0.0
            )
            if float(rotation_degrees) > 0.0:
                raw_frames = np.stack([
                    rotate_frame_array(frame, batch_start + offset)
                    for offset, frame in enumerate(raw_frames)
                ], axis=0)
            processed_frames = apply_screen_effect_to_rgb_batch(raw_frames, screen_effect)
            for offset, processed in enumerate(processed_frames):
                frame_index = batch_start + offset
                thumbnail = Image.fromarray(processed, mode="RGB").resize(
                    (sample_width, sample_height), Image.Resampling.BOX
                )
                palette_samples.paste(thumbnail, (0, frame_index * sample_height))
    else:
        for frame_index, seed in enumerate(frame_seeds):
            frame = _generate_pixelated_frame_with_width_mode(
                gif_width, gif_height, depth, pixel_size=pixel_size,
                rng=create_random_generator(random_generator, int(seed)),
                palette=palette, bilinear=bilinear,
                random_pixel_width=random_pixel_width,
                random_pixel_height=random_pixel_height,
                black_pixel_percent=black_pixel_percent,
            )
            frame_image = Image.fromarray(np.ascontiguousarray(frame), mode="RGB")
            frame_image = apply_screen_shape(
                frame_image, screen_shape, rotation_safe=float(rotation_degrees) > 0.0
            )
            frame = np.asarray(rotate_frame_array(np.asarray(frame_image), frame_index), dtype=np.uint8)
            thumbnail_source = apply_screen_effect(
                Image.fromarray(np.ascontiguousarray(frame), mode="RGB"), screen_effect
            )
            thumbnail = thumbnail_source.resize(
                (sample_width, sample_height), Image.Resampling.BOX
            )
            palette_samples.paste(thumbnail, (0, frame_index * sample_height))

    try:
        shared_palette = palette_samples.quantize(
            colors=256,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.NONE,
        )
        shared_palette = merge_gif_palette_preserving_source(
            palette if depth <= 8 else None, shared_palette
        )
        frames = []
        if screen_effect in CRT_SCREEN_EFFECTS:
            export_batch_size = 8
            for batch_start in range(0, total_frames, export_batch_size):
                batch_seeds = frame_seeds[batch_start:batch_start + export_batch_size]
                raw_frames = np.stack([
                    _generate_pixelated_frame_with_width_mode(
                        gif_width, gif_height, depth, pixel_size=pixel_size,
                        rng=create_random_generator(random_generator, int(seed)),
                        palette=palette, bilinear=bilinear,
                        random_pixel_width=random_pixel_width,
                        random_pixel_height=random_pixel_height,
                        black_pixel_percent=black_pixel_percent,
                    )
                    for seed in batch_seeds
                ], axis=0)
                raw_frames = apply_screen_shape_to_rgb_batch(
                    raw_frames, screen_shape, rotation_safe=float(rotation_degrees) > 0.0
                )
                if float(rotation_degrees) > 0.0:
                    raw_frames = np.stack([
                        rotate_frame_array(frame, batch_start + offset)
                        for offset, frame in enumerate(raw_frames)
                    ], axis=0)
                processed_frames = apply_screen_effect_to_rgb_batch(raw_frames, screen_effect)
                for offset, processed in enumerate(processed_frames):
                    indexed_frame = Image.fromarray(processed, mode="RGB").quantize(
                        palette=shared_palette, dither=Image.Dither.NONE,
                    )
                    frames.append(indexed_frame)
                    if progress_callback:
                        progress_callback(batch_start + offset + 1)
        else:
            for frame_index, seed in enumerate(frame_seeds):
                frame = _generate_pixelated_frame_with_width_mode(
                    gif_width, gif_height, depth, pixel_size=pixel_size,
                    rng=create_random_generator(random_generator, int(seed)),
                    palette=palette, bilinear=bilinear,
                    random_pixel_width=random_pixel_width,
                    random_pixel_height=random_pixel_height,
                    black_pixel_percent=black_pixel_percent,
                )
                frame_image = Image.fromarray(np.ascontiguousarray(frame), mode="RGB")
                frame_image = apply_screen_shape(
                    frame_image, screen_shape, rotation_safe=float(rotation_degrees) > 0.0
                )
                frame = np.asarray(rotate_frame_array(np.asarray(frame_image), frame_index), dtype=np.uint8)
                rgb_frame = apply_screen_effect(
                    Image.fromarray(np.ascontiguousarray(frame), mode="RGB"), screen_effect
                )
                indexed_frame = rgb_frame.quantize(
                    palette=shared_palette, dither=Image.Dither.NONE,
                )
                frames.append(indexed_frame)
                if progress_callback:
                    progress_callback(frame_index + 1)

        durations = gif_frame_durations_ms(total_frames, total_duration_ms)
        _write_gif_frames_preserving_duplicates(output_path, frames, durations)

        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("GIF encoding finished, but no file was created.")

        with Image.open(output_path) as check:
            if check.size != (gif_width, gif_height):
                raise RuntimeError(
                    f"GIF encoder produced an unexpected resolution: {check.size}; "
                    f"expected {(gif_width, gif_height)}."
                )
            if getattr(check, "n_frames", 1) != total_frames:
                raise RuntimeError("GIF encoder produced an unexpected frame count.")
            actual_duration = 0
            for frame_index in range(check.n_frames):
                check.seek(frame_index)
                actual_duration += int(check.info.get("duration", 0))
            if actual_duration != total_duration_ms:
                raise RuntimeError(
                    f"GIF duration mismatch: expected {total_duration_ms} ms, "
                    f"got {actual_duration} ms."
                )
    except Exception:
        try:
            if os.path.exists(output_path):
                os.remove(output_path)
        except OSError:
            pass
        raise



def encode_fractal_zoom_animation_gif(
    output_path,
    width,
    height,
    depth,
    fractal_type,
    start_view_state,
    duration_seconds=GIF_DEFAULT_SECONDS,
    zoom_factor=25.0,
    target_x=0.5,
    target_y=0.5,
    pixel_size=1,
    bilinear=False,
    rendering_mode=DEFAULT_RENDERING_MODE,
    progress_callback=None,
    rotation_degrees=0,
    rotation_direction="Clockwise",
    resolution=GIF_DEFAULT_RESOLUTION,
    cancel_control=None,
    screen_effect="None",
    fps=GIF_DEFAULT_FPS,
    screen_shape="Default",
):
    """Render a 25- or 50-FPS fractal zoom/rotation journey as an animated GIF.

    The GIF resolution must be one of the same 13 presets offered by the main
    random-pixel GIF exporter. A small set of representative animation frames
    builds one shared global palette; the complete animation is then rendered
    and quantized against that palette so colors remain stable throughout.
    """
    screen_shape = normalize_screen_shape(screen_shape)
    width, height, depth = int(width), int(height), int(depth)
    duration_seconds = int(duration_seconds)
    gif_width, gif_height = normalize_gif_resolution(resolution)
    pixel_size = int(pixel_size)
    fps = normalize_gif_fps(fps)

    if not GIF_MIN_SECONDS <= duration_seconds <= GIF_MAX_SECONDS:
        raise ValueError(
            f"GIF duration must be between {GIF_MIN_SECONDS} and {GIF_MAX_SECONDS} seconds."
        )
    if not 1 <= depth <= 24:
        raise ValueError("Fractal color depth must be between 1 and 24 bits.")
    if not 1 <= pixel_size <= 32:
        raise ValueError("Pixel size must be between 1x1 and 32x32.")
    if not isinstance(start_view_state, dict):
        raise ValueError("Generate or load a fractal before exporting an animated GIF.")
    animation_zoom_factor = normalize_animation_zoom_factor(zoom_factor)
    if not (0.0 <= float(target_x) <= 1.0 and 0.0 <= float(target_y) <= 1.0):
        raise ValueError("GIF zoom target coordinates must be between 0 and 1.")
    if not 0 <= float(rotation_degrees) <= VIDEO_MAX_ROTATION_DEGREES:
        raise ValueError("Rotation angle must be between 0 and 720 degrees.")
    if str(rotation_direction) not in ("Clockwise", "Counterclockwise"):
        raise ValueError("Rotation direction must be Clockwise or Counterclockwise.")
    if cancel_control is not None:
        cancel_control.check()

    backend, renderer, render_info = resolve_fractal_render_backend(
        gif_width, gif_height, fractal_type, rendering_mode
    )
    start_state = dict(start_view_state)
    end_state = zoom_fractal_view(
        start_state, float(target_x), float(target_y), animation_zoom_factor,
        gif_width, gif_height,
    )
    total_frames = duration_seconds * fps
    total_duration_ms = duration_seconds * 1000
    indexed_palette_holder = {"palette": None}

    def render_frame(frame_index, render_width, render_height, render_pixel_size):
        if cancel_control is not None:
            cancel_control.check()
        progress = frame_index / max(1, total_frames - 1)
        frame_state = interpolate_fractal_view_states(
            start_state, end_state, progress
        )
        image, _color_count = generate_fractal_image(
            render_width,
            render_height,
            depth,
            fractal_type=fractal_type,
            compute_backend=backend,
            opencl_renderer=renderer,
            view_state=frame_state,
        )
        if indexed_palette_holder["palette"] is None:
            indexed_palette_holder["palette"] = indexed_palette_from_image(image, depth)
        if cancel_control is not None:
            cancel_control.check()
        frame = pixelate_image(
            image, render_pixel_size, bilinear=bilinear
        ).convert("RGB")
        frame = apply_screen_shape(
            frame, screen_shape, rotation_safe=float(rotation_degrees) > 0.0
        )
        frame = rotate_video_frame(
            frame,
            frame_index,
            total_frames,
            rotation_degrees=rotation_degrees,
            direction=rotation_direction,
        )
        return apply_screen_effect(frame, screen_effect)

    # Build a representative palette from evenly spaced moments in the zoom.
    # The sample render is capped at 160x120 to keep palette preparation cheap,
    # while retaining the selected GIF aspect ratio and approximate pixel size.
    sample_scale = min(1.0, 160.0 / gif_width, 120.0 / gif_height)
    sample_width = max(1, int(round(gif_width * sample_scale)))
    sample_height = max(1, int(round(gif_height * sample_scale)))
    sample_pixel_size = max(1, int(round(pixel_size * sample_scale)))
    sample_count = min(8, total_frames)
    if sample_count == 1:
        sample_indices = [0]
    else:
        sample_indices = sorted({
            int(round(index * (total_frames - 1) / (sample_count - 1)))
            for index in range(sample_count)
        })

    palette_samples = Image.new(
        "RGB", (sample_width, sample_height * len(sample_indices))
    )
    frames = []
    try:
        for sample_number, frame_index in enumerate(sample_indices):
            if cancel_control is not None:
                cancel_control.check()
            sample_frame = render_frame(
                frame_index, sample_width, sample_height, sample_pixel_size
            )
            palette_samples.paste(
                sample_frame, (0, sample_number * sample_height)
            )

        shared_palette = palette_samples.quantize(
            colors=256,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.NONE,
        )
        shared_palette = merge_gif_palette_preserving_source(
            indexed_palette_holder["palette"], shared_palette
        )
        del palette_samples

        for frame_index in range(total_frames):
            if cancel_control is not None:
                cancel_control.check()
            rgb_frame = render_frame(
                frame_index, gif_width, gif_height, pixel_size
            )
            indexed_frame = rgb_frame.quantize(
                palette=shared_palette,
                dither=Image.Dither.NONE,
            )
            frames.append(indexed_frame)
            if progress_callback:
                progress_callback(frame_index + 1)

        if cancel_control is not None:
            cancel_control.check()
        durations = gif_frame_durations_ms(total_frames, total_duration_ms)
        _write_gif_frames_preserving_duplicates(output_path, frames, durations)
        if cancel_control is not None:
            cancel_control.check()

        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("Fractal GIF encoding finished, but no file was created.")
        with Image.open(output_path) as check:
            if check.format != "GIF":
                raise RuntimeError("Fractal animation output is not a valid GIF file.")
            if check.size != (gif_width, gif_height):
                raise RuntimeError(
                    f"GIF encoder produced {check.size}; expected {(gif_width, gif_height)}."
                )
            if getattr(check, "n_frames", 1) != total_frames:
                raise RuntimeError(
                    f"GIF encoder produced {getattr(check, 'n_frames', 1)} frames; "
                    f"expected {total_frames}."
                )
            actual_duration = 0
            for frame_index in range(check.n_frames):
                check.seek(frame_index)
                actual_duration += int(check.info.get("duration", 0))
            if actual_duration != total_duration_ms:
                raise RuntimeError(
                    f"GIF duration mismatch: expected {total_duration_ms} ms, "
                    f"got {actual_duration} ms."
                )

        return {
            "format": "GIF",
            "backend": backend,
            "device": render_info.get("device"),
            "frames": total_frames,
            "width": gif_width,
            "height": gif_height,
            "duration_seconds": duration_seconds,
            "fps": fps,
        }
    except Exception:
        _remove_incomplete_video_file(output_path)
        if cancel_control is not None and cancel_control.cancelled:
            raise VideoExportCancelled(
                "Fractal GIF export cancelled. Incomplete GIF removed."
            )
        raise


class RandomPixelGenerator:
    """Random-pixel image, fractal, H.265 video and GIF generator."""

    def __init__(self, root):
        self.root = root
        self.root.title("RPG Studio — Random Pixel Generator")
        self.window_position_path = get_window_position_path()
        self.saved_window_position = load_window_position(self.window_position_path)
        self.theme_preference_path = get_theme_preference_path()
        self.current_theme = load_theme_preference(self.theme_preference_path)
        self.theme_var = tk.StringVar(value=self.current_theme)
        self.rendering_mode_preference_path = get_rendering_mode_preference_path()
        self.rendering_mode_var = tk.StringVar(
            value=load_rendering_mode_preference(self.rendering_mode_preference_path)
        )
        self.bookmarks_path = get_fractal_bookmarks_path()
        self.bookmarks = load_fractal_bookmarks(self.bookmarks_path)
        self.low_bit_palettes_path = get_low_bit_palettes_path()
        self.low_bit_palettes = load_low_bit_palettes(self.low_bit_palettes_path)
        if 1 not in self.low_bit_palettes:
            self.low_bit_palettes[1] = {"name": "Black & White", "colors": [ImageColor.getrgb(c) for c in LOW_BIT_PALETTE_PRESETS["Black & White"][1]]}
        self.custom_palettes_path = get_custom_palettes_path()
        self.custom_palettes = load_custom_palettes(self.custom_palettes_path)
        self.active_palette_name = load_active_palette()
        self.active_palette_stops = self.custom_palettes.get(self.active_palette_name)
        if self.active_palette_name != "Random" and self.active_palette_stops is None:
            self.active_palette_name = "Random"
            save_active_palette("Random")
        self.gallery_auto_save_var = tk.BooleanVar(value=load_gallery_auto_save())
        self.fractal_history = []
        self.fractal_history_index = -1
        self.is_batch_generating = False
        self.is_exporting_animation = False
        self.active_video_export_control = None
        self.batch_cancel_event = threading.Event()
        self.batch_queue = queue.Queue()
        self.animation_queue = queue.Queue()
        self.batch_window = None
        self.batch_progress = None
        self.batch_status_label = None
        if ttkbootstrap is None:
            raise RuntimeError(
                "The theme engine is not installed. Run build_windows.bat or install "
                "ttkbootstrap 2.2.7 with: py -3 -m pip install ttkbootstrap==2.2.7"
            )
        # Attach ttkbootstrap's Style engine to the existing tkinter root.
        # This keeps the current Tkinter application structure and adds live themes.
        self.theme_style = ttkbootstrap.Style(theme=self.current_theme)
        self.theme_style.theme_use(self.current_theme)
        self._native_theme_menus = []
        self._window_geometry_initialized = False
        self._fixed_window_width = None
        self._fixed_window_height = None
        self._position_save_after_id = None
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.bind("<Configure>", self._on_window_configure, add="+")
        self._configure_studio_styles()
        self._create_menu()
        self.preview_canvas_bg = "#111923"
        self.image = None
        self.base_image = None
        self._random_unmodified_base_image = None
        self._random_black_pixel_block_size = 1
        self._random_black_pixel_percent_applied = None
        # Cache the processed, unrotated preview source. Cursor rotation changes
        # only the affine transform, so random-width pixels/effects are not rebuilt
        # on every mouse-motion event.
        self._pixelated_preview_cache = None
        self.preview_photo = None
        self.current_depth = None
        self.current_color_count = None
        self.current_image_type = "random"
        # Keep one in-memory render/preview state per generator.  The canvas is
        # shared by the UI, but the underlying Pixel and Fractal images are not.
        # A workspace switch restores the matching state instead of showing the
        # most recently rendered image from whichever generator ran last.
        self._workspace_render_states = {"random": None, "fractal": None, "3d": None}
        self.current_fractal_type = DEFAULT_FRACTAL_TYPE
        self.current_fractal_view_state = None
        self.current_numba_threads = None
        self.current_render_backend = None
        self.current_render_device = None
        self.current_render_seconds = None
        self.current_backend_setup_seconds = None
        self.current_render_reason = None
        # Disable navigation actions until the first fractal has been generated.
        self._update_navigation_menu_state()

        self.result_queue = queue.Queue()
        self.video_queue = queue.Queue()
        self.gif_queue = queue.Queue()
        self.is_generating = False
        self.is_exporting_video = False
        self.is_exporting_gif = False
        self.is_exporting_audio = False
        self.pixel_audio_scan_rate_var = tk.StringVar(
            value=f"{DEFAULT_PIXEL_SCAN_RATE} Hz"
        )
        self.pixel_audio_position_var = tk.DoubleVar(value=0.0)
        self.pixel_audio_position_display_var = tk.StringVar(value="0:00 / 0:00")
        self._pixel_audio_position_dragging = False
        self._pixel_audio_position_syncing = False
        self._pixel_audio_position_source_signature = None
        self._pixel_audio_last_rate = DEFAULT_PIXEL_SCAN_RATE
        self._pixel_audio_playback = None
        self._pixel_audio_poll_after_id = None
        self._pixel_audio_export_queue = queue.Queue()
        self._pixel_audio_export_thread = None
        self._pixel_audio_export_cancel_event = None
        self._pixel_audio_export_progress = None
        self._pixel_audio_export_poll_after_id = None
        self._pixel_audio_export_progress_window = None
        self._pixel_audio_export_duration_minutes = None
        self._pixel_audio_export_format = "WAV"

        self.width_var = tk.StringVar(value=str(DEFAULT_IMAGE_RESOLUTION[0]))
        self.height_var = tk.StringVar(value=str(DEFAULT_IMAGE_RESOLUTION[1]))
        self.resolution_var = tk.StringVar(value=DEFAULT_IMAGE_RESOLUTION_LABEL)
        self.workspace_visual_preferences_path = get_workspace_visual_preferences_path()
        self._workspace_visual_preferences = load_workspace_visual_preferences(
            self.workspace_visual_preferences_path
        )
        self._active_visual_preferences_mode = "random"
        # The selected generator workspace is navigation state, separate from
        # current_image_type, which continues to describe the image in the preview.
        self._active_generator_workspace = "random"
        self.voxel_preferences_path = os.path.join(
            os.path.dirname(get_window_position_path()), "3d_workspace_preferences.json"
        )
        self._voxel_preferences = load_voxel_preferences(self.voxel_preferences_path)
        self._voxel3d_scene = None
        self._voxel3d_view_state = {
            key: self._voxel_preferences[key]
            for key in ("rotation_x", "rotation_y", "rotation_z", "orientation_matrix", "zoom", "pan_x", "pan_y")
        }
        self.voxel3d_result_queue = queue.Queue()
        self._voxel3d_pan_drag = None
        self._voxel3d_rotation_drag = None
        self._voxel3d_render_info = None
        self.color_depth_preferences_path = get_color_depth_preferences_path()
        self._color_depth_by_mode = load_color_depth_preferences(
            self.color_depth_preferences_path
        )
        self._active_color_depth_mode = "random"
        self.depth_var = tk.StringVar(value=str(self._color_depth_by_mode["random"]))
        self.fractal_type_var = tk.StringVar(value=DEFAULT_FRACTAL_TYPE)
        self.bilinear_var = tk.BooleanVar(value=False)  # Retained internally for older render helpers.
        self.screen_effect_var = tk.StringVar(value="None")
        self.applied_screen_effect = "None"
        self.screen_shape_var = tk.StringVar(value="Default")
        self.applied_screen_shape = "Default"
        # 3D appearance is remembered separately from Random Pixel and Fractal.
        self.voxel_screen_effect_var = tk.StringVar(
            value=self._voxel_preferences.get("screen_effect", "None")
        )
        self.voxel_screen_shape_var = tk.StringVar(
            value=self._voxel_preferences.get("screen_shape", "Default")
        )
        self.applied_voxel_screen_effect = self.voxel_screen_effect_var.get()
        self.applied_voxel_screen_shape = self.voxel_screen_shape_var.get()
        self.pixel_size_var = tk.IntVar(
            value=self._workspace_visual_preferences["random"]["pixel_doubling"]
        )
        self.random_pixel_width_var = tk.BooleanVar(value=False)
        self.random_pixel_height_var = tk.BooleanVar(value=False)
        self.black_pixel_percent_var = tk.IntVar(value=load_black_pixel_percentage())
        self.black_pixel_percent_label_var = tk.StringVar(
            value=f"{self.black_pixel_percent_var.get()}%"
        )
        (self.pixel_width_probabilities, self.pixel_height_probabilities) = (
            load_pixel_length_probabilities()
        )
        set_pixel_length_probabilities(
            width=self.pixel_width_probabilities, height=self.pixel_height_probabilities
        )
        self._pixel_probability_dialog = None
        self._pixel_probability_scales = {"width": [], "height": []}
        self._pixel_probability_value_labels = {"width": [], "height": []}
        self._pixel_probability_updating = False
        self.grayscale_var = tk.BooleanVar(
            value=self._workspace_visual_preferences["random"]["grayscale"]
        )
        self.voxel_object_shape_var = tk.StringVar(
            value=self._voxel_preferences["object_shape"]
        )
        self.voxel_pixel_shape_var = tk.StringVar(
            value=self._voxel_preferences["voxel_shape"]
        )
        self.voxel_size_var = tk.IntVar(value=self._voxel_preferences["voxel_size"])
        self.voxel_size_label_var = tk.StringVar(
            value=f"{self.voxel_size_var.get()}×{self.voxel_size_var.get()}×{self.voxel_size_var.get()}"
        )
        self.voxel_backend_var = tk.StringVar(value=self._voxel_preferences["backend"])
        self.pixel_size_label_var = tk.StringVar(
            value=f"{self.pixel_size_var.get()}×{self.pixel_size_var.get()}"
        )
        self.fps_index_var = tk.IntVar(value=1)  # 0=30, 1=60, 2=120 FPS
        self.fps_label_var = tk.StringVar(value=f"{VIDEO_DEFAULT_FPS} FPS")
        self.duration_var = tk.IntVar(value=VIDEO_DEFAULT_SECONDS)
        self.video_codec_var = tk.StringVar(value=VIDEO_DEFAULT_CODEC)
        self.current_video_codec = VIDEO_DEFAULT_CODEC
        self.current_video_bitrate_kbps = VIDEO_DEFAULT_BITRATE_KBPS
        self.duration_label_var = tk.StringVar(
            value=f"{VIDEO_DEFAULT_SECONDS} seconds"
        )
        self.rotation_degrees_var = tk.IntVar(value=0)
        self.rotation_degrees_label_var = tk.StringVar(value="0°")
        # Keep video rotation preferences separate by workspace. All three
        # workspaces default to 0°; 3D animation comes from fresh random voxel
        # positions and colors generated independently for every output frame.
        self._workspace_video_rotation_degrees = {
            "random": 0,
            "fractal": 0,
            "3d": int(self._voxel_preferences.get("video_rotation_degrees", 0)),
        }
        self.voxel_video_rotation_x_var = tk.IntVar(
            value=int(self._voxel_preferences.get("video_rotation_x_degrees", 0))
        )
        self.voxel_video_rotation_x_label_var = tk.StringVar(
            value=f"{self.voxel_video_rotation_x_var.get()}°"
        )
        self.voxel_video_rotation_z_var = tk.IntVar(
            value=int(self._voxel_preferences.get("video_rotation_z_degrees", 0))
        )
        self.voxel_video_rotation_z_label_var = tk.StringVar(
            value=f"{self.voxel_video_rotation_z_var.get()}°"
        )
        self.rotation_direction_var = tk.StringVar(value="Clockwise")
        self.gif_duration_var = tk.IntVar(value=GIF_DEFAULT_SECONDS)
        self.gif_resolution_var = tk.StringVar(
            value=format_gif_resolution(GIF_DEFAULT_RESOLUTION)
        )
        self.gif_fps_var = tk.IntVar(value=GIF_DEFAULT_FPS)
        self.gif_duration_label_var = tk.StringVar(
            value=f"{GIF_DEFAULT_SECONDS} seconds"
        )
        self.current_gif_duration = GIF_DEFAULT_SECONDS
        self.current_gif_resolution = GIF_DEFAULT_RESOLUTION
        self.current_gif_fps = GIF_DEFAULT_FPS
        self.current_gif_frames = GIF_DEFAULT_SECONDS * GIF_DEFAULT_FPS
        self.current_video_fps = VIDEO_DEFAULT_FPS
        self.current_video_frames = VIDEO_DEFAULT_FPS * VIDEO_DEFAULT_SECONDS
        self.current_video_duration = VIDEO_DEFAULT_SECONDS
        self.status_var = tk.StringVar(
            value="Ready — 1920 × 1080, 1-bit black and white."
        )

        # ------------------------------------------------------------------
        # RPG Studio workspace.  The renderer/export engine below this UI is
        # intentionally kept separate from the presentation layer.
        # ------------------------------------------------------------------
        studio_shell = ttk.Frame(root, padding=(14, 10, 14, 4))
        studio_shell.pack(fill="both", expand=True)

        # Left workspace rail. Measure the longest navigation label in the
        # actual Tk font so it remains fully visible at Windows display scaling
        # levels instead of relying on a fixed, too-narrow pixel width.
        try:
            navigation_font = tkfont.Font(
                root=root, family="Segoe UI", size=9, weight="bold"
            )
            navigation_labels = (
                "▦  Pixel Generator",
                "✧  Fractal Generator",
                "◈  3D Pixel Generation",
                "◷  Animation Studio",
            )
            longest_navigation_label = max(
                navigation_font.measure(label) for label in navigation_labels
            )
            workspace_rail_width = max(224, longest_navigation_label + 62)
        except (tk.TclError, TypeError, ValueError):
            workspace_rail_width = 224
        self.workspace_rail = ttk.Frame(
            studio_shell, padding=(12, 14), width=workspace_rail_width,
            style="StudioSidebar.TFrame"
        )
        self.workspace_rail.pack(side="left", fill="y", padx=(0, 12))
        self.workspace_rail.pack_propagate(False)
        ttk.Label(
            self.workspace_rail, text="RPG", style="StudioLogo.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            self.workspace_rail, text="CREATIVE STUDIO", style="StudioEyebrow.TLabel"
        ).pack(anchor="w", pady=(0, 26))
        ttk.Label(
            self.workspace_rail, text="WORKSPACES", style="StudioSection.TLabel"
        ).pack(anchor="w", pady=(0, 8))
        self.pixel_workspace_button = ttk.Button(
            self.workspace_rail, text="▦  Pixel Generator", command=self.show_pixel_workspace,
            style="StudioNav.TButton",
        )
        self.pixel_workspace_button.pack(fill="x", pady=3)
        self.fractal_workspace_button = ttk.Button(
            self.workspace_rail, text="✧  Fractal Generator", command=self.show_fractal_workspace,
            style="StudioNav.TButton",
        )
        self.fractal_workspace_button.pack(fill="x", pady=3)
        self.voxel3d_workspace_button = ttk.Button(
            self.workspace_rail, text="◈  3D Pixel Generation",
            command=self.show_3d_pixel_workspace, style="StudioNav.TButton",
        )
        self.voxel3d_workspace_button.pack(fill="x", pady=3)
        self.animation_workspace_button = ttk.Button(
            self.workspace_rail, text="◷  Animation Studio", command=self.open_fractal_animation_studio,
            style="StudioNav.TButton",
        )
        self.animation_workspace_button.pack(fill="x", pady=3)
        ttk.Separator(self.workspace_rail).pack(fill="x", pady=(20, 14))
        ttk.Label(
            self.workspace_rail, text="TOOLS", style="StudioSection.TLabel"
        ).pack(anchor="w", pady=(0, 8))
        self.palette_workspace_button = ttk.Button(
            self.workspace_rail, text="▤  Color Palettes", command=self.open_palette_editor,
            style="StudioUtility.TButton",
        )
        self.palette_workspace_button.pack(fill="x", pady=3)
        self.gallery_workspace_button = ttk.Button(
            self.workspace_rail, text="▧  Fractal Gallery", command=self.open_fractal_gallery,
            style="StudioUtility.TButton",
        )
        self.gallery_workspace_button.pack(fill="x", pady=3)
        ttk.Label(
            self.workspace_rail,
            text="PROCEDURAL ART\nCreate · Explore · Generate",
            style="StudioRailFooter.TLabel", justify="left",
        ).pack(side="bottom", anchor="w", pady=(12, 0))

        # Right inspector is packed before the expandable center column so it
        # retains a stable width while the preview gets all remaining space.
        # The inspector is vertically scrollable so the 3D Appearance card
        # remains accessible on shorter monitors instead of being clipped.
        self.inspector_container = ttk.Frame(
            studio_shell, width=366, style="StudioSidebar.TFrame"
        )
        self.inspector_container.pack(side="right", fill="y", padx=(12, 0))
        self.inspector_container.pack_propagate(False)
        inspector_bg = getattr(getattr(self.theme_style, "colors", None), "bg", "#202938")
        self.inspector_canvas = tk.Canvas(
            self.inspector_container, highlightthickness=0, bd=0,
            background=inspector_bg,
        )
        self.inspector_scrollbar = ttk.Scrollbar(
            self.inspector_container, orient="vertical", command=self.inspector_canvas.yview
        )
        self.inspector_canvas.configure(yscrollcommand=self.inspector_scrollbar.set)
        self.inspector_canvas.pack(side="left", fill="both", expand=True)
        self.inspector_scrollbar.pack(side="right", fill="y")
        self.inspector = ttk.Frame(
            self.inspector_canvas, padding=(14, 12), style="StudioSidebar.TFrame"
        )
        self.inspector_canvas_window = self.inspector_canvas.create_window(
            (0, 0), window=self.inspector, anchor="nw"
        )
        self.inspector.bind("<Configure>", self._on_inspector_content_configure, add="+")
        self.inspector_canvas.bind("<Configure>", self._on_inspector_canvas_configure, add="+")
        self.root.bind_all("<MouseWheel>", self._on_inspector_mousewheel, add="+")
        self.root.bind_all("<Button-4>", self._on_inspector_mousewheel, add="+")
        self.root.bind_all("<Button-5>", self._on_inspector_mousewheel, add="+")
        ttk.Label(
            self.inspector, text="GENERATION", style="StudioSection.TLabel"
        ).pack(anchor="w", pady=(0, 10))

        output_card = ttk.LabelFrame(
            self.inspector, text="Output", padding=(10, 9), style="StudioCard.TLabelframe"
        )
        output_card.pack(fill="x", pady=(0, 10))
        ttk.Label(output_card, text="Resolution", style="StudioField.TLabel").pack(anchor="w")
        self.resolution_combo = ttk.Combobox(
            output_card, textvariable=self.resolution_var, values=IMAGE_RESOLUTION_LABELS,
            width=25, state="readonly",
        )
        self.resolution_combo.pack(fill="x", pady=(3, 9))
        self.resolution_combo.bind("<<ComboboxSelected>>", self._on_resolution_change)
        ttk.Label(output_card, text="Color depth", style="StudioField.TLabel").pack(anchor="w")
        depth_row = ttk.Frame(output_card, style="StudioCardContent.TFrame")
        depth_row.pack(fill="x", pady=(3, 2))
        self.depth_combo = ttk.Combobox(
            depth_row, textvariable=self.depth_var,
            values=[str(bit) for bit in COLOR_DEPTH_OPTIONS], width=7, state="readonly",
        )
        self.depth_combo.pack(side="left")
        self.depth_combo.bind("<<ComboboxSelected>>", self._on_depth_change)
        ttk.Label(depth_row, text="bits", style="StudioCardMuted.TLabel").pack(side="left", padx=(7, 0))
        self.grayscale_check = ttk.Checkbutton(
            output_card, text="Grayscale", variable=self.grayscale_var,
            command=self._on_grayscale_change, style="StudioCard.TCheckbutton",
        )
        self.grayscale_check.pack(anchor="w", pady=(8, 0))

        pixel_card = ttk.LabelFrame(
            self.inspector, text="Pixel Structure", padding=(10, 9), style="StudioCard.TLabelframe"
        )
        pixel_card.pack(fill="x", pady=(0, 10))
        self.pixel_structure_card = pixel_card
        pixel_scale_header = ttk.Frame(pixel_card, style="StudioCardContent.TFrame")
        pixel_scale_header.pack(fill="x")
        ttk.Label(pixel_scale_header, text="Pixel doubling", style="StudioField.TLabel").pack(side="left")
        ttk.Label(
            pixel_scale_header, textvariable=self.pixel_size_label_var,
            style="StudioValue.TLabel",
        ).pack(side="right")
        self.pixel_size_scale = tk.Scale(
            pixel_card, variable=self.pixel_size_var, from_=1, to=32, resolution=1,
            orient="horizontal", showvalue=False, length=275, width=13,
            sliderlength=18, highlightthickness=0, borderwidth=0,
            command=self._on_pixel_size_change,
        )
        self.pixel_size_scale.pack(fill="x", pady=(0, 1))
        ttk.Label(
            pixel_card, text="1×1                                      32×32",
            style="StudioCardMuted.TLabel",
        ).pack(fill="x")
        self.pixel_dimensions_separator = ttk.Separator(pixel_card)
        self.pixel_dimensions_separator.pack(fill="x", pady=(10, 8))
        self.random_pixel_dimensions_frame = ttk.Frame(
            pixel_card, style="StudioCardContent.TFrame"
        )
        ttk.Label(
            self.random_pixel_dimensions_frame, text="Random pixel dimensions",
            style="StudioField.TLabel"
        ).pack(anchor="w")
        dimension_checks = ttk.Frame(
            self.random_pixel_dimensions_frame, style="StudioCardContent.TFrame"
        )
        dimension_checks.pack(fill="x", pady=(5, 2))
        self.pixel_width_check = ttk.Checkbutton(
            dimension_checks, text="Width 1–4", variable=self.random_pixel_width_var,
            command=self._on_pixel_width_change, style="StudioCard.TCheckbutton",
        )
        self.pixel_width_check.pack(side="left", expand=True, anchor="w")
        self.pixel_height_check = ttk.Checkbutton(
            dimension_checks, text="Height 1–4", variable=self.random_pixel_height_var,
            command=self._on_pixel_height_change, style="StudioCard.TCheckbutton",
        )
        self.pixel_height_check.pack(side="left", expand=True, anchor="w")
        self.pixel_probability_button = ttk.Button(
            self.random_pixel_dimensions_frame, text="Edit probability distributions…",
            command=self.show_pixel_probability_settings, style="StudioUtility.TButton",
        )
        self.pixel_probability_button.pack(fill="x", pady=(7, 0))
        self.black_pixel_distribution_frame = ttk.Frame(
            self.random_pixel_dimensions_frame, style="StudioCardContent.TFrame"
        )
        black_pixel_header = ttk.Frame(
            self.black_pixel_distribution_frame, style="StudioCardContent.TFrame"
        )
        black_pixel_header.pack(fill="x", pady=(10, 0))
        ttk.Label(
            black_pixel_header, text="Black pixel distribution",
            style="StudioField.TLabel",
        ).pack(side="left")
        ttk.Label(
            black_pixel_header, textvariable=self.black_pixel_percent_label_var,
            style="StudioValue.TLabel",
        ).pack(side="right")
        self.black_pixel_percent_scale = tk.Scale(
            self.black_pixel_distribution_frame,
            variable=self.black_pixel_percent_var,
            from_=0, to=50, resolution=10, tickinterval=10,
            orient="horizontal", showvalue=False, length=275, width=13,
            sliderlength=18, highlightthickness=0, borderwidth=0,
            command=self._on_black_pixel_percent_change,
        )
        self.black_pixel_percent_scale.pack(fill="x", pady=(0, 1))
        self.black_pixel_distribution_frame.pack(fill="x", pady=(1, 0))

        appearance_card = ttk.LabelFrame(
            self.inspector, text="Appearance", padding=(10, 9), style="StudioCard.TLabelframe"
        )
        appearance_card.pack(fill="x", pady=(0, 10))
        self.appearance_card = appearance_card
        self.fractal_controls_frame = ttk.Frame(
            appearance_card, style="StudioCardContent.TFrame"
        )
        ttk.Label(
            self.fractal_controls_frame, text="Fractal family",
            style="StudioField.TLabel"
        ).pack(anchor="w")
        self.fractal_type_combo = ttk.Combobox(
            self.fractal_controls_frame, textvariable=self.fractal_type_var,
            values=FRACTAL_TYPE_OPTIONS, width=25, state="readonly",
        )
        self.fractal_type_combo.pack(fill="x", pady=(3, 8))
        self.fractal_type_combo.bind("<<ComboboxSelected>>", self._on_fractal_type_change)
        self.reset_view_button = ttk.Button(
            self.fractal_controls_frame, text="Reset Fractal View", command=self.reset_fractal_view,
            state="disabled", style="StudioUtility.TButton",
        )
        self.reset_view_button.pack(fill="x")
        self.fractal_controls_frame.pack(fill="x", pady=(0, 8))
        self.screen_effect_label = ttk.Label(
            appearance_card, text="Screen effect", style="StudioField.TLabel"
        )
        self.screen_effect_label.pack(anchor="w")
        effect_row = ttk.Frame(appearance_card, style="StudioCardContent.TFrame")
        effect_row.pack(fill="x", pady=(3, 8))
        self.effect_combo = ttk.Combobox(
            effect_row, textvariable=self.screen_effect_var,
            values=SCREEN_EFFECT_OPTIONS, width=18, state="readonly",
        )
        self.effect_combo.pack(side="left", fill="x", expand=True)
        # Screen effects are applied as soon as the user selects an item;
        # there is no separate Apply action to remember.
        self.effect_combo.bind("<<ComboboxSelected>>", self._on_screen_effect_apply)
        ttk.Label(appearance_card, text="Screen shape", style="StudioField.TLabel").pack(anchor="w")
        self.screen_shape_combo = ttk.Combobox(
            appearance_card, textvariable=self.screen_shape_var,
            values=SCREEN_SHAPE_OPTIONS, width=25, state="readonly",
        )
        self.screen_shape_combo.pack(fill="x", pady=(3, 8))
        self.screen_shape_combo.bind("<<ComboboxSelected>>", self._on_screen_shape_change)
        self.voxel_appearance_hint = ttk.Label(
            appearance_card,
            text="Applies to the 3D voxel image while preserving its transparent background.",
            style="StudioCardMuted.TLabel", justify="left", wraplength=290,
        )
        self.voxel_appearance_hint.pack_forget()

        self.voxel3d_controls_frame = ttk.LabelFrame(
            self.inspector, text="3D Pixel Structure", padding=(10, 9),
            style="StudioCard.TLabelframe",
        )
        ttk.Label(
            self.voxel3d_controls_frame, text="Invisible object boundary",
            style="StudioField.TLabel",
        ).pack(anchor="w")
        self.voxel_object_shape_combo = ttk.Combobox(
            self.voxel3d_controls_frame, textvariable=self.voxel_object_shape_var,
            values=VOXEL_OBJECT_SHAPES, state="readonly", width=24,
        )
        self.voxel_object_shape_combo.pack(fill="x", pady=(3, 8))
        self.voxel_object_shape_combo.bind(
            "<<ComboboxSelected>>", self._on_voxel3d_boundary_change
        )
        ttk.Label(
            self.voxel3d_controls_frame, text="Voxel shape",
            style="StudioField.TLabel",
        ).pack(anchor="w")
        self.voxel_pixel_shape_combo = ttk.Combobox(
            self.voxel3d_controls_frame, textvariable=self.voxel_pixel_shape_var,
            values=VOXEL_PIXEL_SHAPES, state="readonly", width=24,
        )
        self.voxel_pixel_shape_combo.pack(fill="x", pady=(3, 8))
        self.voxel_pixel_shape_combo.bind(
            "<<ComboboxSelected>>", self._on_voxel3d_option_change
        )
        ttk.Label(
            self.voxel3d_controls_frame, text="Voxel size",
            style="StudioField.TLabel",
        ).pack(anchor="w")
        voxel_size_row = ttk.Frame(
            self.voxel3d_controls_frame, style="StudioCardContent.TFrame"
        )
        voxel_size_row.pack(fill="x", pady=(3, 8))
        self.voxel_size_combo = ttk.Combobox(
            voxel_size_row, textvariable=self.voxel_size_var,
            values=VOXEL_SIZE_OPTIONS, state="readonly", width=8,
        )
        self.voxel_size_combo.pack(side="left")
        ttk.Label(
            voxel_size_row, textvariable=self.voxel_size_label_var,
            style="StudioValue.TLabel",
        ).pack(side="left", padx=(9, 0))
        self.voxel_size_combo.bind(
            "<<ComboboxSelected>>", self._on_voxel3d_option_change
        )
        ttk.Label(
            self.voxel3d_controls_frame,
            text=f"Object boundary: {OBJECT_BOUNDARY_FRACTION:.0%} of the smaller output dimension\n"
                 "Maximum occupancy: 50% · voxel count is capped for speed",
            style="StudioCardMuted.TLabel", justify="left",
        ).pack(anchor="w", pady=(0, 8))
        self.voxel_black_pixel_distribution_frame = ttk.Frame(
            self.voxel3d_controls_frame, style="StudioCardContent.TFrame"
        )
        voxel_black_header = ttk.Frame(
            self.voxel_black_pixel_distribution_frame, style="StudioCardContent.TFrame"
        )
        voxel_black_header.pack(fill="x", pady=(2, 0))
        ttk.Label(
            voxel_black_header, text="Black pixel distribution",
            style="StudioField.TLabel",
        ).pack(side="left")
        ttk.Label(
            voxel_black_header, textvariable=self.black_pixel_percent_label_var,
            style="StudioValue.TLabel",
        ).pack(side="right")
        self.voxel_black_pixel_percent_scale = tk.Scale(
            self.voxel_black_pixel_distribution_frame,
            variable=self.black_pixel_percent_var,
            from_=0, to=50, resolution=10, tickinterval=10,
            orient="horizontal", showvalue=False, length=275, width=13,
            sliderlength=18, highlightthickness=0, borderwidth=0,
            command=self._on_black_pixel_percent_change,
        )
        self.voxel_black_pixel_percent_scale.pack(fill="x", pady=(0, 1))
        self.voxel_black_pixel_distribution_frame.pack(fill="x", pady=(1, 8))
        ttk.Label(
            self.voxel3d_controls_frame, text="3D compute backend",
            style="StudioField.TLabel",
        ).pack(anchor="w")
        self.voxel_backend_combo = ttk.Combobox(
            self.voxel3d_controls_frame, textvariable=self.voxel_backend_var,
            values=("Automatic", "OpenCL GPU", "CPU"),
            state="readonly", width=24,
        )
        self.voxel_backend_combo.pack(fill="x", pady=(3, 0))
        self.voxel_backend_combo.bind(
            "<<ComboboxSelected>>", self._on_voxel3d_option_change
        )
        ttk.Label(
            self.voxel3d_controls_frame,
            text="Automatic uses OpenCL GPU projection when available; otherwise CPU fallback.",
            style="StudioCardMuted.TLabel", justify="left", wraplength=290,
        ).pack(anchor="w", pady=(7, 0))
        self.voxel3d_controls_frame.pack_forget()

        warning_frame = ttk.Frame(self.inspector)
        warning_frame.pack(fill="x")
        self.random_video_resolution_warning = ttk.Label(
            warning_frame, text="", justify="left", wraplength=310,
            style="StudioWarning.TLabel",
        )
        self.random_video_resolution_warning.grid(row=0, column=0, sticky="ew", pady=(4, 0))
        self.random_video_resolution_warning.grid_remove()

        # Central preview and primary actions.
        self.preview_column = ttk.Frame(studio_shell)
        preview_column = self.preview_column
        preview_column.pack(side="left", fill="both", expand=True)
        preview_header = ttk.Frame(preview_column, padding=(2, 0, 2, 9))
        preview_header.pack(fill="x")
        preview_heading = ttk.Frame(preview_header)
        preview_heading.pack(side="left", fill="x", expand=True)
        self.workspace_heading_label = ttk.Label(
            preview_heading, text="LIVE CANVAS", style="StudioSection.TLabel"
        )
        self.workspace_heading_label.pack(anchor="w")
        self.workspace_subtitle_label = ttk.Label(
            preview_heading,
            text="Your generated image appears here · exports retain full resolution",
            style="StudioMuted.TLabel",
        )
        self.workspace_subtitle_label.pack(anchor="w", pady=(2, 0))
        ttk.Label(
            preview_header, text="FIT PREVIEW", style="StudioStatusPill.TLabel"
        ).pack(side="right", anchor="center", padx=(8, 0))
        preview_frame = ttk.Frame(preview_column, padding=1, style="StudioPreview.TFrame")
        preview_frame.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(
            preview_frame, background="#111923", highlightthickness=0, bd=0,
        )
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.on_resize)
        self.canvas.bind("<ButtonPress-1>", self._on_fractal_pan_start)
        self.canvas.bind("<B1-Motion>", self._on_fractal_pan_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_fractal_pan_end)
        self.canvas.bind("<ButtonPress-3>", self._on_cursor_rotation_start)
        self.canvas.bind("<B3-Motion>", self._on_cursor_rotation_motion)
        self.canvas.bind("<ButtonRelease-3>", self._on_cursor_rotation_end)
        self.canvas.bind("<MouseWheel>", self._on_fractal_mousewheel)
        self.canvas.bind("<Button-4>", self._on_fractal_mousewheel_linux)
        self.canvas.bind("<Button-5>", self._on_fractal_mousewheel_linux)
        self.preview_bounds = None
        self._pan_drag = None
        self._cursor_rotation_operations = []
        self._cursor_rotation_drag = None

        primary_actions_frame = ttk.Frame(preview_column, padding=(0, 12, 0, 5))
        primary_actions_frame.pack(fill="x")
        self.generate_button = ttk.Button(
            primary_actions_frame, text="Generate Pixels", command=self.generate_image,
            style="StudioPrimary.TButton",
        )
        self.fractal_button = ttk.Button(
            primary_actions_frame, text="Generate Fractal", command=self.generate_fractal,
            style="StudioSecondary.TButton",
        )
        self.voxel3d_button = ttk.Button(
            primary_actions_frame, text="Generate 3D Pixels",
            command=self.generate_3d_pixels, style="StudioSecondary.TButton",
        )
        self.save_button = ttk.Button(
            primary_actions_frame, text="Save PNG", command=self.save_image,
            state="disabled", style="StudioUtility.TButton",
        )
        self.save_button.pack(side="left", padx=(0, 6))
        self.video_button = ttk.Button(
            primary_actions_frame, text="Export Video", command=self.export_video,
            style="StudioUtility.TButton",
        )
        self.video_button.pack(side="left", padx=(0, 6))
        self.cancel_video_button = ttk.Button(
            primary_actions_frame, text="Cancel Export", command=self.cancel_video_export,
            state="disabled", style="StudioDanger.TButton",
        )
        self.gif_button = ttk.Button(
            primary_actions_frame, text="Export GIF", command=self.export_gif,
            style="StudioUtility.TButton",
        )
        self.gif_button.pack(side="left")

        # Hear Pixels is available for generated 8-, 16- or 24-bit grayscale
        # Random Pixel images. The scan-rate selector controls pixels per second;
        # consecutive row-major pixels are paired into simultaneous L/R samples.
        # The audio device always receives 48 kHz, signed 16-bit stereo PCM.
        self.hear_pixels_frame = ttk.Frame(primary_actions_frame)
        ttk.Label(self.hear_pixels_frame, text="Pixel rate:").pack(
            side="left", padx=(0, 5)
        )
        self.hear_pixels_rate_combo = ttk.Combobox(
            self.hear_pixels_frame,
            textvariable=self.pixel_audio_scan_rate_var,
            values=[f"{rate} Hz" for rate in PIXEL_SCAN_RATE_OPTIONS],
            width=10,
            state="readonly",
        )
        self.hear_pixels_rate_combo.pack(side="left", padx=(0, 6))
        self.hear_pixels_rate_combo.bind(
            "<<ComboboxSelected>>", self._on_hear_pixels_rate_changed
        )
        self.hear_pixels_button = ttk.Button(
            self.hear_pixels_frame,
            text="Hear Pixels",
            command=self._on_hear_pixels_start,
            style="StudioPrimary.TButton",
            takefocus=True,
        )
        self.hear_pixels_button.pack(side="left", padx=(0, 5))
        self.hear_pixels_stop_button = ttk.Button(
            self.hear_pixels_frame,
            text="Stop",
            command=self._on_hear_pixels_stop,
            state="disabled",
            style="StudioDanger.TButton",
            takefocus=True,
        )
        self.hear_pixels_stop_button.pack(side="left", padx=(0, 5))
        self.hear_pixels_export_button = ttk.Button(
            self.hear_pixels_frame,
            text="Export Audio",
            command=self._open_hear_pixels_export_dialog,
            style="StudioUtility.TButton",
            state="disabled",
            takefocus=True,
        )
        self.hear_pixels_export_button.pack(side="left", padx=(0, 5))
        ttk.Label(self.hear_pixels_frame, text="Position:").pack(
            side="left", padx=(2, 4)
        )
        self.hear_pixels_position_scale = ttk.Scale(
            self.hear_pixels_frame,
            variable=self.pixel_audio_position_var,
            from_=0.0,
            to=1.0,
            orient="horizontal",
            length=175,
            command=self._on_hear_pixels_position_changed,
        )
        self.hear_pixels_position_scale.pack(side="left", padx=(0, 4))
        self.hear_pixels_position_scale.bind(
            "<ButtonPress-1>", self._on_hear_pixels_position_drag_start
        )
        self.hear_pixels_position_scale.bind(
            "<ButtonRelease-1>", self._on_hear_pixels_position_drag_end
        )
        self.hear_pixels_position_label = ttk.Label(
            self.hear_pixels_frame,
            textvariable=self.pixel_audio_position_display_var,
            width=21,
            anchor="w",
        )
        self.hear_pixels_position_label.pack(side="left", padx=(0, 2))
        self.hear_pixels_frame.pack_forget()
        self.cancel_video_button.pack_forget()
        self.voxel3d_button.pack_forget()

        # The advanced controls remain a full-width, expandable drawer so
        # their longer sliders never squeeze the main inspector or preview.
        self.video_controls_toggle = ttk.Button(
            root, text="＋  Advanced Animation & Export Settings",
            command=lambda: self._toggle_video_controls(
                self.video_controls_frame, self.video_controls_toggle
            ), style="StudioDrawer.TButton",
        )
        self.video_controls_toggle.pack(fill="x", padx=14, pady=(5, 3))
        video_controls_frame = ttk.LabelFrame(
            root, text="Animation, Rotation & Export Settings",
            padding=(12, 8, 12, 8), style="StudioCard.TLabelframe",
        )
        video_controls_frame.pack_forget()
        self.video_controls_frame = video_controls_frame

        renderer_codec_frame = ttk.Frame(video_controls_frame)
        renderer_codec_frame.grid(row=0, column=0, columnspan=7, sticky="w", pady=(0, 8))

        renderer_frame = ttk.Frame(renderer_codec_frame)
        renderer_frame.pack(side="left", padx=(0, 18), anchor="nw")
        ttk.Label(renderer_frame, text="Renderer:").pack(anchor="w")
        self.rendering_mode_combo = ttk.Combobox(
            renderer_frame,
            textvariable=self.rendering_mode_var,
            values=RENDERING_MODE_OPTIONS,
            width=12,
            state="readonly",
        )
        self.rendering_mode_combo.pack(anchor="w")
        self.rendering_mode_combo.bind(
            "<<ComboboxSelected>>", self._on_rendering_mode_change
        )

        video_codec_frame = ttk.Frame(renderer_codec_frame)
        video_codec_frame.pack(side="left", padx=(0, 18), anchor="nw")
        ttk.Label(video_codec_frame, text="Video codec:").pack(anchor="w")
        self.video_codec_combo = ttk.Combobox(
            video_codec_frame,
            textvariable=self.video_codec_var,
            values=VIDEO_CODEC_OPTIONS,
            width=14,
            state="readonly",
        )
        self.video_codec_combo.pack(anchor="w")

        # In 3D Pixel Generation, keep the all-axis reset action immediately
        # to the right of Video codec. Rotation direction is intentionally not
        # exposed in this workspace's submenu.
        self.rotation_3d_reset_frame = ttk.Frame(renderer_codec_frame)
        self.rotation_3d_reset_frame.pack(
            side="left", padx=(0, 18), pady=(20, 0), anchor="nw"
        )
        self.rotation_3d_reset_button = ttk.Button(
            self.rotation_3d_reset_frame,
            text="Reset Sliders",
            command=self._reset_3d_rotation_axes,
            width=13,
        )
        self.rotation_3d_reset_button.pack(anchor="w")
        self.rotation_3d_reset_frame.pack_forget()

        # Renderer and codec are placed first in this panel so they are easy
        # to find together with animation/export settings.
        duration_frame = ttk.Frame(video_controls_frame)
        duration_frame.grid(row=1, column=0, padx=(0, 10), sticky="nw")
        ttk.Label(duration_frame, text="Video duration:").grid(
            row=0, column=0, sticky="w"
        )
        self.duration_scale = tk.Scale(
            duration_frame,
            variable=self.duration_var,
            from_=VIDEO_MIN_SECONDS,
            to=VIDEO_MAX_SECONDS,
            resolution=1,
            orient="horizontal",
            showvalue=False,
            # 60 discrete whole-second positions; at 600 px the thumb has
            # roughly 10 px per step, making each duration practical to select.
            length=600,
            width=15,
            sliderlength=18,
            highlightthickness=0,
            borderwidth=0,
            command=self._on_duration_change,
        )
        self.duration_scale.grid(row=1, column=0, sticky="w")
        ttk.Label(duration_frame, text="1 s").grid(row=2, column=0, sticky="w")
        ttk.Label(
            duration_frame, textvariable=self.duration_label_var
        ).grid(row=2, column=0)
        ttk.Label(duration_frame, text="60 s").grid(row=2, column=0, sticky="e")

        fps_frame = ttk.Frame(video_controls_frame)
        fps_frame.grid(row=1, column=1, padx=(0, 0), sticky="nw")
        ttk.Label(fps_frame, text="Video frame rate:").grid(
            row=0, column=0, sticky="w"
        )
        self.fps_scale = tk.Scale(
            fps_frame,
            variable=self.fps_index_var,
            from_=0,
            to=2,
            resolution=1,
            orient="horizontal",
            showvalue=False,
            length=72,
            width=15,
            sliderlength=18,
            highlightthickness=0,
            borderwidth=0,
            command=self._on_fps_change,
        )
        self.fps_scale.grid(row=1, column=0, sticky="w")
        ttk.Label(fps_frame, textvariable=self.fps_label_var).grid(
            row=2, column=0, sticky="w"
        )

        gif_duration_frame = ttk.Frame(video_controls_frame)
        self.gif_duration_frame = gif_duration_frame
        gif_duration_frame.grid(row=1, column=2, padx=(18, 0), sticky="nw")
        ttk.Label(gif_duration_frame, text="GIF duration:").grid(
            row=0, column=0, sticky="w"
        )
        self.gif_duration_scale = tk.Scale(
            gif_duration_frame,
            variable=self.gif_duration_var,
            from_=GIF_MIN_SECONDS,
            to=GIF_MAX_SECONDS,
            resolution=1,
            orient="horizontal",
            showvalue=False,
            length=300,
            width=15,
            sliderlength=18,
            highlightthickness=0,
            borderwidth=0,
            command=self._on_gif_duration_change,
        )
        self.gif_duration_scale.grid(row=1, column=0, sticky="w")
        ttk.Label(gif_duration_frame, text="1 s").grid(
            row=2, column=0, sticky="w"
        )
        ttk.Label(
            gif_duration_frame, textvariable=self.gif_duration_label_var
        ).grid(row=2, column=0)
        ttk.Label(gif_duration_frame, text="30 s").grid(
            row=2, column=0, sticky="e"
        )

        gif_resolution_frame = ttk.Frame(video_controls_frame)
        self.gif_resolution_frame = gif_resolution_frame
        gif_resolution_frame.grid(row=1, column=3, padx=(18, 0), sticky="nw")
        ttk.Label(gif_resolution_frame, text="GIF resolution:").grid(
            row=0, column=0, sticky="w"
        )
        self.gif_resolution_combo = ttk.Combobox(
            gif_resolution_frame,
            textvariable=self.gif_resolution_var,
            values=[format_gif_resolution(size) for size in GIF_RESOLUTION_OPTIONS],
            width=10,
            state="readonly",
        )
        self.gif_resolution_combo.grid(row=1, column=0, sticky="w")

        # The GIF frame-rate selector follows GIF resolution and controls both
        # standard GIF and Fractal Animation Studio GIF exports.
        gif_fps_frame = ttk.Frame(video_controls_frame)
        self.gif_fps_frame = gif_fps_frame
        gif_fps_frame.grid(row=1, column=4, padx=(14, 0), sticky="nw")
        ttk.Label(gif_fps_frame, text="GIF frame rate:").grid(
            row=0, column=0, sticky="w"
        )
        self.gif_fps_switch = GIFFrameRateSwitch(
            gif_fps_frame, self.gif_fps_var, self.theme_style.colors
        )
        self.gif_fps_switch.grid(row=1, column=0, sticky="w")

        # Place rotation controls after the GIF frame-rate switch, keeping
        # Image Rotation before Rotation Direction.
        rotation_controls_frame = ttk.Frame(video_controls_frame)
        self.rotation_controls_frame = rotation_controls_frame
        rotation_controls_frame.grid(
            row=1, column=5, padx=(14, 0), pady=(0, 0), sticky="nw"
        )

        def build_axis_rotation_control(parent, axis_name, variable, label_variable, command, length):
            axis_frame = ttk.Frame(parent)
            ttk.Label(axis_frame, text=f"Object rotation ({axis_name} axis):").grid(
                row=0, column=0, sticky="w"
            )
            scale = tk.Scale(
                axis_frame,
                variable=variable,
                from_=-360,
                to=360,
                resolution=30,
                orient="horizontal",
                showvalue=False,
                length=length,
                width=15,
                sliderlength=18,
                highlightthickness=0,
                borderwidth=0,
                command=command,
            )
            scale.grid(row=1, column=0, sticky="w")
            ttk.Label(axis_frame, text="-360°").grid(row=2, column=0, sticky="w")
            ttk.Label(axis_frame, textvariable=label_variable).grid(row=2, column=0)
            ttk.Label(axis_frame, text="360°").grid(row=2, column=0, sticky="e")
            return axis_frame, scale

        self.rotation_x_frame, self.rotation_x_scale = build_axis_rotation_control(
            rotation_controls_frame,
            "X", self.voxel_video_rotation_x_var,
            self.voxel_video_rotation_x_label_var,
            self._on_voxel_video_rotation_x_change, 220,
        )
        self.rotation_x_frame.grid(row=0, column=0, padx=(0, 12), sticky="nw")

        rotation_frame, self.rotation_scale = build_axis_rotation_control(
            rotation_controls_frame,
            "Y", self.rotation_degrees_var,
            self.rotation_degrees_label_var,
            self._on_rotation_change, 220,
        )
        self.rotation_label = rotation_frame.winfo_children()[0]
        # Start in the legacy 2D label state; workspace switching changes it
        # to "Object rotation (Y axis)" when the 3D editor is selected.
        self.rotation_label.configure(text="Image rotation:")
        self.rotation_frame = rotation_frame
        rotation_frame.grid(row=0, column=1, padx=(0, 12), sticky="nw")

        self.rotation_z_frame, self.rotation_z_scale = build_axis_rotation_control(
            rotation_controls_frame,
            "Z", self.voxel_video_rotation_z_var,
            self.voxel_video_rotation_z_label_var,
            self._on_voxel_video_rotation_z_change, 220,
        )
        self.rotation_z_frame.grid(row=0, column=2, padx=(0, 12), sticky="nw")

        # The legacy 2D direction selector is retained as a hidden widget for
        # compatibility with saved settings, but is not shown in Pixel or
        # Fractal workspaces. Rotation direction is only exposed in 3D mode.
        direction_frame = ttk.Frame(rotation_controls_frame)
        self.rotation_direction_frame = direction_frame
        direction_frame.grid(row=0, column=3, sticky="nw")
        self.rotation_direction_label = ttk.Label(
            direction_frame, text="Rotation direction:"
        )
        self.rotation_direction_label.grid(row=0, column=0, sticky="w")
        self.rotation_direction_combo = ttk.Combobox(
            direction_frame,
            textvariable=self.rotation_direction_var,
            values=["Clockwise", "Counterclockwise"],
            width=17,
            state="readonly",
            style="RotationDirection.TCombobox",
        )
        self.rotation_direction_combo.grid(row=1, column=0, sticky="w")
        direction_frame.grid_remove()

        # In Pixel and Fractal workspaces, place this reset immediately to
        # the right of the Image rotation slider. 3D has its own reset button
        # beside Video codec, shown only while the 3D workspace is active.
        self.rotation_reset_button = ttk.Button(
            rotation_controls_frame,
            text="Reset Sliders",
            command=self._reset_3d_rotation_axes,
            width=13,
        )
        self.rotation_reset_button.grid(
            row=0, column=1, padx=(8, 0), pady=(0, 0), sticky="nw"
        )
        self._sync_rotation_direction_control_height()

        self.progress = ttk.Progressbar(
            root, orient="horizontal", mode="determinate", maximum=self.current_video_frames,
            style="Studio.Horizontal.TProgressbar",
        )
        self.progress.pack(fill="x", padx=14, pady=(3, 2))
        self.progress.pack_forget()

        self.status_label = ttk.Label(
            root, textvariable=self.status_var, padding=(16, 6, 16, 8),
            style="StudioStatus.TLabel",
        )
        self.status_label.pack(fill="x", anchor="w")
        self.pixel_interaction_hint = ttk.Label(
            root,
            text=(
                "Mouse wheel: change pixel doubling   ·   Left-drag: pan   ·   "
                "Right-drag: rotate   ·   Screen mask stays fixed"
            ),
            # Keep a one-line footer slot in both workspaces. Hiding this label
            # in Fractal mode used to make the shared preview canvas taller;
            # aspect-aware fitting then widened the main window slightly.
            anchor="center", justify="center", padding=(10, 3, 10, 7),
            style="StudioMuted.TLabel",
        )
        self.pixel_interaction_hint.pack(fill="x", before=self.status_label)

        # ttk widgets are themed by ttkbootstrap; apply matching colors to the
        # remaining classic Tk scales, canvas, menus and About hyperlink.
        self._apply_classic_widget_theme()
        self._update_workspace_navigation_state()
        self._update_workspace_control_states(busy=False)

        self.root.update_idletasks()
        self.resize_window_to_image(*DEFAULT_IMAGE_RESOLUTION)
        self.generate_image()

        self.root.after(60, self._poll_image_result)
        self.root.after(80, self._poll_voxel3d_result)
        self.root.after(80, self._poll_video_result)
        self.root.after(80, self._poll_gif_result)
        self.root.after(100, self._poll_batch_result)
        self.root.after(100, self._poll_animation_result)

    def _toggle_video_controls(self, frame, button):
        """Show or hide advanced settings, then refit the preview workspace."""
        if frame.winfo_manager():
            frame.pack_forget()
            button.configure(text="＋  Advanced Animation & Export Settings")
        else:
            frame.pack(fill="x", padx=10, pady=(4, 6), after=button)
            button.configure(text="−  Hide Advanced Settings")
        # The drawer consumes vertical space from the preview canvas. Refit the
        # horizontal window width so the preview remains aspect-matched either
        # way, without changing the selected output or export dimensions.
        try:
            self.root.update_idletasks()
            self.resize_window_to_image(
                int(self.width_var.get()), int(self.height_var.get())
            )
        except (tk.TclError, TypeError, ValueError):
            pass

    def _configure_studio_styles(self):
        """Apply a restrained RPG Studio visual system on top of ttkbootstrap."""
        try:
            colors = self.theme_style.colors
            configure = getattr(self.theme_style, "configure", None)
            if not callable(configure):
                return
            configure("StudioHeader.TLabel", font=("Segoe UI", 17, "bold"), foreground=colors.fg)
            configure("StudioLogo.TLabel", font=("Segoe UI", 26, "bold"), foreground="#62D6F2")
            configure("StudioEyebrow.TLabel", font=("Segoe UI", 8, "bold"), foreground=colors.secondary)
            configure("StudioSection.TLabel", font=("Segoe UI", 8, "bold"), foreground="#69CFEA")
            configure("StudioField.TLabel", font=("Segoe UI", 9, "bold"), foreground=colors.fg, background=colors.inputbg)
            configure("StudioMuted.TLabel", font=("Segoe UI", 8), foreground=colors.secondary, background=colors.bg)
            configure("StudioCardMuted.TLabel", font=("Segoe UI", 8), foreground=colors.secondary, background=colors.inputbg)
            configure("StudioValue.TLabel", font=("Segoe UI", 9, "bold"), foreground="#69CFEA", background=colors.inputbg)
            configure("StudioRailFooter.TLabel", font=("Segoe UI", 8), foreground=colors.secondary)
            configure("StudioStatus.TLabel", font=("Segoe UI", 8), foreground=colors.secondary)
            configure("StudioStatusPill.TLabel", font=("Segoe UI", 8, "bold"), foreground="#78D6B0", padding=(9, 4))
            configure("StudioWarning.TLabel", font=("Segoe UI", 8), foreground=getattr(colors, "warning", colors.secondary))
            configure(
                "StudioCard.TLabelframe", padding=8, background=colors.inputbg,
                bordercolor=colors.border, lightcolor=colors.border, darkcolor=colors.border,
            )
            configure(
                "StudioCard.TLabelframe.Label", font=("Segoe UI", 9, "bold"),
                foreground=colors.fg, background=colors.inputbg,
            )
            configure("StudioCardContent.TFrame", background=colors.inputbg)
            configure("StudioCard.TCheckbutton", background=colors.inputbg, foreground=colors.fg)
            configure("StudioPreview.TFrame", relief="solid", borderwidth=1, background="#111923")
            configure("StudioSidebar.TFrame", relief="flat", background=colors.bg)
            configure(
                "StudioPrimary.TButton", font=("Segoe UI", 10, "bold"), padding=(14, 10),
                background="#147C99", foreground="#F4FBFF", bordercolor="#147C99",
            )
            configure(
                "StudioSecondary.TButton", font=("Segoe UI", 9, "bold"), padding=(12, 10),
                background="#26384A", foreground="#E8F1F7", bordercolor="#354B60",
            )
            configure(
                "StudioUtility.TButton", font=("Segoe UI", 9), padding=(10, 9),
                background=colors.inputbg, foreground=colors.fg,
            )
            configure(
                "StudioDanger.TButton", font=("Segoe UI", 9, "bold"), padding=(10, 9),
                background="#713C49", foreground="#FFF5F6", bordercolor="#713C49",
            )
            configure(
                "StudioNav.TButton", font=("Segoe UI", 9, "bold"), padding=(9, 10),
                anchor="w", background=colors.bg, foreground=colors.fg,
            )
            configure(
                "StudioNavActive.TButton", font=("Segoe UI", 9, "bold"), padding=(9, 10),
                anchor="w", background="#173746", foreground="#77DDF6",
                bordercolor="#24556B",
            )
            configure(
                "StudioDrawer.TButton", font=("Segoe UI", 9, "bold"), padding=(8, 7),
                anchor="w", background=colors.inputbg, foreground=colors.fg,
            )
            map_style = getattr(self.theme_style, "map", None)
            if callable(map_style):
                map_style("StudioPrimary.TButton", background=[("pressed", "#105F78"), ("active", "#2094B3")])
                map_style("StudioSecondary.TButton", background=[("pressed", "#1D2B3B"), ("active", "#304B62")])
                map_style("StudioNav.TButton", background=[("pressed", colors.inputbg), ("active", colors.inputbg)])

            # Give every ttk button a tactile, raised bevel.  The Clam-based
            # ttk elements used by ttkbootstrap expose lightcolor/darkcolor
            # and bordercolor, which paint the upper-left highlight and the
            # lower-right shadow.  Pressing a button reverses the relief so it
            # visibly sinks instead of only changing its fill color.
            def blend_hex(base, target, amount, fallback):
                try:
                    value = str(base).lstrip("#")
                    other = str(target).lstrip("#")
                    if len(value) != 6 or len(other) != 6:
                        return fallback
                    rgb = [int(value[i:i + 2], 16) for i in (0, 2, 4)]
                    dst = [int(other[i:i + 2], 16) for i in (0, 2, 4)]
                    mixed = [round(a * (1.0 - amount) + b * amount) for a, b in zip(rgb, dst)]
                    return "#{:02X}{:02X}{:02X}".format(*mixed)
                except (TypeError, ValueError):
                    return fallback

            def add_raised_depth(style_name, background, border=None, width=2):
                border_color = border or blend_hex(background, "#FFFFFF", 0.14, "#66717C")
                highlight = blend_hex(background, "#FFFFFF", 0.48, "#AAB4BE")
                shadow = blend_hex(background, "#000000", 0.48, "#252B32")
                configure(
                    style_name,
                    relief="raised",
                    borderwidth=width,
                    bordercolor=border_color,
                    lightcolor=highlight,
                    darkcolor=shadow,
                    focusthickness=1,
                )
                if callable(map_style):
                    map_style(
                        style_name,
                        relief=[("pressed", "sunken"), ("disabled", "flat")],
                        bordercolor=[("pressed", shadow), ("active", highlight)],
                        lightcolor=[("pressed", shadow), ("active", blend_hex(background, "#FFFFFF", 0.60, highlight))],
                        darkcolor=[("pressed", highlight), ("active", shadow)],
                    )

            # Also style the base class so utility buttons created without an
            # explicit Studio style receive the same dimensional treatment.
            add_raised_depth("TButton", colors.inputbg, getattr(colors, "border", None), width=2)
            add_raised_depth("StudioPrimary.TButton", "#147C99", "#0B5267", width=3)
            add_raised_depth("StudioSecondary.TButton", "#26384A", "#152434", width=3)
            add_raised_depth("StudioUtility.TButton", colors.inputbg, getattr(colors, "border", None), width=2)
            add_raised_depth("StudioDanger.TButton", "#713C49", "#48232D", width=3)
            add_raised_depth("StudioNav.TButton", colors.bg, getattr(colors, "border", None), width=2)
            add_raised_depth("StudioNavActive.TButton", "#173746", "#24556B", width=3)
            add_raised_depth("StudioDrawer.TButton", colors.inputbg, getattr(colors, "border", None), width=2)
        except Exception:
            # A custom or older ttkbootstrap theme must never block startup.
            pass

    def _create_menu(self):
        """Create the RPG Studio header and the existing application menus."""
        self.menu_bar = ttk.Frame(self.root, padding=(16, 9, 16, 8))
        self.menu_bar.pack(fill="x")
        brand = ttk.Frame(self.menu_bar)
        brand.pack(side="left", fill="x", expand=True)
        ttk.Label(brand, text="RPG STUDIO", style="StudioHeader.TLabel").pack(side="left")
        ttk.Label(
            brand, text="  /  RANDOM PIXEL GENERATOR", style="StudioEyebrow.TLabel"
        ).pack(side="left", padx=(8, 0), pady=(5, 0))

        self.fractal_tools_menu = tk.Menu(self.root, tearoff=0)
        self.fractal_tools_menu.add_command(
            label="Save Current View as Bookmark...", command=self.save_current_bookmark
        )
        self.fractal_tools_menu.add_command(
            label="Manage Fractal Bookmarks...", command=self.manage_bookmarks_dialog
        )
        self.fractal_tools_menu.add_separator()
        self.fractal_tools_menu.add_command(
            label="Undo Navigation     Ctrl+Z", command=self.undo_fractal_navigation
        )
        self.fractal_tools_menu.add_command(
            label="Redo Navigation     Ctrl+Y", command=self.redo_fractal_navigation
        )
        self.fractal_tools_menu.add_separator()
        self.fractal_tools_menu.add_command(
            label="Open Fractal Gallery...", command=self.open_fractal_gallery
        )
        self.fractal_tools_menu.add_checkbutton(
            label="Automatically Save New Fractals to Gallery",
            variable=self.gallery_auto_save_var,
            command=self._save_gallery_auto_save_preference,
        )
        self.fractal_tools_menu.add_command(
            label="Edit Color Palettes...", command=self.open_palette_editor
        )
        self.fractal_tools_menu.add_separator()
        self.fractal_tools_menu.add_command(
            label="Fractal Animation Studio...", command=self.open_fractal_animation_studio,
        )

        self.palette_menu = tk.Menu(self.root, tearoff=0)
        self.palette_menu.add_command(label="Edit Low-Bit Palettes...", command=self.open_low_bit_palette_editor)
        self.palette_menu.add_command(label="Reset Low-Bit Palettes to Defaults", command=self.reset_low_bit_palettes)
        self._native_theme_menus = [self.fractal_tools_menu, self.palette_menu]
        self.themes_menu = tk.Menu(self.root, tearoff=0)
        self._native_theme_menus = [self.fractal_tools_menu, self.palette_menu, self.themes_menu]
        for family_label, family_name in THEME_FAMILIES:
            family_menu = tk.Menu(self.themes_menu, tearoff=0)
            for mode in THEME_MODES:
                theme_name = f"{family_name}-{mode}"
                family_menu.add_radiobutton(
                    label=f"{family_label} {mode.title()}", variable=self.theme_var,
                    value=theme_name,
                    command=lambda selected=theme_name: self.apply_theme(selected),
                )
            self.themes_menu.add_cascade(label=family_label, menu=family_menu)
            self._native_theme_menus.append(family_menu)

        self.fractal_tools_menu_button = ttk.Menubutton(
            self.menu_bar, text="Fractal Tools", menu=self.fractal_tools_menu
        )
        self.themes_menu_button = ttk.Menubutton(
            self.menu_bar, text="Themes", menu=self.themes_menu
        )
        self.palette_menu_button = ttk.Menubutton(
            self.menu_bar, text="Palettes", menu=self.palette_menu
        )
        self.about_menu = tk.Menu(self.root, tearoff=0)
        self._native_theme_menus.append(self.about_menu)
        self.about_menu.add_command(label="RPG Studio V1.8.49", command=self.show_about)
        self.about_menu_button = ttk.Menubutton(
            self.menu_bar, text="About", menu=self.about_menu
        )
        self.about_menu_button.pack(side="right")
        self.themes_menu_button.pack(side="right", padx=(0, 7))
        self.palette_menu_button.pack(side="right", padx=(0, 7))
        self.fractal_tools_menu_button.pack(side="right", padx=(0, 7))
        self.root.bind("<Control-z>", lambda _event: self.undo_fractal_navigation())
        self.root.bind("<Control-y>", lambda _event: self.redo_fractal_navigation())
        self._apply_classic_widget_theme()

    def _apply_classic_widget_theme(self):
        """Bring non-ttk Tk widgets and native menus into the active palette."""
        if not hasattr(self, "theme_style"):
            return
        colors = self.theme_style.colors
        try:
            self.root.configure(background=colors.bg)
        except tk.TclError:
            pass

        for menu in getattr(self, "_native_theme_menus", ()):
            try:
                menu.configure(
                    background=colors.bg,
                    foreground=colors.fg,
                    activebackground=colors.selectbg,
                    activeforeground=colors.selectfg,
                    disabledforeground=colors.secondary,
                    selectcolor=colors.primary,
                    borderwidth=0,
                    relief="flat",
                )
            except tk.TclError:
                pass

        # Refresh custom Canvas-based GIF toggles along with the ttk theme.
        for attribute_name in ("gif_fps_switch", "animation_gif_fps_switch"):
            switch = getattr(self, attribute_name, None)
            if switch is not None:
                try:
                    if switch.winfo_exists():
                        switch.set_theme_colors(colors)
                except tk.TclError:
                    pass

        # Classic Tk Scale widgets are used for the long pixel/video/GIF sliders.
        for attribute_name in (
            "pixel_size_scale",
            "duration_scale",
            "fps_scale",
            "gif_duration_scale",
            "rotation_scale",
        ):
            scale = getattr(self, attribute_name, None)
            if scale is not None:
                try:
                    scale.configure(
                        background=colors.bg,
                        foreground=colors.fg,
                        troughcolor=colors.inputbg,
                        activebackground=colors.primary,
                        highlightbackground=colors.bg,
                        highlightcolor=colors.primary,
                        disabledforeground=colors.secondary,
                        borderwidth=0,
                        relief="flat",
                    )
                except tk.TclError:
                    pass

        canvas = getattr(self, "canvas", None)
        if canvas is not None:
            try:
                canvas.configure(
                    background=getattr(self, "preview_canvas_bg", "#111923"),
                    highlightbackground=colors.border,
                    highlightcolor=colors.border,
                )
            except tk.TclError:
                pass

        project_link = getattr(self, "project_link", None)
        if project_link is not None:
            try:
                project_link.configure(
                    background=colors.bg,
                    foreground=colors.primary,
                    activebackground=colors.bg,
                    activeforeground=colors.info,
                )
            except tk.TclError:
                pass

    def apply_theme(self, theme_name=None):
        """Apply one of the 30 built-in ttkbootstrap themes and remember it."""
        theme_name = theme_name or self.theme_var.get()
        if theme_name not in BUILTIN_THEME_NAMES:
            messagebox.showerror(
                "Unknown theme", f"The theme {theme_name!r} is not available."
            )
            self.theme_var.set(self.current_theme)
            return False

        previous_theme = self.current_theme
        try:
            self.theme_style.theme_use(theme_name)
            self.current_theme = theme_name
            self.theme_var.set(theme_name)
            self._configure_studio_styles()
            self._sync_rotation_direction_control_height()
            self._apply_classic_widget_theme()
            save_theme_preference(theme_name, self.theme_preference_path)
            return True
        except Exception as exc:
            # Roll back the radio-menu state if a theme cannot be applied.
            try:
                self.theme_style.theme_use(previous_theme)
            except Exception:
                pass
            self.current_theme = previous_theme
            self.theme_var.set(previous_theme)
            self._apply_classic_widget_theme()
            messagebox.showerror(
                "Theme change failed",
                f"Could not apply {theme_name}.\n\n{exc}",
            )
            return False

    def show_about(self):
        """Display the app version and a clickable link to its GitHub project."""
        dialog = tk.Toplevel(self.root)
        dialog.title("About")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        colors = self.theme_style.colors
        dialog.configure(background=colors.bg)

        content = ttk.Frame(dialog, padding=(20, 16))
        content.pack(fill="both", expand=True)

        ttk.Label(
            content,
            text="RPG Studio V1.8.49",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="center", pady=(0, 10))

        ttk.Label(content, text="GitHub repository:").pack(anchor="w")
        project_link = tk.Label(
            content,
            text=PROJECT_URL,
            fg=colors.primary,
            bg=colors.bg,
            activeforeground=colors.info,
            activebackground=colors.bg,
            cursor="hand2",
            font=("Segoe UI", 9, "underline"),
            takefocus=True,
        )
        project_link.pack(anchor="w", pady=(2, 10))
        self.project_link = project_link
        project_link.bind("<Button-1>", lambda _event: self.open_project_page())
        project_link.bind("<Return>", lambda _event: self.open_project_page())
        project_link.bind("<space>", lambda _event: self.open_project_page())

        ttk.Label(content, text="itch.io page:").pack(anchor="w")
        itch_link = tk.Label(
            content,
            text=ITCH_URL,
            fg=colors.primary,
            bg=colors.bg,
            activeforeground=colors.info,
            activebackground=colors.bg,
            cursor="hand2",
            font=("Segoe UI", 9, "underline"),
            takefocus=True,
        )
        itch_link.pack(anchor="w", pady=(2, 14))
        self.itch_link = itch_link
        itch_link.bind("<Button-1>", lambda _event: self.open_itch_page())
        itch_link.bind("<Return>", lambda _event: self.open_itch_page())
        itch_link.bind("<space>", lambda _event: self.open_itch_page())

        ttk.Button(content, text="OK", command=dialog.destroy).pack(anchor="e")

        # Center the About window over the main application window.
        dialog.update_idletasks()
        width = dialog.winfo_reqwidth()
        height = dialog.winfo_reqheight()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
        dialog.geometry(f"+{max(0, x)}+{max(0, y)}")
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.grab_set()
        project_link.focus_set()

    @staticmethod
    def open_project_page():
        """Open the project's GitHub repository in the default browser."""
        try:
            opened = webbrowser.open_new_tab(PROJECT_URL)
        except Exception as exc:
            messagebox.showerror(
                "Unable to open link",
                f"Could not open the GitHub project page.\n\n{exc}",
            )
            return False
        if not opened:
            messagebox.showwarning(
                "Unable to open link",
                "Your default web browser could not be opened.",
            )
            return False
        return True

    @staticmethod
    def open_itch_page():
        """Open the RPG Studio itch.io download page in the default browser."""
        try:
            opened = webbrowser.open_new_tab(ITCH_URL)
        except Exception as exc:
            messagebox.showerror(
                "Unable to open link",
                f"Could not open the itch.io page.\n\n{exc}",
            )
            return False
        if not opened:
            messagebox.showwarning(
                "Unable to open link",
                "Your default web browser could not be opened.",
            )
            return False
        return True

    def read_settings(self):
        try:
            width = int(self.width_var.get())
            height = int(self.height_var.get())
            depth = int(self.depth_var.get())
            pixel_size = int(self.pixel_size_var.get())
            if not 1 <= depth <= 24:
                raise ValueError("Color depth must be between 1 and 24 bits.")
            if not 1 <= pixel_size <= 32:
                raise ValueError("Pixel size must be between 1x1 and 32x32.")
            if width <= 0 or height <= 0:
                raise ValueError("Width and height must be positive.")
            if (
                width > IMAGE_MAX_SIDE
                or height > IMAGE_MAX_SIDE
                or width * height > IMAGE_MAX_PIXELS
            ):
                raise ValueError(
                    "Maximum is 20,000 pixels per side and 100 million total pixels."
                )
            return width, height, depth, pixel_size
        except ValueError as exc:
            messagebox.showerror("Invalid settings", str(exc))
            return None

    def _on_resolution_change(self, _event=None):
        """Apply a resolution preset, resize the window, and regenerate the image."""
        if (self.is_generating or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return
        try:
            width, height = normalize_image_resolution(self.resolution_var.get())
        except ValueError as exc:
            messagebox.showerror("Invalid resolution", str(exc))
            self.resolution_var.set(DEFAULT_IMAGE_RESOLUTION_LABEL)
            width, height = DEFAULT_IMAGE_RESOLUTION

        self.width_var.set(str(width))
        self.height_var.set(str(height))

        # Apply changes only to the selected workspace. If its content is not
        # currently displayed, keep the existing preview untouched and use the
        # new dimensions on the next explicit Generate action.
        active_workspace = getattr(
            self, "_active_generator_workspace", self.current_image_type
        )
        if active_workspace == "3d":
            if self.current_image_type == "3d":
                self.generate_3d_pixels()
            else:
                self.status_var.set(
                    "Resolution saved for 3D Pixel Generation. Click Generate 3D Pixels to render it."
                )
        elif active_workspace == "fractal":
            if self.current_image_type == "fractal":
                self._render_fractal_view(self.current_fractal_view_state)
            else:
                self.status_var.set(
                    "Resolution saved for Fractal Generator. Click Generate Fractal to render it."
                )
        elif self.current_image_type == "random":
            self.generate_image()
        else:
            self.status_var.set(
                "Resolution saved for Random Pixel Generator. Click Generate Pixels to render it."
            )

    def _render_fractal_view(self, view_state):
        """Re-render the current fractal using the supplied saved viewport."""
        if self.current_image_type != "fractal" or not isinstance(view_state, dict):
            return
        self._start_image_generation(
            "fractal",
            fractal_type=str(view_state.get("fractal_type", self.current_fractal_type)),
            fractal_view_state=dict(view_state),
        )

    def _commit_fractal_view(self, view_state, render=True):
        """Append a user navigation/palette change to the undo history."""
        if not isinstance(view_state, dict):
            return
        state = dict(view_state)
        if self.fractal_history_index >= 0:
            self.fractal_history = self.fractal_history[:self.fractal_history_index + 1]
        self.fractal_history.append(state)
        if len(self.fractal_history) > MAX_FRACTAL_HISTORY:
            self.fractal_history = self.fractal_history[-MAX_FRACTAL_HISTORY:]
        self.fractal_history_index = len(self.fractal_history) - 1
        self.current_fractal_view_state = state
        if render:
            self._render_fractal_view(state)
        self._update_navigation_menu_state()

    def _reset_fractal_history(self, view_state):
        self.fractal_history = [dict(view_state)] if isinstance(view_state, dict) else []
        self.fractal_history_index = 0 if self.fractal_history else -1
        self.current_fractal_view_state = dict(view_state) if isinstance(view_state, dict) else None
        self._update_navigation_menu_state()

    def _update_navigation_menu_state(self):
        menu = getattr(self, "fractal_tools_menu", None)
        if menu is None:
            return
        try:
            has_fractal = (
                getattr(self, "current_image_type", None) == "fractal"
                and isinstance(getattr(self, "current_fractal_view_state", None), dict)
            )
            undo_enabled = has_fractal and self.fractal_history_index > 0
            redo_enabled = has_fractal and 0 <= self.fractal_history_index < len(self.fractal_history) - 1
            # Menu order: bookmark, manager, separator, undo, redo.
            menu.entryconfigure(0, state="normal" if has_fractal else "disabled")
            menu.entryconfigure(3, state="normal" if undo_enabled else "disabled")
            menu.entryconfigure(4, state="normal" if redo_enabled else "disabled")
        except tk.TclError:
            pass

    def undo_fractal_navigation(self):
        if (self.current_image_type != "fractal" or self.is_generating
                or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return
        if self.fractal_history_index > 0:
            self.fractal_history_index -= 1
            state = dict(self.fractal_history[self.fractal_history_index])
            self.current_fractal_type = state.get("fractal_type", self.current_fractal_type)
            self.fractal_type_var.set(self.current_fractal_type)
            self.current_image_type = "fractal"
            self.current_fractal_view_state = state
            self._render_fractal_view(state)
            self._update_navigation_menu_state()

    def redo_fractal_navigation(self):
        if (self.current_image_type != "fractal" or self.is_generating
                or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return
        if self.fractal_history_index < len(self.fractal_history) - 1:
            self.fractal_history_index += 1
            state = dict(self.fractal_history[self.fractal_history_index])
            self.current_fractal_type = state.get("fractal_type", self.current_fractal_type)
            self.fractal_type_var.set(self.current_fractal_type)
            self.current_image_type = "fractal"
            self.current_fractal_view_state = state
            self._render_fractal_view(state)
            self._update_navigation_menu_state()

    def reset_fractal_view(self):
        """Return to the randomized starting view for the current fractal."""
        if (
            self.current_image_type != "fractal"
            or not isinstance(self.current_fractal_view_state, dict)
            or self.is_generating
            or self.is_exporting_video
            or self.is_exporting_gif
            or self.is_batch_generating
            or self.is_exporting_animation
            or getattr(self, "is_exporting_audio", False)
        ):
            return
        self._commit_fractal_view(reset_fractal_view_state(self.current_fractal_view_state))

    def _set_pixel_interaction_hint_visible(self, image_type):
        """Keep a fixed-height help footer while changing workspace guidance."""
        hint = getattr(self, "pixel_interaction_hint", None)
        if hint is None:
            return
        if image_type == "fractal":
            help_text = "Mouse wheel: zoom   ·   Left-drag: pan   ·   Right-drag: rotate around cursor"
        elif image_type == "3d":
            help_text = "Mouse wheel: zoom   ·   Left-drag: pan   ·   Right-drag: rotate X / Y / Z"
        else:
            help_text = "Mouse wheel: pixel doubling   ·   Left-drag: pan   ·   Right-drag: rotate"
        try:
            if hint.winfo_manager() != "pack":
                hint.pack(fill="x", before=self.status_label)
            if hint.cget("text") != help_text:
                hint.configure(text=help_text)
            if self._window_geometry_initialized:
                self.root.update_idletasks()
        except (tk.TclError, TypeError, ValueError):
            pass
    def _preview_coordinates(self, x, y):
        """Convert canvas coordinates to normalized image coordinates."""
        bounds = self.preview_bounds
        if not bounds:
            return None
        left, top, width, height = bounds
        if x < left or y < top or x > left + width - 1 or y > top + height - 1:
            return None
        return (
            min(1.0, max(0.0, (float(x) - left) / max(1, width - 1))),
            min(1.0, max(0.0, (float(y) - top) / max(1, height - 1))),
        )

    def _on_fractal_pan_start(self, event):
        if getattr(self, "current_image_type", None) == "3d":
            return self._on_voxel3d_pan_start(event)
        image_type = getattr(self, "current_image_type", "random")
        is_fractal = (
            image_type == "fractal"
            and isinstance(getattr(self, "current_fractal_view_state", None), dict)
        )
        is_random = image_type == "random" and getattr(self, "base_image", None) is not None
        if (
            not (is_fractal or is_random)
            or self.is_generating
            or self.is_exporting_video
            or self.is_exporting_gif
            or self.is_batch_generating
            or self.is_exporting_animation
            or getattr(self, "is_exporting_audio", False)
        ):
            return
        if self._preview_coordinates(event.x, event.y) is None:
            return
        self._pan_drag = {
            "image_type": image_type,
            "start_x": int(event.x),
            "start_y": int(event.y),
            "last_x": int(event.x),
            "last_y": int(event.y),
            "view_state": (
                dict(self.current_fractal_view_state)
                if is_fractal else None
            ),
            "bounds": tuple(self.preview_bounds),
        }
        try:
            self.canvas.configure(cursor="fleur")
        except tk.TclError:
            pass

    def _on_fractal_pan_motion(self, event):
        # In 3D mode Button-1 is exclusively a pan gesture. Never fall through
        # to the legacy 2D interaction state, which may be stale after a
        # workspace switch and otherwise makes the left button appear to rotate.
        if getattr(self, "current_image_type", None) == "3d":
            if getattr(self, "_voxel3d_pan_drag", None) is not None:
                return self._on_voxel3d_pan_motion(event)
            return "break"
        if getattr(self, "_voxel3d_pan_drag", None) is not None:
            self._voxel3d_pan_drag = None
            return "break"
        if self._pan_drag is None:
            return
        delta_x = int(event.x) - self._pan_drag["last_x"]
        delta_y = int(event.y) - self._pan_drag["last_y"]
        if delta_x or delta_y:
            self.canvas.move("preview_image", delta_x, delta_y)
            self._pan_drag["last_x"] = int(event.x)
            self._pan_drag["last_y"] = int(event.y)
            if self._pan_drag.get("image_type") == "random":
                self.status_var.set(
                    "Moving random image — release to fill exposed areas with fresh pixels..."
                )
            else:
                self.status_var.set(
                    "Panning fractal — release the mouse to render this area..."
                )

    def _on_fractal_pan_end(self, event):
        if getattr(self, "current_image_type", None) == "3d":
            if getattr(self, "_voxel3d_pan_drag", None) is not None:
                return self._on_voxel3d_pan_end(event)
            return "break"
        if getattr(self, "_voxel3d_pan_drag", None) is not None:
            self._voxel3d_pan_drag = None
            return "break"
        if self._pan_drag is None:
            return
        drag = self._pan_drag
        self._pan_drag = None
        try:
            self.canvas.configure(cursor="")
        except tk.TclError:
            pass
        delta_x = int(event.x) - drag["start_x"]
        delta_y = int(event.y) - drag["start_y"]
        if abs(delta_x) + abs(delta_y) < 3:
            self.show_preview()
            return
        _left, _top, display_width, display_height = drag["bounds"]
        if drag.get("image_type") == "random":
            if self.base_image is None or self.current_depth is None:
                self.show_preview()
                return
            source_width, source_height = self.base_image.size
            scale_x = display_width / max(1, source_width)
            scale_y = display_height / max(1, source_height)
            block_size = max(1, int(self.pixel_size_var.get()))
            source_dx = int(round((delta_x / max(scale_x, 1e-12)) / block_size)) * block_size
            source_dy = int(round((delta_y / max(scale_y, 1e-12)) / block_size)) * block_size
            if source_dx == 0 and source_dy == 0:
                self.show_preview()
                return
            try:
                raw_source = getattr(self, "_random_unmodified_base_image", None)
                if isinstance(raw_source, Image.Image):
                    raw_source = pan_random_image(
                        raw_source, source_dx, source_dy, self.current_depth
                    )
                    self._random_unmodified_base_image = raw_source
                    self.base_image = apply_live_black_pixel_distribution(
                        raw_source,
                        self.black_pixel_percent_var.get() if hasattr(self, "black_pixel_percent_var") else 0,
                        pixel_size=getattr(self, "_random_black_pixel_block_size", 1),
                        depth=self.current_depth,
                    )
                else:
                    self.base_image = pan_random_image(
                        self.base_image, source_dx, source_dy, self.current_depth
                    )
                    self._random_unmodified_base_image = self.base_image.copy()
                self._pixelated_preview_cache = None
                self._refresh_image_preview()
                self.status_var.set(
                    "Random image moved; newly exposed areas were filled with fresh random pixels."
                )
            except Exception as exc:
                self.show_preview()
                self.status_var.set(f"Could not pan random image: {exc}")
            return

        view_state = pan_fractal_view(
            drag["view_state"], delta_x, delta_y,
            display_width, display_height,
        )
        self._commit_fractal_view(view_state)

    def _on_cursor_rotation_start(self, event):
        """Begin right-button rotation around the cursor's position on the image."""
        if getattr(self, "current_image_type", None) == "3d":
            return self._on_voxel3d_rotation_start(event)
        image_type = getattr(self, "current_image_type", "random")
        has_image = getattr(self, "base_image", None) is not None
        if image_type not in ("random", "fractal") or not has_image:
            return "break"
        if (
            getattr(self, "is_generating", False)
            or getattr(self, "is_exporting_video", False)
            or getattr(self, "is_exporting_gif", False)
            or getattr(self, "is_batch_generating", False)
            or getattr(self, "is_exporting_animation", False)
            or getattr(self, "is_exporting_audio", False)
        ):
            return "break"
        ratios = self._preview_coordinates(event.x, event.y)
        if ratios is None:
            return "break"
        self._cursor_rotation_drag = {
            "start_x": int(event.x),
            "pivot_x": float(ratios[0]),
            "pivot_y": float(ratios[1]),
            "base_operations": tuple(getattr(self, "_cursor_rotation_operations", ())),
            "angle": 0,
        }
        try:
            self.canvas.configure(cursor="crosshair")
        except tk.TclError:
            pass
        return "break"

    def _on_cursor_rotation_motion(self, event):
        """Handle Button-3 rotation without allowing Button-1 pan to enter it."""
        if getattr(self, "current_image_type", None) == "3d":
            if getattr(self, "_voxel3d_rotation_drag", None) is not None:
                return self._on_voxel3d_rotation_motion(event)
            return "break"
        if getattr(self, "_voxel3d_rotation_drag", None) is not None:
            self._voxel3d_rotation_drag = None
            return "break"
        drag = getattr(self, "_cursor_rotation_drag", None)
        if drag is None:
            return "break"
        horizontal_pixels = int(event.x) - drag["start_x"]
        # int() truncates toward zero, giving symmetric left/right behavior.
        angle = int(horizontal_pixels / 10) * 10
        if angle != drag["angle"]:
            drag["angle"] = angle
            self._refresh_image_preview()
            if angle:
                direction = "clockwise" if angle > 0 else "counterclockwise"
                self.status_var.set(
                    f"Cursor rotation: {abs(angle)}° {direction}. "
                    "The screen mask remains fixed."
                )
        return "break"

    def _on_cursor_rotation_end(self, event):
        """Commit Button-3 rotation; 3D Button-1 gestures never reach this path."""
        if getattr(self, "current_image_type", None) == "3d":
            if getattr(self, "_voxel3d_rotation_drag", None) is not None:
                return self._on_voxel3d_rotation_end(event)
            return "break"
        if getattr(self, "_voxel3d_rotation_drag", None) is not None:
            self._voxel3d_rotation_drag = None
            return "break"
        drag = getattr(self, "_cursor_rotation_drag", None)
        if drag is None:
            return "break"
        # Include the final release coordinate even if Tk did not deliver a
        # motion event for the last few pixels.
        self._on_cursor_rotation_motion(event)
        drag = self._cursor_rotation_drag
        self._cursor_rotation_drag = None
        try:
            self.canvas.configure(cursor="")
        except tk.TclError:
            pass
        if drag and drag["angle"]:
            self._cursor_rotation_operations = list(drag["base_operations"])
            self._cursor_rotation_operations.append(
                (drag["angle"], drag["pivot_x"], drag["pivot_y"])
            )
            self._refresh_image_preview()
            self.status_var.set(
                f"Image rotated {abs(drag['angle'])}° "
                f"{'clockwise' if drag['angle'] > 0 else 'counterclockwise'} "
                "around the cursor. Screen shape was not rotated."
            )
        elif drag:
            self._refresh_image_preview()
        return "break"

    def _active_cursor_rotation_operations(self):
        operations = list(getattr(self, "_cursor_rotation_operations", ()))
        drag = getattr(self, "_cursor_rotation_drag", None)
        if drag and drag.get("angle"):
            operations = list(drag.get("base_operations", operations))
            operations.append((drag["angle"], drag["pivot_x"], drag["pivot_y"]))
        return operations

    def _zoom_fractal_at(self, x, y, zoom_factor):
        if (
            self.current_image_type != "fractal"
            or not isinstance(self.current_fractal_view_state, dict)
            or self.is_generating
            or self.is_exporting_video
            or self.is_exporting_gif
            or self.is_batch_generating
            or self.is_exporting_animation
            or getattr(self, "is_exporting_audio", False)
        ):
            return "break"
        ratios = self._preview_coordinates(x, y)
        if ratios is None:
            return "break"
        _left, _top, display_width, display_height = self.preview_bounds
        if self.base_image is None:
            return "break"
        view_state = zoom_fractal_view(
            self.current_fractal_view_state,
            ratios[0], ratios[1], zoom_factor,
            self.base_image.width, self.base_image.height,
        )
        if view_state["horizontal_span"] != self.current_fractal_view_state["horizontal_span"]:
            self._commit_fractal_view(view_state)
        return "break"

    def _adjust_pixel_size_from_mousewheel(self, x, y, steps):
        """Adjust pixel doubling when the wheel is used over a random-image preview.

        The preview bounds check is intentional: scrolling over the empty canvas
        area must not change the pixel size. Fractal mode keeps its existing
        cursor-centered zoom behavior in the mouse-wheel handlers below.
        """
        if self.current_image_type != "random":
            return None
        if self._preview_coordinates(x, y) is None:
            return "break"
        if (
            getattr(self, "is_generating", False)
            or getattr(self, "is_exporting_video", False)
            or getattr(self, "is_exporting_gif", False)
            or getattr(self, "is_batch_generating", False)
            or getattr(self, "is_exporting_animation", False)
            or getattr(self, "is_exporting_audio", False)
        ):
            return "break"

        current_size = int(self.pixel_size_var.get())
        new_size = max(1, min(32, current_size + int(steps)))
        if new_size != current_size:
            self.pixel_size_var.set(new_size)
            # Reuse the same live-preview refresh path as the existing slider.
            self._on_pixel_size_change()
        return "break"

    def _on_fractal_mousewheel(self, event):
        if getattr(self, "current_image_type", None) == "3d":
            return self._on_3d_voxel_mousewheel(event)
        delta = int(getattr(event, "delta", 0))
        if delta == 0:
            return "break"

        # In Render Pixel mode, the wheel changes pixel doubling instead of
        # fractal zoom. One wheel notch changes the size by one step; high-
        # resolution wheels may report multiple 120-unit notches at once.
        if self.current_image_type == "random":
            wheel_steps = max(1, int(round(abs(delta) / 120.0)))
            return self._adjust_pixel_size_from_mousewheel(
                event.x, event.y, wheel_steps if delta > 0 else -wheel_steps
            )

        steps = max(0.25, min(4.0, abs(delta) / 120.0))
        zoom_factor = 1.25 ** steps if delta > 0 else 1.0 / (1.25 ** steps)
        return self._zoom_fractal_at(event.x, event.y, zoom_factor)

    def _on_fractal_mousewheel_linux(self, event):
        if getattr(self, "current_image_type", None) == "3d":
            factor = 1.1 if int(getattr(event, "num", 0)) == 4 else 1.0 / 1.1
            return self._zoom_voxel3d(event.x, event.y, factor)
        if self.current_image_type == "random":
            wheel_steps = 1 if int(getattr(event, "num", 0)) == 4 else -1
            return self._adjust_pixel_size_from_mousewheel(
                event.x, event.y, wheel_steps
            )
        zoom_factor = 1.25 if int(getattr(event, "num", 0)) == 4 else 1.0 / 1.25
        return self._zoom_fractal_at(event.x, event.y, zoom_factor)

    def _on_fractal_type_change(self, _event=None):
        """Regenerate immediately when switching type while a fractal is shown."""
        selected = self.fractal_type_var.get()
        if selected not in FRACTAL_TYPE_OPTIONS:
            self.fractal_type_var.set(DEFAULT_FRACTAL_TYPE)
            return
        if (
            self.current_image_type == "fractal"
            and not self.is_generating
            and not self.is_exporting_video
            and not self.is_exporting_gif
        ):
            self.generate_fractal()

    def _on_rendering_mode_change(self, _event=None):
        """Persist the selected engine and refresh the current fractal if needed."""
        selected = self.rendering_mode_var.get()
        if selected not in RENDERING_MODE_OPTIONS:
            self.rendering_mode_var.set(DEFAULT_RENDERING_MODE)
            selected = DEFAULT_RENDERING_MODE
        try:
            save_rendering_mode_preference(
                selected, self.rendering_mode_preference_path
            )
        except OSError as exc:
            self.status_var.set(f"Could not save rendering preference: {exc}")
        if (
            self.current_image_type == "fractal"
            and not self.is_generating
            and not self.is_exporting_video
            and not self.is_exporting_gif
        ):
            self._render_fractal_view(self.current_fractal_view_state)

    def show_pixel_workspace(self):
        """Select the Random Pixel workspace without generating new content."""
        return self._switch_generator_workspace("random")

    def show_fractal_workspace(self):
        """Select the Fractal workspace without generating new content."""
        return self._switch_generator_workspace("fractal")

    def show_3d_pixel_workspace(self):
        """Select the 3D voxel workspace without generating new content."""
        return self._switch_generator_workspace("3d")

    def _workspace_operation_busy(self):
        """Return whether a render or export currently owns shared render state."""
        return any(bool(getattr(self, name, False)) for name in (
            "is_generating", "is_exporting_video", "is_exporting_gif",
            "is_batch_generating", "is_exporting_animation", "is_exporting_audio",
        ))

    def _sync_selected_workspace_preferences(self):
        """Apply deferred workspace settings once shared render/export work is idle."""
        if self._workspace_operation_busy():
            return False
        target_mode = getattr(self, "_active_generator_workspace", "random")
        if target_mode not in ("random", "fractal", "3d"):
            target_mode = "random"
        if getattr(self, "_active_color_depth_mode", "random") != target_mode:
            self._activate_color_depth_mode(target_mode)
        if getattr(self, "_active_visual_preferences_mode", "random") != target_mode:
            self._activate_workspace_visual_preferences(target_mode)
        return True

    def _save_workspace_render_state(self, mode=None):
        """Save the currently displayed render under its owning workspace.

        The canvas is shared, but the source and processed PIL images are kept
        separately for Random Pixel and Fractal. Tk ``PhotoImage`` instances are
        intentionally recreated when a cached render is restored.
        """
        states = getattr(self, "_workspace_render_states", None)
        if not isinstance(states, dict):
            self._workspace_render_states = {"random": None, "fractal": None, "3d": None}
            states = self._workspace_render_states

        mode = mode or getattr(self, "current_image_type", "random")
        mode = mode if mode in ("random", "fractal", "3d") else "random"
        # Never save a Pixel image under Fractal (or vice versa) when the active
        # navigation workspace and the currently displayed render differ.
        if getattr(self, "current_image_type", mode) != mode:
            return False

        if getattr(self, "base_image", None) is None and getattr(self, "image", None) is None:
            states[mode] = None
            return True

        states[mode] = {
            "base_image": getattr(self, "base_image", None),
            "random_unmodified_base_image": (
                getattr(self, "_random_unmodified_base_image", None) if mode == "random" else None
            ),
            "random_black_pixel_block_size": int(getattr(self, "_random_black_pixel_block_size", 1)),
            "random_black_pixel_percent_applied": getattr(
                self, "_random_black_pixel_percent_applied", None
            ) if mode == "random" else None,
            "image": getattr(self, "image", None),
            "current_depth": getattr(self, "current_depth", None),
            "current_color_count": getattr(self, "current_color_count", None),
            "current_image_type": mode,
            "current_fractal_type": getattr(self, "current_fractal_type", DEFAULT_FRACTAL_TYPE),
            "current_fractal_view_state": (
                dict(self.current_fractal_view_state)
                if isinstance(getattr(self, "current_fractal_view_state", None), dict)
                else None
            ),
            "current_render_backend": getattr(self, "current_render_backend", None),
            "current_render_device": getattr(self, "current_render_device", None),
            "current_numba_threads": getattr(self, "current_numba_threads", None),
            "current_render_seconds": getattr(self, "current_render_seconds", None),
            "current_backend_setup_seconds": getattr(self, "current_backend_setup_seconds", None),
            "current_render_reason": getattr(self, "current_render_reason", None),
            "pixelated_preview_cache": getattr(self, "_pixelated_preview_cache", None),
            "pixel_width_seed": getattr(self, "_pixel_width_seed", None),
            "pixel_height_seed": getattr(self, "_pixel_height_seed", None),
            "cursor_rotation_operations": [
                dict(item) if isinstance(item, dict) else item
                for item in getattr(self, "_cursor_rotation_operations", [])
            ],
            "pixel_doubling_backend": getattr(self, "_pixel_doubling_backend", None),
            "cursor_rotation_backend": getattr(self, "_cursor_rotation_backend", None),
            "fractal_history": [
                dict(item) if isinstance(item, dict) else item
                for item in getattr(self, "fractal_history", [])
            ],
            "fractal_history_index": getattr(self, "fractal_history_index", -1),
            "voxel3d_scene": getattr(self, "_voxel3d_scene", None) if mode == "3d" else None,
            "voxel3d_view_state": (
                dict(getattr(self, "_voxel3d_view_state", {})) if mode == "3d" else None
            ),
            "voxel3d_render_info": getattr(self, "_voxel3d_render_info", None) if mode == "3d" else None,
        }
        return True

    def _restore_workspace_render_state(self, mode):
        """Restore a generator's own last render, or clear the canvas if absent."""
        mode = mode if mode in ("random", "fractal", "3d") else "random"
        state = getattr(self, "_workspace_render_states", {}).get(mode)

        if state is None:
            self.base_image = None
            self.image = None
            self._random_unmodified_base_image = None
            self._random_black_pixel_block_size = 1
            self._random_black_pixel_percent_applied = None
            self.current_depth = None
            self.current_color_count = None
            self.current_image_type = mode
            self.current_fractal_type = DEFAULT_FRACTAL_TYPE
            self.current_fractal_view_state = None
            self.current_render_backend = None
            self.current_render_device = None
            self.current_numba_threads = None
            self.current_render_seconds = None
            self.current_backend_setup_seconds = None
            self.current_render_reason = None
            self._pixelated_preview_cache = None
            self._pixel_width_seed = None
            self._pixel_height_seed = None
            self._cursor_rotation_operations = []
            self._cursor_rotation_drag = None
            self._pixel_doubling_backend = None
            self._cursor_rotation_backend = None
            self.fractal_history = []
            self.fractal_history_index = -1
            if mode == "3d":
                self._voxel3d_scene = None
                self._voxel3d_render_info = None
            self.preview_photo = None
            self.preview_bounds = None
            canvas = getattr(self, "canvas", None)
            if canvas is not None:
                canvas.delete("all")
        else:
            self.base_image = state.get("base_image")
            self.image = state.get("image")
            self._random_unmodified_base_image = state.get("random_unmodified_base_image")
            self._random_black_pixel_block_size = int(state.get("random_black_pixel_block_size", 1))
            self._random_black_pixel_percent_applied = state.get(
                "random_black_pixel_percent_applied"
            )
            self.current_depth = state.get("current_depth")
            self.current_color_count = state.get("current_color_count")
            self.current_image_type = mode
            self.current_fractal_type = state.get("current_fractal_type", DEFAULT_FRACTAL_TYPE)
            saved_view = state.get("current_fractal_view_state")
            self.current_fractal_view_state = dict(saved_view) if isinstance(saved_view, dict) else None
            self.current_render_backend = state.get("current_render_backend")
            self.current_render_device = state.get("current_render_device")
            self.current_numba_threads = state.get("current_numba_threads")
            self.current_render_seconds = state.get("current_render_seconds")
            self.current_backend_setup_seconds = state.get("current_backend_setup_seconds")
            self.current_render_reason = state.get("current_render_reason")
            self._pixelated_preview_cache = state.get("pixelated_preview_cache")
            self._pixel_width_seed = state.get("pixel_width_seed")
            self._pixel_height_seed = state.get("pixel_height_seed")
            self._cursor_rotation_operations = [
                dict(item) if isinstance(item, dict) else item
                for item in state.get("cursor_rotation_operations", [])
            ]
            self._cursor_rotation_drag = None
            self._pixel_doubling_backend = state.get("pixel_doubling_backend")
            self._cursor_rotation_backend = state.get("cursor_rotation_backend")
            self.fractal_history = [
                dict(item) if isinstance(item, dict) else item
                for item in state.get("fractal_history", [])
            ]
            self.fractal_history_index = int(state.get("fractal_history_index", -1))
            if mode == "3d":
                self._voxel3d_scene = state.get("voxel3d_scene")
                saved_voxel_view = state.get("voxel3d_view_state")
                self._voxel3d_view_state = (
                    dict(saved_voxel_view) if isinstance(saved_voxel_view, dict)
                    else dict(self._voxel_preferences)
                )
                self._voxel3d_render_info = state.get("voxel3d_render_info")
            self.preview_photo = None
            self.preview_bounds = None
            if self.image is not None:
                self.show_preview()
                self._update_image_status()
            else:
                canvas = getattr(self, "canvas", None)
                if canvas is not None:
                    canvas.delete("all")

        set_hint = getattr(self, "_set_pixel_interaction_hint_visible", None)
        if callable(set_hint):
            set_hint(mode)
        update_navigation = getattr(self, "_update_navigation_menu_state", None)
        if callable(update_navigation):
            update_navigation()
        save_button = getattr(self, "save_button", None)
        if save_button is not None:
            busy_check = getattr(self, "_workspace_operation_busy", None)
            busy = bool(busy_check()) if callable(busy_check) else False
            save_button.configure(
                state="normal" if self.image is not None and not busy else "disabled"
            )
        return state is not None and self.image is not None

    def _switch_generator_workspace(self, image_type):
        """Switch workspaces and restore the image that belongs to each generator."""
        target_mode = image_type if image_type in ("random", "fractal", "3d") else "random"
        busy = self._workspace_operation_busy()
        previous_mode = getattr(self, "_active_generator_workspace", "random")
        if target_mode != "random":
            self._stop_hear_pixels(update_status=False)
        self._save_workspace_render_state(previous_mode)
        self._remember_color_depth_selection()
        self._remember_workspace_visual_preferences()
        rotation_var = getattr(self, "rotation_degrees_var", None)
        rotation_by_workspace = getattr(self, "_workspace_video_rotation_degrees", None)
        if rotation_var is not None and isinstance(rotation_by_workspace, dict):
            try:
                rotation_by_workspace[previous_mode] = max(
                    0, min(VIDEO_MAX_ROTATION_DEGREES, int(rotation_var.get()))
                )
            except (TypeError, ValueError, tk.TclError):
                pass
            if previous_mode == "3d":
                self._persist_voxel_preferences()
        self._active_generator_workspace = target_mode
        if rotation_var is not None and isinstance(rotation_by_workspace, dict):
            selected_rotation = rotation_by_workspace.get(
                target_mode, 360 if target_mode == "3d" else 0
            )
            try:
                rotation_var.set(int(selected_rotation))
                self.rotation_degrees_label_var.set(f"{int(selected_rotation)}°")
            except (AttributeError, tk.TclError, TypeError, ValueError):
                pass
        if target_mode == "3d":
            for variable_name, preference_key, label_name in (
                ("voxel_video_rotation_x_var", "video_rotation_x_degrees", "voxel_video_rotation_x_label_var"),
                ("voxel_video_rotation_z_var", "video_rotation_z_degrees", "voxel_video_rotation_z_label_var"),
            ):
                variable = getattr(self, variable_name, None)
                if variable is not None:
                    selected = int((getattr(self, "_voxel_preferences", {}) or {}).get(preference_key, 0))
                    variable.set(selected)
                    label_var = getattr(self, label_name, None)
                    if label_var is not None:
                        label_var.set(f"{selected}°")
        if not busy:
            self._sync_selected_workspace_preferences()
        has_target_preview = self._restore_workspace_render_state(target_mode)
        if has_target_preview and not busy:
            self._sync_black_pixel_distribution_for_workspace(target_mode)
        self._update_workspace_navigation_state()
        self._update_workspace_control_states(busy=busy)
        self._update_random_video_resolution_restriction_ui(busy=busy)
        self._update_hear_pixels_controls(busy=busy)
        titles = {
            "random": ("Pixel Generator", "Generate Pixels", "LIVE CANVAS — RANDOM PIXEL", "Last Pixel render restored"),
            "fractal": ("Fractal Generator", "Generate Fractal", "LIVE CANVAS — FRACTAL", "Last Fractal render restored"),
            "3d": ("3D Pixel Generation", "Generate 3D Pixels", "LIVE CANVAS — 3D PIXEL GENERATION", "Last 3D voxel render restored"),
        }
        title, next_action, heading, restored = titles[target_mode]
        subtitle = (
            f"{restored} · use {next_action} to create another"
            if has_target_preview else
            f"No {title} render yet · use {next_action} to create content"
        )
        message = (
            f"{title} workspace selected. Its previous render has been restored."
            if has_target_preview else
            f"{title} workspace selected. No previous render is saved yet."
        )
        if busy:
            message += " The current operation continues; its result will be saved in its own workspace."
        if hasattr(self, "workspace_heading_label"):
            self.workspace_heading_label.configure(text=heading)
        if hasattr(self, "workspace_subtitle_label"):
            self.workspace_subtitle_label.configure(text=subtitle)
        if hasattr(self, "status_var"):
            self.status_var.set(message)
        return True
    def _on_inspector_content_configure(self, _event=None):
        """Keep the settings inspector scroll region synchronized with its cards."""
        canvas = getattr(self, "inspector_canvas", None)
        if canvas is None:
            return
        try:
            canvas.configure(scrollregion=canvas.bbox("all"))
        except tk.TclError:
            pass

    def _on_inspector_canvas_configure(self, event):
        """Stretch the inner inspector frame to the viewport width."""
        canvas = getattr(self, "inspector_canvas", None)
        window_id = getattr(self, "inspector_canvas_window", None)
        if canvas is None or window_id is None:
            return
        try:
            canvas.itemconfigure(window_id, width=max(1, int(event.width)))
        except tk.TclError:
            pass

    def _on_inspector_mousewheel(self, event):
        """Scroll the right inspector when the pointer is over its viewport."""
        container = getattr(self, "inspector_container", None)
        canvas = getattr(self, "inspector_canvas", None)
        if container is None or canvas is None:
            return None
        try:
            pointer_x = int(event.x_root)
            left = int(container.winfo_rootx())
            right = left + int(container.winfo_width())
            if not left <= pointer_x <= right:
                return None
            button_number = getattr(event, "num", None)
            if button_number == 4:
                steps = -3
            elif button_number == 5:
                steps = 3
            else:
                delta = int(getattr(event, "delta", 0))
                if delta == 0:
                    return None
                steps = -int(delta / 120)
                if steps == 0:
                    steps = -1 if delta > 0 else 1
            canvas.yview_scroll(steps, "units")
            return "break"
        except (tk.TclError, TypeError, ValueError):
            return None

    def _update_workspace_navigation_state(self):
        """Show the controls and primary action for the selected workspace."""
        mode = getattr(self, "_active_generator_workspace", "random")
        if mode not in ("random", "fractal", "3d"):
            mode = "random"
        for name in ("pixel_workspace_button", "fractal_workspace_button", "voxel3d_workspace_button"):
            control = getattr(self, name, None)
            if control is None:
                continue
            selected = (
                (name == "pixel_workspace_button" and mode == "random")
                or (name == "fractal_workspace_button" and mode == "fractal")
                or (name == "voxel3d_workspace_button" and mode == "3d")
            )
            control.configure(style="StudioNavActive.TButton" if selected else "StudioNav.TButton")

        actions = {
            "random": getattr(self, "generate_button", None),
            "fractal": getattr(self, "fractal_button", None),
            "3d": getattr(self, "voxel3d_button", None),
        }
        save_action = getattr(self, "save_button", None)
        for action_mode, action in actions.items():
            if action is None:
                continue
            if action_mode == mode:
                if not action.winfo_manager():
                    if save_action is not None and save_action.winfo_manager():
                        action.pack(side="left", padx=(0, 6), before=save_action)
                    else:
                        action.pack(side="left", padx=(0, 6))
                action.configure(style="StudioPrimary.TButton")
            else:
                if action.winfo_manager():
                    action.pack_forget()
                action.configure(style="StudioSecondary.TButton")

        # 3D keeps its own geometry controls and now also exposes the shared
        # Appearance card. Fractal-only family/view controls remain hidden.
        pixel_card = getattr(self, "pixel_structure_card", None)
        appearance_card = getattr(self, "appearance_card", None)
        voxel_card = getattr(self, "voxel3d_controls_frame", None)
        warning_label = getattr(self, "random_video_resolution_warning", None)
        warning_sibling = getattr(warning_label, "master", None) if warning_label is not None else None
        if mode == "3d":
            if pixel_card is not None and pixel_card.winfo_manager():
                pixel_card.pack_forget()
            if appearance_card is not None and not appearance_card.winfo_manager():
                if warning_sibling is not None:
                    appearance_card.pack(fill="x", pady=(0, 10), before=warning_sibling)
                else:
                    appearance_card.pack(fill="x", pady=(0, 10))
            if voxel_card is not None and not voxel_card.winfo_manager():
                if appearance_card is not None and appearance_card.winfo_manager():
                    voxel_card.pack(fill="x", pady=(0, 10), before=appearance_card)
                elif warning_sibling is not None:
                    voxel_card.pack(fill="x", pady=(0, 10), before=warning_sibling)
                else:
                    voxel_card.pack(fill="x", pady=(0, 10))
        else:
            if voxel_card is not None and voxel_card.winfo_manager():
                voxel_card.pack_forget()
            if pixel_card is not None and not pixel_card.winfo_manager():
                if appearance_card is not None and appearance_card.winfo_manager():
                    pixel_card.pack(fill="x", pady=(0, 10), before=appearance_card)
                elif warning_sibling is not None:
                    pixel_card.pack(fill="x", pady=(0, 10), before=warning_sibling)
                else:
                    pixel_card.pack(fill="x", pady=(0, 10))
            if appearance_card is not None and not appearance_card.winfo_manager():
                if warning_sibling is not None:
                    appearance_card.pack(fill="x", pady=(0, 10), before=warning_sibling)
                else:
                    appearance_card.pack(fill="x", pady=(0, 10))

        # The Appearance card reuses the same controls, but 3D has its own
        # saved effect/shape choices so they do not overwrite Pixel or Fractal.
        effect_combo = getattr(self, "effect_combo", None)
        shape_combo = getattr(self, "screen_shape_combo", None)
        if effect_combo is not None:
            effect_combo.configure(
                textvariable=(self.voxel_screen_effect_var if mode == "3d" else self.screen_effect_var)
            )
        if shape_combo is not None:
            shape_combo.configure(
                textvariable=(self.voxel_screen_shape_var if mode == "3d" else self.screen_shape_var)
            )
        voxel_hint = getattr(self, "voxel_appearance_hint", None)
        if voxel_hint is not None:
            if mode == "3d":
                if not voxel_hint.winfo_manager():
                    voxel_hint.pack(anchor="w", pady=(6, 0))
            elif voxel_hint.winfo_manager():
                voxel_hint.pack_forget()

        random_dimensions = getattr(self, "random_pixel_dimensions_frame", None)
        random_separator = getattr(self, "pixel_dimensions_separator", None)
        fractal_controls = getattr(self, "fractal_controls_frame", None)
        screen_effect_label = getattr(self, "screen_effect_label", None)
        if mode == "random":
            if random_separator is not None and not random_separator.winfo_manager():
                random_separator.pack(fill="x", pady=(10, 8))
            if random_dimensions is not None and not random_dimensions.winfo_manager():
                if random_separator is not None and random_separator.winfo_manager():
                    random_dimensions.pack(fill="x", after=random_separator)
                else:
                    random_dimensions.pack(fill="x")
            if fractal_controls is not None and fractal_controls.winfo_manager():
                fractal_controls.pack_forget()
        elif mode == "fractal":
            if random_dimensions is not None and random_dimensions.winfo_manager():
                random_dimensions.pack_forget()
            if random_separator is not None and random_separator.winfo_manager():
                random_separator.pack_forget()
            if fractal_controls is not None and not fractal_controls.winfo_manager():
                if screen_effect_label is not None and screen_effect_label.winfo_manager():
                    fractal_controls.pack(fill="x", pady=(0, 8), before=screen_effect_label)
                else:
                    fractal_controls.pack(fill="x", pady=(0, 8))
        else:
            for control in (random_dimensions, random_separator, fractal_controls):
                if control is not None and control.winfo_manager():
                    control.pack_forget()

        # The shared MP4 export workflow is also available for 3D voxel scenes.
        # GIF export remains hidden in 3D; its preset palette/resolution path is
        # not used by the voxel video encoder.
        video_control = getattr(self, "video_button", None)
        gif_control = getattr(self, "gif_button", None)
        if video_control is not None and not video_control.winfo_manager():
            video_control.pack(side="left", padx=(0, 6))
        if gif_control is not None:
            if mode == "3d" and gif_control.winfo_manager():
                gif_control.pack_forget()
            elif mode != "3d" and not gif_control.winfo_manager():
                gif_control.pack(side="left")

        # The shared drawer contains both MP4 and GIF settings. In 3D mode,
        # retain only video controls so unrelated GIF options do not appear.
        for attribute in ("gif_duration_frame", "gif_resolution_frame", "gif_fps_frame"):
            gif_frame = getattr(self, attribute, None)
            if gif_frame is None:
                continue
            if mode == "3d":
                if gif_frame.winfo_manager():
                    gif_frame.grid_remove()
            elif not gif_frame.winfo_manager():
                gif_frame.grid()
        rotation_controls = getattr(self, "rotation_controls_frame", None)
        if rotation_controls is not None:
            rotation_controls.grid_configure(column=2 if mode == "3d" else 5)

        rotation_label = getattr(self, "rotation_label", None)
        if rotation_label is not None:
            rotation_label.configure(
                text="Object rotation (Y axis):" if mode == "3d" else "Image rotation:"
            )
        rotation_frame = getattr(self, "rotation_frame", None)
        if rotation_frame is not None:
            rotation_frame.grid_configure(column=1 if mode == "3d" else 0)
        # X/Z are additional 3D-only controls. The existing Y slider is reused
        # for the legacy 2D image-rotation setting in Pixel and Fractal modes.
        for frame_name, column in (("rotation_x_frame", 0), ("rotation_z_frame", 2)):
            axis_frame = getattr(self, frame_name, None)
            if axis_frame is None:
                continue
            if mode == "3d":
                axis_frame.grid(row=0, column=column, padx=(0, 12), sticky="nw")
            elif axis_frame.winfo_manager():
                axis_frame.grid_remove()
        # Rotation direction is not exposed in any generator workspace.
        # Keep the legacy widget hidden for compatibility with older settings.
        direction_frame = getattr(self, "rotation_direction_frame", None)
        if direction_frame is not None:
            direction_frame.grid_remove()
        image_rotation_reset = getattr(self, "rotation_reset_button", None)
        if image_rotation_reset is not None:
            if mode in ("random", "fractal"):
                image_rotation_reset.grid(
                    row=0, column=1, padx=(8, 0), pady=(0, 0), sticky="nw"
                )
            else:
                image_rotation_reset.grid_remove()
        direction_3d_reset_frame = getattr(self, "rotation_3d_reset_frame", None)
        if direction_3d_reset_frame is not None:
            if mode == "3d":
                if not direction_3d_reset_frame.winfo_manager():
                    direction_3d_reset_frame.pack(
                        side="left", padx=(0, 18), pady=(20, 0), anchor="nw"
                    )
            elif direction_3d_reset_frame.winfo_manager():
                direction_3d_reset_frame.pack_forget()

        heading = getattr(self, "workspace_heading_label", None)
        headings = {
            "random": "LIVE CANVAS — RANDOM PIXEL",
            "fractal": "LIVE CANVAS — FRACTAL",
            "3d": "LIVE CANVAS — 3D PIXEL GENERATION",
        }
        if heading is not None:
            heading.configure(text=headings[mode])
        self._set_pixel_interaction_hint_visible(mode)
    def _update_workspace_control_states(self, busy=None):
        """Enable only controls that belong to the selected workspace."""
        if busy is None:
            busy = self._workspace_operation_busy()
        mode = getattr(self, "_active_generator_workspace", "random")
        for name in ("pixel_width_check", "pixel_height_check", "pixel_probability_button"):
            control = getattr(self, name, None)
            if control is not None:
                control.configure(state="disabled" if busy or mode != "random" else "normal")
        fractal_type = getattr(self, "fractal_type_combo", None)
        if fractal_type is not None:
            fractal_type.configure(state="disabled" if busy or mode != "fractal" else "readonly")
        reset_button = getattr(self, "reset_view_button", None)
        if reset_button is not None:
            can_reset = (
                mode == "fractal" and getattr(self, "current_image_type", None) == "fractal"
                and isinstance(getattr(self, "current_fractal_view_state", None), dict)
                and not busy
            )
            reset_button.configure(state="normal" if can_reset else "disabled")
        for name in (
            "voxel_object_shape_combo", "voxel_pixel_shape_combo",
            "voxel_size_combo", "voxel_backend_combo",
        ):
            control = getattr(self, name, None)
            if control is not None:
                control.configure(state="disabled" if busy or mode != "3d" else "readonly")

        # X/Z scales are initially disabled while the Pixel workspace is
        # active. Re-enable them when the user switches into 3D; this method
        # runs on every workspace change, unlike the general action-button
        # refresh which may have last run in a different workspace.
        for name in ("rotation_x_scale", "rotation_z_scale"):
            control = getattr(self, name, None)
            if control is not None:
                control.configure(
                    state="normal" if mode == "3d" and not busy else "disabled"
                )

        for name in ("pixel_workspace_button", "fractal_workspace_button", "voxel3d_workspace_button"):
            control = getattr(self, name, None)
            if control is not None:
                control.configure(state="normal")
    def _persist_workspace_visual_preferences(self):
        """Save independent grayscale and pixel-doubling settings per workspace."""
        preferences = getattr(self, "_workspace_visual_preferences", None)
        if not isinstance(preferences, dict):
            return
        try:
            save_workspace_visual_preferences(
                preferences,
                getattr(self, "workspace_visual_preferences_path", None),
            )
        except OSError:
            # Keep the current session usable even if the user profile is read-only.
            pass

    def _remember_workspace_visual_preferences(self, mode=None):
        """Remember the visible grayscale and pixel-doubling values for one mode."""
        preferences = getattr(self, "_workspace_visual_preferences", None)
        if not isinstance(preferences, dict):
            # Some isolated handlers/tests use a deliberately partial GUI object.
            return
        mode = mode or getattr(self, "_active_visual_preferences_mode", "random")
        if mode not in DEFAULT_WORKSPACE_VISUAL_PREFERENCES:
            return
        try:
            pixel_doubling = int(self.pixel_size_var.get())
        except (AttributeError, TypeError, ValueError):
            pixel_doubling = DEFAULT_WORKSPACE_VISUAL_PREFERENCES[mode]["pixel_doubling"]
        if not 1 <= pixel_doubling <= 32:
            pixel_doubling = DEFAULT_WORKSPACE_VISUAL_PREFERENCES[mode]["pixel_doubling"]
        try:
            grayscale = bool(self.grayscale_var.get())
        except (AttributeError, tk.TclError):
            grayscale = DEFAULT_WORKSPACE_VISUAL_PREFERENCES[mode]["grayscale"]
        preferences[mode] = {
            "grayscale": grayscale,
            "pixel_doubling": pixel_doubling,
        }
        self._persist_workspace_visual_preferences()

    def _activate_workspace_visual_preferences(self, image_type):
        """Load the remembered grayscale and pixel size for Pixel or Fractal mode."""
        global GRAYSCALE_MODE_ENABLED
        target_mode = image_type if image_type in ("random", "fractal", "3d") else "random"
        current_mode = getattr(self, "_active_visual_preferences_mode", "random")
        if current_mode not in DEFAULT_WORKSPACE_VISUAL_PREFERENCES:
            current_mode = "random"

        # Save the outgoing workspace before switching its visible controls.
        self._remember_workspace_visual_preferences(current_mode)
        self._active_visual_preferences_mode = target_mode
        target = self._workspace_visual_preferences.get(
            target_mode, DEFAULT_WORKSPACE_VISUAL_PREFERENCES[target_mode]
        )
        pixel_doubling = int(target["pixel_doubling"])
        grayscale = bool(target["grayscale"])
        self.pixel_size_var.set(pixel_doubling)
        self.pixel_size_label_var.set(f"{pixel_doubling}×{pixel_doubling}")
        self.grayscale_var.set(grayscale)
        GRAYSCALE_MODE_ENABLED = grayscale
        self._pixelated_preview_cache = None
        self._persist_workspace_visual_preferences()
        # The 1×1 Random Pixel video-resolution rule follows the active Pixel setting.
        self._update_random_video_resolution_restriction_ui()

    def _persist_color_depth_preferences(self):
        """Save the separate depth choices without coupling the two workspaces."""
        try:
            save_color_depth_preferences(
                self._color_depth_by_mode, self.color_depth_preferences_path
            )
        except OSError:
            # Keep the in-memory selections working even if the profile folder
            # is temporarily unavailable or read-only.
            pass

    def _remember_color_depth_selection(self, mode=None):
        """Remember the current selector value for one workspace."""
        mode = mode or self._active_color_depth_mode
        if mode not in DEFAULT_COLOR_DEPTH_PREFERENCES:
            return
        try:
            depth = int(self.depth_var.get())
        except (TypeError, ValueError):
            return
        if depth not in COLOR_DEPTH_OPTIONS:
            return
        self._color_depth_by_mode[mode] = depth
        self._persist_color_depth_preferences()

    def _activate_color_depth_mode(self, image_type):
        """Switch the depth selector to the independent Pixel or Fractal value."""
        global GRAYSCALE_COLOR_DEPTH
        target_mode = image_type if image_type in ("random", "fractal", "3d") else "random"
        current_mode = getattr(self, "_active_color_depth_mode", "random")
        if current_mode not in DEFAULT_COLOR_DEPTH_PREFERENCES:
            current_mode = "random"

        # Capture the outgoing workspace before loading the incoming one.
        self._remember_color_depth_selection(current_mode)
        self._active_color_depth_mode = target_mode
        target_depth = self._color_depth_by_mode.get(
            target_mode, DEFAULT_COLOR_DEPTH_PREFERENCES[target_mode]
        )
        if str(self.depth_var.get()) != str(target_depth):
            self.depth_var.set(str(target_depth))
        GRAYSCALE_COLOR_DEPTH = int(target_depth)
        self._persist_color_depth_preferences()

    def _on_depth_change(self, _event=None):
        """Update only the selected workspace when its color depth changes."""
        global GRAYSCALE_COLOR_DEPTH
        try:
            GRAYSCALE_COLOR_DEPTH = int(self.depth_var.get())
        except (TypeError, ValueError):
            GRAYSCALE_COLOR_DEPTH = 1
        self._remember_color_depth_selection()
        self._update_hear_pixels_controls()
        if self._workspace_operation_busy():
            return

        active_workspace = getattr(
            self, "_active_generator_workspace", self.current_image_type
        )
        if active_workspace == "3d":
            if self.current_image_type == "3d" and getattr(self, "_voxel3d_scene", None):
                self._recolor_voxel3d_current_scene()
            else:
                self.status_var.set(
                    "Color depth saved for 3D Pixel Generation. "
                    "Click Generate 3D Pixels to render it."
                )
        elif active_workspace == "fractal":
            if self.current_image_type == "fractal":
                self._render_fractal_view(self.current_fractal_view_state)
            else:
                self.status_var.set(
                    "Color depth saved for Fractal Generator. Click Generate Fractal to render it."
                )
        elif active_workspace == "random":
            if self.current_image_type == "random":
                self.generate_image()
            else:
                self.status_var.set(
                    "Color depth saved for Random Pixel Generator. Click Generate Pixels to render it."
                )

    def _on_pixel_size_change(self, value=None):
        """Update the label and visual preview; pixel doubling does not affect Hear Pixels."""
        if value is not None:
            self.pixel_size_var.set(max(1, min(32, int(float(value)))))
        pixel_size = int(self.pixel_size_var.get())
        self.pixel_size_label_var.set(f"{pixel_size}×{pixel_size}")
        self._remember_workspace_visual_preferences()
        self._refresh_image_preview()
        # Pixel doubling is strictly a visual/export presentation control.
        # Hear Pixels scans the logical source pixels and is not refreshed here.
        # The random-video 1x1 resolution restriction changes immediately
        # with the slider; fractal exports are deliberately unaffected.
        self._update_random_video_resolution_restriction_ui()

    def _on_screen_effect_apply(self, _event=None):
        """Apply a newly selected screen effect to the active preview and exports."""
        if getattr(self, "_active_generator_workspace", "random") == "3d":
            selected = str(self.voxel_screen_effect_var.get() or "None")
            if selected not in SCREEN_EFFECT_OPTIONS:
                messagebox.showerror("Screen effect", "Choose a supported screen effect.")
                return
            self.applied_voxel_screen_effect = selected
            self._persist_voxel_preferences()
            if self.current_image_type == "3d" and self.base_image is not None:
                self._refresh_voxel3d_appearance()
                self.status_var.set(f"3D screen effect applied: {selected}. Transparent background preserved.")
            else:
                self.status_var.set(f"3D screen effect saved: {selected}. It will apply to the next voxel render.")
            return

        selected = str(self.screen_effect_var.get() or "None")
        if selected not in SCREEN_EFFECT_OPTIONS:
            messagebox.showerror("Screen effect", "Choose a supported screen effect.")
            return
        self.applied_screen_effect = selected
        if self.base_image is not None:
            self._refresh_image_preview()
            if selected in CRT_SCREEN_EFFECTS:
                if _OPENCL_CRT_LAST_BACKEND == "OpenCL GPU":
                    renderer = get_opencl_renderer()
                    self.status_var.set(
                        f"{selected} applied using OpenCL GPU: {opencl_device_label(renderer.device)}"
                    )
                else:
                    detail = f" ({_OPENCL_CRT_LAST_ERROR})" if _OPENCL_CRT_LAST_ERROR else ""
                    self.status_var.set(
                        f"{selected} applied using CPU fallback; OpenCL unavailable{detail}"
                    )
        else:
            self.status_var.set(f"Screen effect selected: {selected}. Generate an image to preview it.")

    def _on_screen_shape_change(self, _event=None):
        """Apply the selected screen silhouette immediately to the preview and exports."""
        if getattr(self, "_active_generator_workspace", "random") == "3d":
            try:
                selected = normalize_screen_shape(self.voxel_screen_shape_var.get())
            except ValueError as exc:
                messagebox.showerror("Screen shape", str(exc))
                self.voxel_screen_shape_var.set(self.applied_voxel_screen_shape)
                return
            self.applied_voxel_screen_shape = selected
            self._persist_voxel_preferences()
            if self.current_image_type == "3d" and self.base_image is not None:
                self._refresh_voxel3d_appearance()
                self.status_var.set(f"3D screen shape applied: {selected}. Transparent background preserved.")
            else:
                self.status_var.set(f"3D screen shape saved: {selected}. It will apply to the next voxel render.")
            return

        try:
            selected = normalize_screen_shape(self.screen_shape_var.get())
        except ValueError as exc:
            messagebox.showerror("Screen shape", str(exc))
            self.screen_shape_var.set(self.applied_screen_shape)
            return
        self.applied_screen_shape = selected
        if self.base_image is not None:
            self._refresh_image_preview()
            outside = "black outside the shape" if selected != "Default" else "full rectangular image"
            self.status_var.set(f"Screen shape: {selected} ({outside}).")
        else:
            self.status_var.set(f"Screen shape selected: {selected}. Generate an image to preview it.")

    def _refresh_image_preview(self):
        if self.base_image is not None and not self.is_generating:
            try:
                random_width_enabled = (
                    getattr(self, "current_image_type", None) == "random"
                    and bool(self.random_pixel_width_var.get())
                    if hasattr(self, "random_pixel_width_var")
                    else False
                )
                random_width_seed = getattr(self, "_pixel_width_seed", None)
                random_height_enabled = (
                    getattr(self, "current_image_type", None) == "random"
                    and bool(self.random_pixel_height_var.get())
                    if hasattr(self, "random_pixel_height_var")
                    else False
                )
                random_height_seed = getattr(self, "_pixel_height_seed", None)
                cache_key = (
                    id(self.base_image),
                    int(self.pixel_size_var.get()),
                    bool(self.bilinear_var.get()),
                    random_width_enabled,
                    random_width_seed,
                    random_height_enabled,
                    random_height_seed,
                    tuple(getattr(self, "pixel_width_probabilities", _PIXEL_WIDTH_PROBABILITIES)),
                    tuple(getattr(self, "pixel_height_probabilities", _PIXEL_HEIGHT_PROBABILITIES)),
                    self.applied_screen_effect,
                    bool(self.grayscale_var.get()) if hasattr(self, "grayscale_var") else False,
                )
                cached = getattr(self, "_pixelated_preview_cache", None)
                if cached is not None and cached[0] == cache_key:
                    effected = cached[1]
                else:
                    pixel_size = int(self.pixel_size_var.get())
                    bilinear = bool(self.bilinear_var.get())
                    needs_pixel_processing = (
                        pixel_size > 1 or random_width_enabled or random_height_enabled
                    )
                    if needs_pixel_processing and not bilinear:
                        try:
                            # Pixel doubling and variable horizontal/vertical
                            # run expansion are independent OpenCL stages, just like
                            # the existing GPU CRT and cursor-rotation paths.
                            renderer = get_opencl_renderer()
                            pixelated = renderer.pixelate_rgb(
                                self.base_image,
                                pixel_size=pixel_size,
                                random_pixel_width=random_width_enabled,
                                random_width_seed=random_width_seed,
                                random_pixel_height=random_height_enabled,
                                random_height_seed=random_height_seed,
                            )
                            self._pixel_doubling_backend = "OpenCL GPU"
                        except Exception as gpu_exc:
                            pixelated = pixelate_image(
                                self.base_image, pixel_size,
                                bilinear=bilinear,
                                random_pixel_width=random_width_enabled,
                                random_width_seed=random_width_seed,
                                random_pixel_height=random_height_enabled,
                                random_height_seed=random_height_seed,
                            )
                            self._pixel_doubling_backend = "CPU fallback"
                            self._pixel_doubling_gpu_error = (
                                f"{type(gpu_exc).__name__}: {gpu_exc}"
                            )
                    else:
                        pixelated = pixelate_image(
                            self.base_image, pixel_size,
                            bilinear=bilinear,
                            random_pixel_width=random_width_enabled,
                            random_width_seed=random_width_seed,
                            random_pixel_height=random_height_enabled,
                            random_height_seed=random_height_seed,
                        )
                        self._pixel_doubling_backend = "CPU" if bilinear else "None"
                    effected = apply_screen_effect(pixelated, self.applied_screen_effect)
                    self._pixelated_preview_cache = (cache_key, effected)
                rotation_operations = self._active_cursor_rotation_operations()
                inverse_rotation = _cursor_rotation_inverse_matrix(
                    rotation_operations, *effected.size
                ) if rotation_operations else None
                if inverse_rotation is None:
                    rotated = effected.copy()
                else:
                    try:
                        renderer = get_opencl_renderer()
                        rotated = renderer.rotate_cursor_rgb(effected, inverse_rotation)
                        self._cursor_rotation_backend = "OpenCL GPU"
                    except Exception as gpu_exc:
                        rotated = apply_cursor_rotation_operations(
                            effected, rotation_operations
                        )
                        self._cursor_rotation_backend = "CPU fallback"
                        self._cursor_rotation_gpu_error = (
                            f"{type(gpu_exc).__name__}: {gpu_exc}"
                        )
                # Apply the shape after rotating the picture: the mask is a fixed
                # screen aperture and must not follow the right-drag rotation.
                self.image = apply_screen_shape(
                    rotated, getattr(self, "applied_screen_shape", "Default")
                )
                self.show_preview()
                # Keep the processed image in the owning generator's cache.
                # This also records live pixel-size, effect, shape and rotation
                # adjustments so they survive a switch to the other workspace.
                self._save_workspace_render_state()
                self._update_image_status()
                self.save_button.configure(state="normal")
            except Exception as exc:
                self.status_var.set(f"Preview update failed: {exc}")

    def _update_image_status(self):
        if self.base_image is None or self.current_depth is None:
            return
        width, height = self.base_image.size
        pixel_size = int(self.pixel_size_var.get())
        render_mode = (
            f"Effect: {self.applied_screen_effect} | "
            f"Screen shape: {getattr(self, 'applied_screen_shape', 'Default')}"
        )
        if self.current_image_type == "3d":
            scene = getattr(self, "_voxel3d_scene", None) or {}
            info = getattr(self, "_voxel3d_render_info", None) or {}
            self.status_var.set(
                f"3D {scene.get('object_shape', 'voxel').lower()} · "
                f"{scene.get('occupied_voxels', 0):,} voxels · "
                f"{self.current_depth}-bit · "
                f"{info.get('backend', 'CPU')} projection · "
                "transparent background"
            )
            return
        source_label = (
            f"{self.current_fractal_type} fractal"
            if self.current_image_type == "fractal"
            else "Random image"
        )
        label = (
            f"{source_label} | {width} × {height} | {self.current_depth}-bit source | "
            f"{self.current_color_count:,} source colors | "
            f"{pixel_size}×{pixel_size} blocks | {render_mode}"
        )
        if self.current_depth == 1:
            label += " (black/white source)"
        elif self.current_depth == 24:
            label += " (true color RGB)"
        if self.current_image_type == "random":
            active_run_modes = []
            if hasattr(self, "random_pixel_width_var") and bool(self.random_pixel_width_var.get()):
                active_run_modes.append("random width 1–4")
            if hasattr(self, "random_pixel_height_var") and bool(self.random_pixel_height_var.get()):
                active_run_modes.append("random height 1–4")
            if active_run_modes:
                label += " | " + " + ".join(active_run_modes)
        if (getattr(self, "_pixel_doubling_backend", None)
                and (pixel_size > 1 or (
                    self.current_image_type == "random"
                    and (
                        (hasattr(self, "random_pixel_width_var") and bool(self.random_pixel_width_var.get()))
                        or (hasattr(self, "random_pixel_height_var") and bool(self.random_pixel_height_var.get()))
                    )
                ))):
            label += f" | Pixel processing: {self._pixel_doubling_backend}"
        if (hasattr(self, "grayscale_var") and bool(self.grayscale_var.get())):
            label += f" | Grayscale: {_OPENCL_GRAYSCALE_LAST_BACKEND}"
        if (getattr(self, "_cursor_rotation_backend", None)
                and self._active_cursor_rotation_operations()):
            label += f" | Cursor rotation: {self._cursor_rotation_backend}"
        if self.current_image_type == "fractal":
            palette_name = (self.current_fractal_view_state or {}).get("palette_name", "Random")
            label += f" | Palette: {palette_name}"
            label += " | Left-drag to pan · Mouse wheel to zoom · Right-drag to rotate around cursor (10°/10 px)"
            if self.current_render_backend == "GPU" and self.current_render_device:
                label += f" | GPU: {self.current_render_device} (OpenCL)"
            elif self.current_render_backend == "CPU" and self.current_numba_threads:
                label += f" | CPU: {self.current_numba_threads} Numba threads"
            if self.current_render_seconds is not None:
                label += f" | Fractal render: {self.current_render_seconds:.3f}s"
            if self.current_backend_setup_seconds is not None and self.current_backend_setup_seconds >= 0.05:
                label += f" | Backend setup/calibration: {self.current_backend_setup_seconds:.2f}s"
            if self.current_render_reason and "fallback" in self.current_render_reason.lower():
                label += " | GPU fallback used"
        self.status_var.set(label)

    def _get_selected_fps(self):
        index = max(0, min(2, int(self.fps_index_var.get())))
        return VIDEO_FPS_OPTIONS[index]

    def _on_fps_change(self, value=None):
        if value is not None:
            self.fps_index_var.set(max(0, min(2, int(float(value)))))
        self.fps_label_var.set(f"{self._get_selected_fps()} FPS")

    def _sync_rotation_direction_control_height(self):
        """Style the direction selector without changing any rotation slider."""
        # X, Y and Z are built by the same helper with the same Tk Scale
        # dimensions.  Do not resize the Y scale to match the combobox: its
        # ``width`` option controls the slider's thickness and made Y visibly
        # taller than the X and Z controls on some themes / DPI settings.
        try:
            configure_style = getattr(self.theme_style, "configure", None)
            if callable(configure_style):
                configure_style("RotationDirection.TCombobox", padding=(6, 1, 6, 1))
        except (tk.TclError, TypeError, ValueError):
            # A theme engine may not expose custom style configuration; retain
            # the standard widget appearance rather than blocking app startup.
            pass

    def _on_rotation_change(self, value=None):
        mode = getattr(self, "_active_generator_workspace", "random")
        if value is not None:
            raw_degrees = int(round(float(value)))
            if mode == "3d":
                raw_degrees = max(-360, min(360, raw_degrees))
                raw_degrees = int((abs(raw_degrees) + 15) // 30) * 30 * (1 if raw_degrees >= 0 else -1)
            else:
                raw_degrees = max(0, min(VIDEO_MAX_ROTATION_DEGREES, raw_degrees))
            self.rotation_degrees_var.set(raw_degrees)
        degrees = int(self.rotation_degrees_var.get())
        self.rotation_degrees_label_var.set(f"{degrees}°")
        mode = getattr(self, "_active_generator_workspace", "random")
        workspace_values = getattr(self, "_workspace_video_rotation_degrees", None)
        if isinstance(workspace_values, dict):
            workspace_values[mode] = degrees
        if mode == "3d" and hasattr(self, "voxel_preferences_path"):
            self._persist_voxel_preferences()

    def _on_voxel_video_rotation_x_change(self, value=None):
        """Remember the independent 3D video X-axis rotation amount."""
        try:
            degrees = int(round(float(value))) if value is not None else int(
                self.voxel_video_rotation_x_var.get()
            )
            degrees = max(-360, min(360, degrees))
            degrees = int((abs(degrees) + 15) // 30) * 30 * (1 if degrees >= 0 else -1)
            self.voxel_video_rotation_x_var.set(degrees)
            self.voxel_video_rotation_x_label_var.set(f"{degrees}°")
            if getattr(self, "_active_generator_workspace", None) == "3d":
                self._persist_voxel_preferences()
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return

    def _on_voxel_video_rotation_z_change(self, value=None):
        """Remember the independent 3D video Z-axis rotation amount."""
        try:
            degrees = int(round(float(value))) if value is not None else int(
                self.voxel_video_rotation_z_var.get()
            )
            degrees = max(-360, min(360, degrees))
            degrees = int((abs(degrees) + 15) // 30) * 30 * (1 if degrees >= 0 else -1)
            self.voxel_video_rotation_z_var.set(degrees)
            self.voxel_video_rotation_z_label_var.set(f"{degrees}°")
            if getattr(self, "_active_generator_workspace", None) == "3d":
                self._persist_voxel_preferences()
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return

    def _reset_3d_rotation_axes(self):
        """Reset all three 3D video rotation axes and refresh persisted state."""
        try:
            self.voxel_video_rotation_x_var.set(0)
            self.rotation_degrees_var.set(0)
            self.voxel_video_rotation_z_var.set(0)
            self._on_voxel_video_rotation_x_change("0")
            self._on_rotation_change("0")
            self._on_voxel_video_rotation_z_change("0")
        except (AttributeError, tk.TclError, TypeError, ValueError):
            return

    def _on_duration_change(self, _value=None):
        seconds = int(self.duration_var.get())
        self.duration_label_var.set(
            f"{seconds} second" if seconds == 1 else f"{seconds} seconds"
        )

    def _on_gif_duration_change(self, _value=None):
        seconds = int(self.gif_duration_var.get())
        self.gif_duration_label_var.set(
            f"{seconds} second" if seconds == 1 else f"{seconds} seconds"
        )

    def resize_window_to_image(self, image_width, image_height):
        """Fit the window horizontally around the preview and both side panels.

        The main window keeps its monitor-sized 95% height. Its width is based
        on the actual preview canvas height and the selected image aspect ratio,
        plus the measured left navigation rail, right inspector, and spacing.
        This avoids large empty side gutters around narrower preview formats.
        The requested width is capped by the monitor work area; full-resolution
        output and export dimensions are never changed.
        """
        image_width = int(image_width)
        image_height = int(image_height)
        self.root.update_idletasks()
        work_area = detect_screen_work_area(self.root)
        is_initial_layout = not self._window_geometry_initialized

        if is_initial_layout:
            # First establish the full-height workspace at a generous width so
            # Tk can lay out the sidebars and tell us the real preview height.
            provisional = calculate_bounded_window_geometry(
                image_width,
                image_height,
                work_area,
                position=self.saved_window_position,
                fixed_window_height=self._fixed_window_height,
            )
            provisional_width, provisional_height, provisional_x, provisional_y = provisional
            self.root.geometry(
                f"{provisional_width}x{provisional_height}+{provisional_x}+{provisional_y}"
            )
            self.root.update_idletasks()
            if self._fixed_window_height is None:
                self._fixed_window_height = int(provisional_height)

        # Measure the center column after Tk has applied the current window
        # height. Everything outside it is the combined horizontal footprint
        # of the navigation rail, inspector, shell padding, and panel gaps.
        self.root.update_idletasks()
        current_root_width = max(1, int(self.root.winfo_width()))
        current_preview_column_width = max(1, int(self.preview_column.winfo_width()))
        non_preview_width = max(0, current_root_width - current_preview_column_width)
        preview_height = max(1, int(self.canvas.winfo_height()))
        minimum_preview_width = max(320, int(self.preview_column.winfo_reqwidth()))

        target_window_width = calculate_preview_fit_window_width(
            image_width,
            image_height,
            work_area,
            preview_height,
            non_preview_width,
            minimum_preview_width=minimum_preview_width,
        )

        if is_initial_layout:
            preferred_position = self.saved_window_position
        else:
            # Keep the window's horizontal center stable as the preview aspect
            # ratio changes and the required canvas width grows or shrinks.
            current_center_x = self.root.winfo_x() + (current_root_width / 2.0)
            preferred_position = (
                int(round(current_center_x - target_window_width / 2.0)),
                int(self.root.winfo_y()),
            )

        window_width, window_height, x, y = calculate_bounded_window_geometry(
            image_width,
            image_height,
            work_area,
            position=preferred_position,
            fixed_window_width=target_window_width,
            fixed_window_height=self._fixed_window_height,
        )
        self.root.geometry(f"{window_width}x{window_height}+{x}+{y}")
        self.root.update_idletasks()

        # Never impose a minimum larger than the available work area. Allow
        # manual enlargement, but never beyond the detected desktop boundaries.
        max_client_width = max(1, work_area[2] - 16 - 24)
        max_client_height = max(1, work_area[3] - 16 - 52)
        self.root.minsize(min(520, window_width), min(360, window_height))
        self.root.maxsize(max_client_width, max_client_height)
        self._fixed_window_width = int(window_width)
        if self._fixed_window_height is None:
            self._fixed_window_height = int(window_height)
        self.detected_screen_work_area = work_area
        self.detected_screen_resolution = (
            int(self.root.winfo_screenwidth()),
            int(self.root.winfo_screenheight()),
        )
        self._window_geometry_initialized = True

    def _on_window_configure(self, event):
        """Debounce position persistence while the user moves the window."""
        if event.widget is not self.root or not self._window_geometry_initialized:
            return
        if self._position_save_after_id is not None:
            try:
                self.root.after_cancel(self._position_save_after_id)
            except tk.TclError:
                pass
        self._position_save_after_id = self.root.after(350, self._save_window_position)

    def _save_window_position(self):
        self._position_save_after_id = None
        try:
            if self.root.state() != "normal":
                return
            x = int(self.root.winfo_x())
            y = int(self.root.winfo_y())
            # Ignore transient coordinates reported during minimize/restore.
            if x < -50000 or y < -50000:
                return
            save_window_position(x, y, self.window_position_path)
        except (OSError, tk.TclError, ValueError):
            # A read-only profile or a window closing during a move should not
            # prevent the application from closing normally.
            pass

    def on_close(self):
        """Cancel active work, stop audio, save position, and close the application."""
        self._stop_hear_pixels(update_status=False)
        audio_cancel = getattr(self, "_pixel_audio_export_cancel_event", None)
        if audio_cancel is not None:
            audio_cancel.set()
        audio_thread = getattr(self, "_pixel_audio_export_thread", None)
        if audio_thread is not None and audio_thread.is_alive():
            audio_thread.join(timeout=1.0)
        if self.active_video_export_control is not None:
            self.active_video_export_control.cancel()
        if self._position_save_after_id is not None:
            try:
                self.root.after_cancel(self._position_save_after_id)
            except tk.TclError:
                pass
            self._position_save_after_id = None
        self._save_window_position()
        try:
            self._remember_workspace_visual_preferences()
        except (AttributeError, tk.TclError, OSError, ValueError):
            pass
        try:
            save_pixel_length_probabilities(
                self.pixel_width_probabilities, self.pixel_height_probabilities
            )
        except (AttributeError, OSError, ValueError):
            pass
        self.root.destroy()

    def _selected_random_settings(self):
        """Return the fixed PCG64DXSM generator and request a fresh seed."""
        return DEFAULT_RANDOM_GENERATOR, None

    def _on_grayscale_change(self):
        """Toggle grayscale independently for the selected workspace."""
        global GRAYSCALE_MODE_ENABLED, GRAYSCALE_COLOR_DEPTH
        if getattr(self, "_active_generator_workspace", "random") == "3d":
            GRAYSCALE_MODE_ENABLED = bool(self.grayscale_var.get())
            try:
                GRAYSCALE_COLOR_DEPTH = int(self.depth_var.get())
            except (TypeError, ValueError):
                GRAYSCALE_COLOR_DEPTH = 24
            self._remember_workspace_visual_preferences("3d")
            if (self.current_image_type == "3d" and getattr(self, "_voxel3d_scene", None)
                    and not self._workspace_operation_busy()):
                self._recolor_voxel3d_current_scene()
            else:
                self.status_var.set("3D grayscale preference saved for the next voxel render.")
            return
        GRAYSCALE_MODE_ENABLED = bool(self.grayscale_var.get())
        self._remember_workspace_visual_preferences()
        self._update_hear_pixels_controls()
        try:
            GRAYSCALE_COLOR_DEPTH = int(self.depth_var.get())
        except (TypeError, ValueError):
            GRAYSCALE_COLOR_DEPTH = 1
        self._pixelated_preview_cache = None
        if self.base_image is not None and not self.is_generating:
            self._refresh_image_preview()
        state = "enabled" if GRAYSCALE_MODE_ENABLED else "disabled"
        workspace = (
            "Fractal Generator" if self._active_visual_preferences_mode == "fractal"
            else "Random Pixel Generator"
        )
        self.status_var.set(f"Grayscale {state} for {workspace} and its exports.")

    def show_pixel_probability_settings(self):
        """Open independent weighted-probability controls for pixel width and height."""
        existing = getattr(self, "_pixel_probability_dialog", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.deiconify()
                    existing.lift()
                    existing.focus_force()
                    return
            except tk.TclError:
                pass

        dialog = tk.Toplevel(self.root)
        self._pixel_probability_dialog = dialog
        dialog.title("Pixel Width & Height Probabilities")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.columnconfigure(0, weight=1)
        dialog.columnconfigure(1, weight=1)

        ttk.Label(
            dialog,
            text=(
                "Set the chance of each 1–4 pixel run. Changing one value "
                "automatically redistributes the other three so each group "
                "always totals 100%."
            ),
            justify="left", wraplength=540,
        ).grid(row=0, column=0, columnspan=2, padx=12, pady=(12, 8), sticky="w")

        self._pixel_probability_scales = {"width": [], "height": []}
        self._pixel_probability_value_labels = {"width": [], "height": []}
        for column, (dimension, title, values) in enumerate((
            ("width", "Pixel width", list(self.pixel_width_probabilities)),
            ("height", "Pixel height", list(self.pixel_height_probabilities)),
        )):
            group = ttk.LabelFrame(dialog, text=title, padding=(8, 6))
            group.grid(row=1, column=column, padx=(12 if column == 0 else 6, 6 if column == 0 else 12),
                       pady=4, sticky="nsew")
            group.columnconfigure(1, weight=1)
            for index, probability in enumerate(values):
                ttk.Label(group, text=f"{index + 1} pixel", width=8).grid(
                    row=index, column=0, padx=(0, 3), pady=4, sticky="w"
                )
                scale = tk.Scale(
                    group, from_=0, to=100, resolution=1, orient="horizontal",
                    showvalue=False, length=165, highlightthickness=0, bd=0,
                    command=lambda value, d=dimension, i=index:
                        self._on_pixel_probability_scale(d, i, value),
                )
                scale.grid(row=index, column=1, padx=2, pady=1, sticky="ew")
                scale.set(probability)
                value_label = ttk.Label(group, text=f"{probability}%", width=5, anchor="e")
                value_label.grid(row=index, column=2, padx=(4, 0), sticky="e")
                self._pixel_probability_scales[dimension].append(scale)
                self._pixel_probability_value_labels[dimension].append(value_label)

        self._pixel_probability_updating = False
        self._refresh_pixel_probability_dialog_values()

        footer = ttk.Frame(dialog)
        footer.grid(row=2, column=0, columnspan=2, padx=12, pady=(8, 12), sticky="ew")
        self.pixel_probability_summary_var = tk.StringVar(
            value="Width total: 100%    Height total: 100%"
        )
        ttk.Label(footer, textvariable=self.pixel_probability_summary_var).pack(side="left")
        ttk.Button(footer, text="Reset to 25% each", command=self._reset_pixel_probabilities).pack(
            side="right", padx=(6, 0)
        )
        ttk.Button(footer, text="Close", command=dialog.destroy).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
        dialog.bind("<Destroy>", self._on_pixel_probability_dialog_destroy, add="+")
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dialog.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - dialog.winfo_height()) // 2)
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()

    def _on_pixel_probability_dialog_destroy(self, event=None):
        if event is not None and event.widget is not self._pixel_probability_dialog:
            return
        self._pixel_probability_dialog = None
        self._pixel_probability_scales = {"width": [], "height": []}
        self._pixel_probability_value_labels = {"width": [], "height": []}

    def _refresh_pixel_probability_dialog_values(self):
        """Refresh all slider positions and percentage labels without recursion."""
        self._pixel_probability_updating = True
        try:
            for dimension, values in ((
                "width", self.pixel_width_probabilities,
            ), ("height", self.pixel_height_probabilities)):
                for index, value in enumerate(values):
                    if index < len(self._pixel_probability_scales[dimension]):
                        self._pixel_probability_scales[dimension][index].set(value)
                        self._pixel_probability_value_labels[dimension][index].configure(
                            text=f"{value}%"
                        )
            summary = (
                f"Width total: {sum(self.pixel_width_probabilities)}%    "
                f"Height total: {sum(self.pixel_height_probabilities)}%"
            )
            if hasattr(self, "pixel_probability_summary_var"):
                self.pixel_probability_summary_var.set(summary)
        finally:
            self._pixel_probability_updating = False

    def _on_pixel_probability_scale(self, dimension, index, value):
        """Rebalance a distribution when one of its probability sliders moves."""
        if self._pixel_probability_updating:
            return
        if dimension == "width":
            current = self.pixel_width_probabilities
        elif dimension == "height":
            current = self.pixel_height_probabilities
        else:
            return
        updated = rebalance_pixel_probability_distribution(current, index, value)
        if dimension == "width":
            self.pixel_width_probabilities = updated
        else:
            self.pixel_height_probabilities = updated
        set_pixel_length_probabilities(
            width=self.pixel_width_probabilities, height=self.pixel_height_probabilities
        )
        self._refresh_pixel_probability_dialog_values()
        try:
            save_pixel_length_probabilities(
                self.pixel_width_probabilities, self.pixel_height_probabilities
            )
        except OSError as exc:
            self.status_var.set(f"Could not save pixel probabilities: {exc}")
        if getattr(self, "current_image_type", None) == "random" and self.base_image is not None:
            self._pixelated_preview_cache = None
            getattr(self, "_refresh_hear_pixels_audio_source", lambda: False)()
            self._refresh_image_preview()
        self.status_var.set(
            "Pixel probabilities updated — "
            f"width {self.pixel_width_probabilities}; "
            f"height {self.pixel_height_probabilities}."
        )

    def _reset_pixel_probabilities(self):
        """Restore equal probabilities for all four horizontal and vertical lengths."""
        self.pixel_width_probabilities = DEFAULT_PIXEL_WIDTH_PROBABILITIES
        self.pixel_height_probabilities = DEFAULT_PIXEL_HEIGHT_PROBABILITIES
        set_pixel_length_probabilities(
            width=self.pixel_width_probabilities, height=self.pixel_height_probabilities
        )
        self._refresh_pixel_probability_dialog_values()
        try:
            save_pixel_length_probabilities(
                self.pixel_width_probabilities, self.pixel_height_probabilities
            )
        except OSError as exc:
            self.status_var.set(f"Could not save pixel probabilities: {exc}")
        if getattr(self, "current_image_type", None) == "random" and self.base_image is not None:
            self._pixelated_preview_cache = None
            getattr(self, "_refresh_hear_pixels_audio_source", lambda: False)()
            self._refresh_image_preview()
        self.status_var.set("Pixel probabilities reset to 25% each for width and height.")

    def _sync_black_pixel_distribution_for_workspace(self, mode):
        """Keep a restored Random Pixel or 3D preview aligned with the shared slider."""
        if self._workspace_operation_busy():
            return False
        try:
            selected = normalize_black_pixel_percentage(self.black_pixel_percent_var.get())
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return False

        if mode == "random":
            source_image = getattr(self, "_random_unmodified_base_image", None)
            applied = getattr(self, "_random_black_pixel_percent_applied", None)
            if not isinstance(source_image, Image.Image) or applied == selected:
                return False
            try:
                self.base_image = apply_live_black_pixel_distribution(
                    source_image, selected,
                    pixel_size=getattr(self, "_random_black_pixel_block_size", 1),
                    depth=getattr(self, "current_depth", None),
                )
                self._random_black_pixel_percent_applied = selected
                self._pixelated_preview_cache = None
                self._refresh_image_preview()
                self._save_workspace_render_state("random")
                return True
            except Exception as exc:
                self.status_var.set(f"Could not synchronize Random Pixel black distribution: {exc}")
                return False

        if mode == "3d":
            scene = getattr(self, "_voxel3d_scene", None)
            if not isinstance(scene, dict) or int(scene.get("black_pixel_percent", 0)) == selected:
                return False
            try:
                self._voxel3d_scene = apply_black_pixel_distribution_to_voxel_scene(
                    scene, selected
                )
                return bool(self._render_voxel3d_current(commit=True))
            except Exception as exc:
                self.status_var.set(f"Could not synchronize 3D black distribution: {exc}")
                return False
        return False

    def _on_black_pixel_percent_change(self, value=None):
        """Snap, persist and live-update the current Random Pixel preview."""
        try:
            raw = self.black_pixel_percent_var.get() if value is None else float(value)
            selected = max(0, min(50, int(round(float(raw) / 10.0) * 10)))
            selected = normalize_black_pixel_percentage(selected)
            self.black_pixel_percent_var.set(selected)
            self.black_pixel_percent_label_var.set(f"{selected}%")
            save_black_pixel_percentage(selected)
        except (AttributeError, TypeError, ValueError, OSError, tk.TclError):
            selected = DEFAULT_BLACK_PIXEL_PERCENT
            if hasattr(self, "black_pixel_percent_var"):
                self.black_pixel_percent_var.set(selected)
            if hasattr(self, "black_pixel_percent_label_var"):
                self.black_pixel_percent_label_var.set(f"{selected}%")
            return

        if (getattr(self, "current_image_type", None) == "random"
                and getattr(self, "base_image", None) is not None
                and not getattr(self, "is_generating", False)):
            source_image = getattr(self, "_random_unmodified_base_image", None)
            if isinstance(source_image, Image.Image):
                try:
                    self.base_image = apply_live_black_pixel_distribution(
                        source_image, selected,
                        pixel_size=getattr(self, "_random_black_pixel_block_size", 1),
                        depth=getattr(self, "current_depth", None),
                    )
                    self._random_black_pixel_percent_applied = selected
                    self._pixelated_preview_cache = None
                    # Update the active PCM source immediately after replacing
                    # base_image. Do this before the potentially expensive
                    # visual preview render so playback adopts the new samples
                    # at the next audio callback boundary.
                    playback = getattr(self, "_pixel_audio_playback", None)
                    playback_finished = getattr(playback, "finished_event", None)
                    audio_was_playing = (
                        playback is not None
                        and (playback_finished is None or not playback_finished.is_set())
                    )
                    audio_updated = getattr(
                        self, "_refresh_hear_pixels_audio_source", lambda: False
                    )()
                    self._refresh_image_preview()
                    if audio_was_playing and not audio_updated:
                        self.status_var.set(
                            f"Black pixel distribution updated to {selected}%, but the active "
                            "audio stream did not accept the refresh. Stop and restart playback."
                        )
                    elif audio_was_playing:
                        self.status_var.set(
                            f"Black pixel distribution updated live: {selected}%. "
                            "The active audio stream now uses the updated pixels."
                        )
                    else:
                        self.status_var.set(
                            f"Black pixel distribution updated live: {selected}%. "
                            "The same generated pixel pattern is preserved."
                        )
                    return
                except Exception as exc:
                    self.status_var.set(f"Could not update black pixel preview: {exc}")
                    return

        if (getattr(self, "_active_generator_workspace", None) == "3d"
                and getattr(self, "current_image_type", None) == "3d"
                and isinstance(getattr(self, "_voxel3d_scene", None), dict)
                and not getattr(self, "is_generating", False)):
            try:
                self._voxel3d_scene = apply_black_pixel_distribution_to_voxel_scene(
                    self._voxel3d_scene, selected
                )
                if self._render_voxel3d_current(commit=True):
                    self.current_depth = int(self._voxel3d_scene.get("color_depth", self.depth_var.get()))
                    self.current_color_count = int(self._voxel3d_scene.get("occupied_voxels", 0))
                    self.status_var.set(
                        f"3D black pixel distribution updated live: {selected}%. "
                        "The same voxel colors and positions are preserved."
                    )
                    return
                self.status_var.set("Could not refresh the 3D preview after changing black distribution.")
                return
            except Exception as exc:
                self.status_var.set(f"Could not update 3D black pixel distribution: {exc}")
                return

        if getattr(self, "current_image_type", None) == "random" and getattr(self, "base_image", None) is not None:
            self.status_var.set(
                f"Black pixel distribution set to {selected}%. "
                "Generate a new image to enable live preview for this render."
            )
        else:
            self.status_var.set(
                f"Black pixel distribution saved at {selected}%. "
                "It will apply to the next Random Pixel generation."
            )

    def _on_pixel_width_change(self):
        """Refresh the current random image and active audio using width mode."""
        if getattr(self, "current_image_type", None) == "random":
            getattr(self, "_refresh_hear_pixels_audio_source", lambda: False)()
            self._refresh_image_preview()
            state = "enabled (random 1–4 pixel widths)" if self.random_pixel_width_var.get() else "disabled (uniform widths)"
            self.status_var.set(f"Pixel width {state}.")

    def _on_pixel_height_change(self):
        """Refresh the current random image and active audio using height mode."""
        if getattr(self, "current_image_type", None) == "random":
            getattr(self, "_refresh_hear_pixels_audio_source", lambda: False)()
            self._refresh_image_preview()
            state = "enabled (random 1–4 pixel heights)" if self.random_pixel_height_var.get() else "disabled (uniform heights)"
            self.status_var.set(f"Pixel height {state}.")

    def _recolor_voxel3d_current_scene(self):
        """Apply new 3D color depth/grayscale while preserving voxel positions."""
        scene = getattr(self, "_voxel3d_scene", None)
        if not isinstance(scene, dict) or self.current_image_type != "3d":
            return False
        try:
            depth = int(self.depth_var.get())
            if depth not in COLOR_DEPTH_OPTIONS:
                raise ValueError("Unsupported 3D color depth.")
            low_bit_palette = (
                palette_for_depth(self.low_bit_palettes, depth) if depth <= 4 else None
            )
            recolored = recolor_voxel_scene(
                scene,
                color_depth=depth,
                grayscale=bool(self.grayscale_var.get()),
                rng=create_random_generator(DEFAULT_RANDOM_GENERATOR, None),
                low_bit_palette=low_bit_palette,
                black_pixel_percent=normalize_black_pixel_percentage(
                    self.black_pixel_percent_var.get()
                ),
            )
            self._voxel3d_scene = recolored
            self._voxel3d_render_info = dict(getattr(self, "_voxel3d_render_info", {}) or {})
            rendered = self._render_voxel3d_current()
            if rendered:
                self.current_depth = depth
                self.current_color_count = int(recolored.get("occupied_voxels", 0))
                self._save_workspace_render_state("3d")
                self._update_image_status()
                self.status_var.set(
                    f"3D voxel colors updated: {depth}-bit"
                    f"{' grayscale' if self.grayscale_var.get() else ' color'}; "
                    "voxel positions and shape preserved."
                )
            return rendered
        except Exception as exc:
            self.status_var.set(f"Could not update 3D voxel colors: {exc}")
            return False

    def _persist_voxel_preferences(self):
        """Persist 3D shape, voxel, backend and view controls."""
        values = {
            "object_shape": self.voxel_object_shape_var.get(),
            "voxel_shape": self.voxel_pixel_shape_var.get(),
            "voxel_size": int(self.voxel_size_var.get()),
            "backend": self.voxel_backend_var.get(),
            "screen_effect": self.voxel_screen_effect_var.get(),
            "screen_shape": self.voxel_screen_shape_var.get(),
            "video_rotation_degrees": int(
                getattr(self, "_workspace_video_rotation_degrees", {}).get(
                    "3d", self._voxel_preferences.get("video_rotation_degrees", 0)
                )
            ),
            "video_rotation_x_degrees": int(
                self.voxel_video_rotation_x_var.get()
                if hasattr(self, "voxel_video_rotation_x_var")
                else self._voxel_preferences.get("video_rotation_x_degrees", 0)
            ),
            "video_rotation_z_degrees": int(
                self.voxel_video_rotation_z_var.get()
                if hasattr(self, "voxel_video_rotation_z_var")
                else self._voxel_preferences.get("video_rotation_z_degrees", 0)
            ),
            "video_random_scene_mode_version": 1,
            "zoom_limit_version": 2,
            **getattr(self, "_voxel3d_view_state", {}),
        }
        self._voxel_preferences = normalize_voxel_preferences(values)
        try:
            save_voxel_preferences(self._voxel_preferences, self.voxel_preferences_path)
        except OSError as exc:
            self.status_var.set(f"3D settings could not be saved: {exc}")

    def _on_voxel3d_option_change(self, _event=None):
        """Apply voxel shape/size and backend changes to the live 3D preview."""
        try:
            size = int(self.voxel_size_var.get())
        except (TypeError, ValueError, tk.TclError):
            size = 4
        size = max(1, min(32, size))
        self.voxel_size_var.set(size)
        self.voxel_size_label_var.set(f"{size}×{size}×{size}")

        scene = getattr(self, "_voxel3d_scene", None)
        active_scene = (
            getattr(self, "_active_generator_workspace", None) == "3d"
            and getattr(self, "current_image_type", None) == "3d"
            and isinstance(scene, dict)
        )
        old_preferences = getattr(self, "_voxel_preferences", {}) or {}
        old_backend = old_preferences.get("backend", "Automatic")
        new_voxel_shape = str(self.voxel_pixel_shape_var.get())
        new_backend = str(self.voxel_backend_var.get())
        size_changed = isinstance(scene, dict) and size != int(scene.get("voxel_size", size))
        shape_changed = isinstance(scene, dict) and new_voxel_shape != scene.get("voxel_shape")
        backend_changed = new_backend != old_backend
        self._persist_voxel_preferences()

        if self._workspace_operation_busy():
            self.status_var.set("3D settings saved; the current operation must finish before they can be applied.")
            return "break"

        if active_scene:
            if size_changed:
                self.status_var.set(f"Rebuilding voxel scene at {size}×{size}×{size}...")
                # Preserve the current color random stream when only voxel size
                # changes. Geometry is regenerated, but the palette and indexed
                # color sequence remain stable instead of being reshuffled.
                color_seed = scene.get("color_seed")
                if color_seed is None:
                    self.generate_3d_pixels()
                else:
                    self.generate_3d_pixels(preserve_color_seed=color_seed)
            elif shape_changed:
                # Voxel geometry is unchanged; replace only the visible voxel
                # primitive and immediately reproject the existing scene.
                updated_scene = dict(scene)
                updated_scene["voxel_shape"] = new_voxel_shape
                self._voxel3d_scene = updated_scene
                self.status_var.set(f"Applying {new_voxel_shape.lower()} voxels to the current scene...")
                if self._render_voxel3d_current():
                    self._save_workspace_render_state("3d")
            elif backend_changed:
                self.status_var.set(f"Updating 3D preview using {new_backend} backend...")
                self._render_voxel3d_current()
            else:
                self.status_var.set("3D settings are up to date.")
        else:
            self.status_var.set("3D settings saved. Generate 3D Pixels to create the voxel object.")
        return "break"

    def _on_voxel3d_boundary_change(self, _event=None):
        """Apply a changed invisible boundary to the existing 3D preview immediately."""
        self._persist_voxel_preferences()
        boundary = self.voxel_object_shape_var.get()
        if self._workspace_operation_busy():
            self.status_var.set(
                f"{boundary} boundary selected; the current 3D operation must finish first."
            )
            return "break"
        has_current_scene = (
            getattr(self, "_active_generator_workspace", None) == "3d"
            and getattr(self, "current_image_type", None) == "3d"
            and isinstance(getattr(self, "_voxel3d_scene", None), dict)
        )
        if has_current_scene:
            self.status_var.set(f"Applying {boundary.lower()} boundary to the current voxel scene...")
            # Rebuild voxel positions inside the newly selected invisible
            # boundary; generation runs on the existing background worker.
            self.generate_3d_pixels()
        else:
            self.status_var.set(
                f"{boundary} boundary selected. Generate 3D Pixels to create the voxel object."
            )
        return "break"

    def generate_3d_pixels(self, preserve_color_seed=None):
        """Start a voxel scene, optionally retaining its existing color pattern."""
        if self._workspace_operation_busy():
            return
        try:
            width = int(self.width_var.get())
            height = int(self.height_var.get())
            depth = int(self.depth_var.get())
            voxel_size = int(self.voxel_size_var.get())
            if width < 1 or height < 1 or width > IMAGE_MAX_SIDE or height > IMAGE_MAX_SIDE or width * height > IMAGE_MAX_PIXELS:
                raise ValueError("The selected output resolution exceeds RPG Studio's image limits.")
            if depth not in COLOR_DEPTH_OPTIONS:
                raise ValueError("Choose a supported color depth: 1, 2, 4, 8, 16 or 24 bits.")
            if voxel_size not in VOXEL_SIZE_OPTIONS:
                raise ValueError("Voxel size must be between 1×1×1 and 32×32×32.")
            object_shape = self.voxel_object_shape_var.get()
            voxel_shape = self.voxel_pixel_shape_var.get()
            backend = self.voxel_backend_var.get()
            if object_shape not in VOXEL_OBJECT_SHAPES or voxel_shape not in VOXEL_PIXEL_SHAPES:
                raise ValueError("Choose a valid 3D boundary and voxel shape.")
            if backend not in ("Automatic", "OpenCL GPU", "CPU"):
                raise ValueError("Choose Automatic, OpenCL GPU or CPU for 3D computation.")
        except (TypeError, ValueError, tk.TclError) as exc:
            messagebox.showerror("Invalid 3D settings", str(exc))
            return

        self._active_generator_workspace = "3d"
        self._activate_color_depth_mode("3d")
        self._activate_workspace_visual_preferences("3d")
        self._update_workspace_navigation_state()
        self._update_workspace_control_states(busy=True)
        self.is_generating = True
        self._set_action_buttons()
        self.progress.pack_forget()
        self._persist_voxel_preferences()
        selected_generator, selected_seed = self._selected_random_settings()
        low_bit_palette = (
            palette_for_depth(self.low_bit_palettes, depth) if depth <= 4 else None
        )
        view_state = dict(self._voxel3d_view_state)
        self.status_var.set(
            f"Generating {object_shape.lower()} voxel object: {width} × {height}, "
            f"{voxel_size}×{voxel_size}×{voxel_size} voxels, up to 50% occupancy..."
        )
        threading.Thread(
            target=self._voxel3d_worker,
            args=(
                width, height, object_shape, voxel_shape, voxel_size, depth,
                bool(self.grayscale_var.get()), backend, selected_generator,
                selected_seed, low_bit_palette, view_state,
                normalize_black_pixel_percentage(self.black_pixel_percent_var.get()),
                preserve_color_seed,
            ),
            daemon=True,
        ).start()

    def _voxel3d_worker(
        self, width, height, object_shape, voxel_shape, voxel_size, depth,
        grayscale, backend, random_generator, random_seed, low_bit_palette, view_state,
        black_pixel_percent=0, color_seed=None,
    ):
        """Generate and project voxels off the Tk UI thread."""
        try:
            # Warm the compiled cube rasterizer on this background worker so
            # the first live switch from Sphere voxels to large Cube voxels
            # never stalls the Tk event loop with a JIT compilation pause.
            warm_up_cube_rasterizer()
            rng = create_random_generator(random_generator, random_seed)
            scene = generate_voxel_scene(
                width, height, object_shape=object_shape, voxel_shape=voxel_shape,
                voxel_size=voxel_size, color_depth=depth, grayscale=grayscale,
                rng=rng, low_bit_palette=low_bit_palette,
                black_pixel_percent=black_pixel_percent,
                color_seed=color_seed,
            )
            if scene["occupied_voxels"] <= 0:
                raise ValueError(
                    "No whole voxel fits inside this object at the selected output resolution "
                    "while respecting the 50% occupancy limit. Choose a smaller voxel size "
                    "or a higher output resolution."
                )
            opencl_renderer = None
            selected_backend = "CPU"
            if backend != "CPU":
                try:
                    opencl_renderer = get_opencl_renderer()
                    selected_backend = "GPU"
                except Exception:
                    if backend == "OpenCL GPU":
                        raise
            try:
                image, render_info = render_voxel_scene(
                    scene,
                    rotation_x=view_state.get("rotation_x", 22.0),
                    rotation_y=view_state.get("rotation_y", -28.0),
                    rotation_z=view_state.get("rotation_z", 0.0),
                    zoom=view_state.get("zoom", 1.0),
                    pan_x=view_state.get("pan_x", 0.0),
                    pan_y=view_state.get("pan_y", 0.0),
                    backend=selected_backend,
                    opencl_renderer=opencl_renderer,
                    orientation_matrix=view_state.get("orientation_matrix"),
                )
            except Exception:
                if backend != "Automatic" or selected_backend != "GPU":
                    raise
                image, render_info = render_voxel_scene(
                    scene,
                    rotation_x=view_state.get("rotation_x", 22.0),
                    rotation_y=view_state.get("rotation_y", -28.0),
                    rotation_z=view_state.get("rotation_z", 0.0),
                    zoom=view_state.get("zoom", 1.0),
                    pan_x=view_state.get("pan_x", 0.0),
                    pan_y=view_state.get("pan_y", 0.0),
                    backend="CPU", opencl_renderer=None,
                    orientation_matrix=view_state.get("orientation_matrix"),
                )
                render_info["fallback_reason"] = "OpenCL unavailable or failed; used CPU projection."
            view_state["zoom"] = float(render_info.get("zoom", view_state.get("zoom", 1.0)))
            self.voxel3d_result_queue.put(("success", image, scene, view_state, render_info))
        except Exception as exc:
            self.voxel3d_result_queue.put(("error", str(exc)))

    def _poll_voxel3d_result(self):
        try:
            result = self.voxel3d_result_queue.get_nowait()
        except queue.Empty:
            self.root.after(80, self._poll_voxel3d_result)
            return
        self.is_generating = False
        self._set_action_buttons()
        if result[0] == "error":
            self.status_var.set("3D voxel generation failed.")
            if getattr(self, "_active_generator_workspace", None) == "3d":
                messagebox.showerror("3D generation failed", result[1])
        else:
            _, image, scene, view_state, render_info = result
            try:
                displayed_image = self._apply_voxel3d_appearance_to_image(image)
            except Exception:
                displayed_image = image
            state = {
                "base_image": image,
                "image": displayed_image,
                "current_depth": int(scene["color_depth"]),
                "current_color_count": int(scene["occupied_voxels"]),
                "current_image_type": "3d",
                "current_fractal_type": DEFAULT_FRACTAL_TYPE,
                "current_fractal_view_state": None,
                "current_render_backend": render_info.get("backend"),
                "current_render_device": None,
                "current_numba_threads": None,
                "current_render_seconds": None,
                "current_backend_setup_seconds": None,
                "current_render_reason": render_info.get("fallback_reason"),
                "pixelated_preview_cache": None,
                "pixel_width_seed": None,
                "pixel_height_seed": None,
                "cursor_rotation_operations": [],
                "pixel_doubling_backend": None,
                "cursor_rotation_backend": None,
                "fractal_history": [],
                "fractal_history_index": -1,
                "voxel3d_scene": scene,
                "voxel3d_view_state": dict(view_state),
                "voxel3d_render_info": dict(render_info),
            }
            self._workspace_render_states["3d"] = state
            self._voxel3d_scene = scene
            self._voxel3d_view_state = dict(view_state)
            self._voxel3d_render_info = dict(render_info)
            selected_workspace = getattr(self, "_active_generator_workspace", "random")
            self._sync_selected_workspace_preferences()
            if selected_workspace == "3d":
                self._restore_workspace_render_state("3d")
                self._update_image_status()
                self.status_var.set(
                    f"3D {scene['object_shape'].lower()} generated: "
                    f"{scene['occupied_voxels']:,} voxels, "
                    f"{scene['occupancy_fraction']:.1%} occupancy, "
                    f"{render_info.get('backend', 'CPU')} projection, "
                    f"{render_info.get('rasterizer', 'Pillow CPU')} rasterization."
                )
                self.save_button.configure(state="normal")
            else:
                self.status_var.set(
                    "3D voxel render completed and saved in its workspace; "
                    f"the {selected_workspace} preview remains displayed."
                )
            self._update_workspace_control_states(busy=False)
            self._update_random_video_resolution_restriction_ui(busy=False)
        self.root.after(80, self._poll_voxel3d_result)

    def _apply_voxel3d_appearance_to_image(self, source_image):
        """Apply 3D screen effects and silhouettes while preserving RGBA transparency."""
        return apply_voxel_appearance(
            source_image,
            screen_effect=getattr(self, "applied_voxel_screen_effect", "None"),
            screen_shape=getattr(self, "applied_voxel_screen_shape", "Default"),
        )

    def _refresh_voxel3d_appearance(self, commit=True):
        """Reapply the 3D appearance controls without rerendering voxel geometry."""
        if self.current_image_type != "3d" or self.base_image is None:
            return False
        try:
            displayed = self._apply_voxel3d_appearance_to_image(self.base_image)
            render_info = getattr(self, "_voxel3d_render_info", {}) or {}
            if render_info.get("interactive_preview"):
                target_size = tuple(render_info.get("output_size", displayed.size))
                if target_size != displayed.size:
                    displayed = displayed.resize(target_size, Image.Resampling.NEAREST)
            self.image = displayed
            self.show_preview()
            if commit:
                self._save_workspace_render_state("3d")
                if hasattr(self, "save_button"):
                    self.save_button.configure(state="normal")
            return True
        except Exception as exc:
            self.status_var.set(f"Could not apply 3D appearance: {exc}")
            return False

    def _render_voxel3d_current(self, commit=True, interactive_preview=False):
        """Reproject voxels; use a reduced preview during mouse drags."""
        scene = getattr(self, "_voxel3d_scene", None)
        if not isinstance(scene, dict) or self.current_image_type != "3d":
            return False
        view = self._voxel3d_view_state
        backend_choice = self.voxel_backend_var.get()
        renderer = None
        selected_backend = "CPU"
        if not interactive_preview and backend_choice != "CPU":
            try:
                renderer = get_opencl_renderer()
                selected_backend = "GPU"
            except Exception:
                if backend_choice == "OpenCL GPU":
                    self.status_var.set("OpenCL GPU is unavailable; choose Automatic or CPU.")
                    return False
        try:
            image, info = render_voxel_scene(
                scene,
                rotation_x=view["rotation_x"], rotation_y=view["rotation_y"],
                rotation_z=view["rotation_z"], zoom=view["zoom"],
                pan_x=view["pan_x"], pan_y=view["pan_y"],
                backend=selected_backend, opencl_renderer=renderer,
                orientation_matrix=view.get("orientation_matrix"),
                interactive_preview=interactive_preview,
            )
        except Exception as exc:
            if backend_choice == "Automatic" and selected_backend == "GPU":
                image, info = render_voxel_scene(
                    scene,
                    rotation_x=view["rotation_x"], rotation_y=view["rotation_y"],
                    rotation_z=view["rotation_z"], zoom=view["zoom"],
                    pan_x=view["pan_x"], pan_y=view["pan_y"], backend="CPU",
                    orientation_matrix=view.get("orientation_matrix"),
                    interactive_preview=interactive_preview,
                )
                info["fallback_reason"] = str(exc)
            else:
                self.status_var.set(f"3D preview update failed: {exc}")
                return False
        self.base_image = image  # Unmodified transparent voxel raster for future appearance changes.
        self._voxel3d_view_state["zoom"] = float(info.get("zoom", self._voxel3d_view_state["zoom"]))
        self._voxel3d_render_info = dict(info)
        if not self._refresh_voxel3d_appearance(commit=False):
            return False
        if commit:
            self._save_workspace_render_state("3d")
            self._persist_voxel_preferences()
        return True

    def _commit_voxel3d_view(self):
        """Persist a completed pan/rotation gesture once, not on each motion event."""
        self._save_workspace_render_state("3d")
        self._persist_voxel_preferences()

    def _on_voxel3d_pan_start(self, event):
        # Button-1 is pan only. Clear any stale Button-3 or 2D drag state first.
        self._voxel3d_rotation_drag = None
        self._cursor_rotation_drag = None
        self._pan_drag = None
        self._voxel3d_pan_drag = None
        if self._voxel3d_scene is None or self._preview_coordinates(event.x, event.y) is None:
            return "break"
        if self._workspace_operation_busy():
            return "break"
        left, top, display_width, display_height = self.preview_bounds
        image_width, image_height = self.image.size
        scale = min(display_width / max(1, image_width), display_height / max(1, image_height))
        self._voxel3d_pan_drag = {
            "start_x": int(event.x), "start_y": int(event.y),
            "base_pan_x": float(self._voxel3d_view_state["pan_x"]),
            "base_pan_y": float(self._voxel3d_view_state["pan_y"]),
            "scale": max(scale, 1e-9),
        }
        self.canvas.configure(cursor="fleur")
        return "break"

    def _on_voxel3d_pan_motion(self, event):
        drag = self._voxel3d_pan_drag
        if drag is None:
            return "break"
        self._voxel3d_view_state["pan_x"] = drag["base_pan_x"] + (int(event.x) - drag["start_x"]) / drag["scale"]
        self._voxel3d_view_state["pan_y"] = drag["base_pan_y"] + (int(event.y) - drag["start_y"]) / drag["scale"]
        self._render_voxel3d_current(commit=False, interactive_preview=True)
        return "break"

    def _on_voxel3d_pan_end(self, event):
        if self._voxel3d_pan_drag is None:
            return "break"
        # Capture the release coordinate in case Tk did not send a final motion.
        self._on_voxel3d_pan_motion(event)
        self._voxel3d_pan_drag = None
        self.canvas.configure(cursor="")
        # Restore the complete voxel cloud and final output resolution once.
        self._render_voxel3d_current(commit=True, interactive_preview=False)
        return "break"

    def _on_voxel3d_rotation_start(self, event):
        """Start one deterministic world-axis rotation gesture."""
        self._voxel3d_pan_drag = None
        self._pan_drag = None
        self._cursor_rotation_drag = None
        self._voxel3d_rotation_drag = None
        if self._voxel3d_scene is None or self._preview_coordinates(event.x, event.y) is None:
            return "break"
        if self._workspace_operation_busy():
            return "break"
        base_matrix = view_orientation_matrix(self._voxel3d_view_state)
        self._voxel3d_rotation_drag = {
            "start_x": int(event.x),
            "start_y": int(event.y),
            "base": dict(self._voxel3d_view_state),
            "base_matrix": base_matrix,
            "axis": None,
            "z_reference_vector": None,
        }
        self.canvas.configure(cursor="crosshair")
        return "break"

    def _on_voxel3d_rotation_motion(self, event):
        drag = self._voxel3d_rotation_drag
        if drag is None:
            return "break"
        dx = int(event.x) - drag["start_x"]
        dy = int(event.y) - drag["start_y"]

        # Wait for a stable 20px direction vector. A single gesture is then
        # locked to one axis until release; it is never reclassified mid-drag.
        if drag.get("axis") is None:
            selected_axis = classify_rotation_axis(
                dx, dy, minimum_drag=20.0, diagonal_ratio=0.65
            )
            if selected_axis is None:
                return "break"
            drag["axis"] = selected_axis
            if selected_axis == "Z":
                length = math.hypot(dx, dy)
                drag["z_reference_vector"] = (dx / length, dy / length)

        axis = drag["axis"]
        speed = 0.6
        if axis == "Y":
            angle = dx * speed
        elif axis == "X":
            angle = dy * speed
        else:
            ref_x, ref_y = drag["z_reference_vector"]
            angle = (dx * ref_x + dy * ref_y) * speed

        # Pre-multiply the delta so X/Y/Z refer to fixed world axes rather
        # than changing local Euler axes after successive rotations.
        orientation = apply_world_axis_rotation(
            drag["base_matrix"], axis, angle
        )
        view = dict(drag["base"])
        view["orientation_matrix"] = orientation.tolist()
        view["rotation_x"], view["rotation_y"], view["rotation_z"] = (
            orientation_matrix_to_euler(orientation)
        )
        self._voxel3d_view_state = view
        self._render_voxel3d_current(commit=False, interactive_preview=True)
        self.status_var.set(f"3D object rotation: world {axis}-axis (locked for this drag)")
        return "break"

    def _on_voxel3d_rotation_end(self, event):
        if self._voxel3d_rotation_drag is None:
            return "break"
        self._on_voxel3d_rotation_motion(event)
        self._voxel3d_rotation_drag = None
        self.canvas.configure(cursor="")
        # Mouse-up is the quality boundary: render all voxels at full resolution.
        self._render_voxel3d_current(commit=True, interactive_preview=False)
        return "break"

    def _zoom_voxel3d(self, x, y, factor):
        if self._voxel3d_scene is None or self._workspace_operation_busy():
            return "break"
        if self._preview_coordinates(x, y) is None:
            return "break"
        # The rotated boundary and projected voxel footprint determine the
        # true full-frame zoom ceiling, not just the unrotated side length.
        view = self._voxel3d_view_state
        maximum_zoom = maximum_zoom_for_scene(
            self._voxel3d_scene,
            view["rotation_x"], view["rotation_y"], view["rotation_z"],
            orientation_matrix=view.get("orientation_matrix"),
        )
        view["zoom"] = max(
            0.05, min(maximum_zoom, view["zoom"] * factor)
        )
        self._render_voxel3d_current()
        return "break"

    def _on_3d_voxel_mousewheel(self, event):
        delta = int(getattr(event, "delta", 0))
        if delta == 0:
            return "break"
        steps = max(0.25, min(4.0, abs(delta) / 120.0))
        factor = 1.1 ** steps if delta > 0 else 1.0 / (1.1 ** steps)
        return self._zoom_voxel3d(event.x, event.y, factor)

    def generate_image(self):
        """Generate a random source image using the current controls."""
        self._start_image_generation("random")

    def generate_fractal(self):
        """Generate a randomized view of the currently selected fractal family."""
        self._start_image_generation(
            "fractal", fractal_type=self.fractal_type_var.get()
        )

    def _start_image_generation(self, image_type, fractal_type=None, fractal_view_state=None):
        if (self.is_generating or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return
        self._stop_hear_pixels(update_status=False)

        # Each generator owns its own remembered color depth. Switch before
        # read_settings() so the worker receives the correct mode-specific value.
        self._activate_color_depth_mode(image_type)
        self._activate_workspace_visual_preferences(image_type)
        self._active_generator_workspace = "fractal" if image_type == "fractal" else "random"
        self._update_workspace_navigation_state()
        self._update_workspace_control_states(busy=False)
        settings = self.read_settings()
        if settings is None:
            return
        width, height, depth, pixel_size = settings
        selected_generator, selected_seed = self._selected_random_settings()
        bilinear = bool(self.bilinear_var.get())
        if image_type == "fractal":
            fractal_type = fractal_type or self.fractal_type_var.get()
            if fractal_type not in FRACTAL_TYPE_OPTIONS:
                messagebox.showerror("Invalid fractal type", "Choose a supported fractal family.")
                return
        else:
            fractal_type = None

        self.is_generating = True
        self._set_action_buttons()
        self.progress.pack_forget()
        rendering_mode = self.rendering_mode_var.get()
        if image_type == "fractal":
            if rendering_mode == "Automatic":
                self.status_var.set(
                    f"Benchmarking CPU vs OpenCL GPU for {fractal_type} at "
                    f"{width} × {height}, generator: {selected_generator}..."
                )
            elif rendering_mode == "GPU":
                self.status_var.set(
                    f"Preparing OpenCL GPU rendering for {fractal_type}: "
                    f"{width} × {height}, generator: {selected_generator}..."
                )
            else:
                saved_tuning = load_numba_thread_tuning()
                detail = (
                    f"{saved_tuning['selected_threads']} optimized CPU threads"
                    if saved_tuning else "automatic CPU thread tuning"
                )
                self.status_var.set(
                    f"Preparing Numba CPU rendering for {fractal_type}: "
                    f"{width} × {height}, {detail}, generator: {selected_generator}..."
                )
        else:
            self.status_var.set(
                f"Generating random image: {width} × {height}, {depth}-bit, "
                f"{pixel_size}×{pixel_size} pixel blocks, "
                f"generator: {selected_generator}, "
                f"screen effect: {self.applied_screen_effect}..."
            )
        self.resize_window_to_image(width, height)

        custom_palette_stops = (
            list(self.active_palette_stops)
            if image_type == "fractal" and fractal_view_state is None and self.active_palette_stops
            else None
        )
        threading.Thread(
            target=self._image_worker,
            args=(
                width, height, depth, image_type, fractal_type, rendering_mode,
                fractal_view_state, custom_palette_stops, self.active_palette_name,
                palette_for_depth(self.low_bit_palettes, depth),
                selected_generator, selected_seed,
                bool(self.random_pixel_width_var.get())
                if image_type == "random" and hasattr(self, "random_pixel_width_var")
                else False,
                normalize_black_pixel_percentage(self.black_pixel_percent_var.get())
                if image_type == "random" and hasattr(self, "black_pixel_percent_var")
                else DEFAULT_BLACK_PIXEL_PERCENT,
                pixel_size if image_type == "random" else 1,
            ),
            daemon=True,
        ).start()

    def _image_worker(
        self, width, height, depth, image_type="random",
        fractal_type=DEFAULT_FRACTAL_TYPE,
        rendering_mode=DEFAULT_RENDERING_MODE,
        fractal_view_state=None,
        custom_palette_stops=None,
        custom_palette_name="Random",
        low_bit_palette=None,
        random_generator=DEFAULT_RANDOM_GENERATOR,
        random_seed=None,
        random_pixel_width=False,
        black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT,
        pixel_size=1,
    ):
        try:
            rng = create_random_generator(random_generator, random_seed)
            render_info = None
            resulting_view_state = None
            if image_type == "fractal":
                backend_setup_started = time.perf_counter()
                fractal_seed = rng.effective_seed if fractal_view_state is None else None
                selected_backend = rendering_mode.upper()
                renderer = None
                thread_info = None

                if rendering_mode == "Automatic":
                    render_info = auto_select_fractal_backend(
                        width, height, fractal_type
                    )
                    selected_backend = render_info["backend"]
                    renderer = render_info.get("renderer")
                    thread_info = render_info.get("thread_info")
                elif selected_backend == "CPU":
                    thread_info = auto_optimize_numba_threads()
                    render_info = {
                        "backend": "CPU",
                        "device": None,
                        "cpu_threads": int(thread_info["selected_threads"]),
                        "thread_info": thread_info,
                        "reason": "CPU rendering was selected manually.",
                    }
                elif selected_backend == "GPU":
                    renderer = get_opencl_renderer()
                    render_info = {
                        "backend": "GPU",
                        "device": renderer.device,
                        "cpu_threads": None,
                        "thread_info": None,
                        "reason": "GPU rendering was selected manually.",
                        "renderer": renderer,
                    }
                else:
                    raise ValueError(f"Unsupported rendering mode: {rendering_mode!r}")

                backend_setup_seconds = time.perf_counter() - backend_setup_started
                render_started = time.perf_counter()
                try:
                    image, color_count, resulting_view_state = generate_fractal_image(
                        width,
                        height,
                        depth,
                        fractal_type=fractal_type,
                        compute_backend=selected_backend,
                        opencl_renderer=renderer,
                        view_state=fractal_view_state,
                        rng=rng,
                        return_view_state=True,
                        custom_palette=custom_palette_stops,
                        custom_index_palette=low_bit_palette if depth <= 4 else None,
                    )
                    resulting_view_state["palette_name"] = (
                        custom_palette_name if custom_palette_stops else
                        str(fractal_view_state.get("palette_name", "Random")) if isinstance(fractal_view_state, dict) else "Random"
                    )
                except Exception as gpu_exc:
                    # Automatic mode may recover from a transient OpenCL error.
                    # Explicit GPU mode remains strict and reports the problem.
                    if rendering_mode != "Automatic" or selected_backend != "GPU":
                        raise
                    thread_info = auto_optimize_numba_threads()
                    image, color_count, resulting_view_state = generate_fractal_image(
                        width, height, depth, fractal_type=fractal_type,
                        compute_backend="CPU", view_state=fractal_view_state,
                        rng=create_random_generator(random_generator, fractal_seed) if fractal_seed is not None else rng,
                        return_view_state=True, custom_palette=custom_palette_stops,
                        custom_index_palette=low_bit_palette if depth <= 4 else None,
                    )
                    resulting_view_state["palette_name"] = (
                        custom_palette_name if custom_palette_stops else
                        str(fractal_view_state.get("palette_name", "Random")) if isinstance(fractal_view_state, dict) else "Random"
                    )
                    render_info = {
                        "backend": "CPU",
                        "device": None,
                        "cpu_threads": int(thread_info["selected_threads"]),
                        "thread_info": thread_info,
                        "reason": f"OpenCL failed; safely fell back to CPU: {gpu_exc}",
                        "fallback": True,
                    }
                render_seconds = time.perf_counter() - render_started
                render_info["render_seconds"] = render_seconds
                render_info["backend_setup_seconds"] = backend_setup_seconds
            else:
                image, color_count, random_source_image = generate_random_image(
                    width, height, depth,
                    custom_palette=low_bit_palette if depth <= 4 else None,
                    rng=rng, black_pixel_percent=black_pixel_percent,
                    pixel_size=pixel_size, return_source_image=True,
                )

            if image_type == "fractal":
                random_source_image = None
            self.result_queue.put(
                (
                    "success", image, width, height, depth, color_count,
                    image_type, fractal_type, render_info, resulting_view_state,
                    bool(image_type == "fractal" and fractal_view_state is None),
                    random_source_image, int(pixel_size) if image_type == "random" else 1,
                )
            )
        except Exception as exc:
            self.result_queue.put(("error", str(exc)))

    def _poll_image_result(self):
        try:
            result = self.result_queue.get_nowait()
        except queue.Empty:
            self.root.after(60, self._poll_image_result)
            return

        self.is_generating = False
        self._set_action_buttons()

        if result[0] == "error":
            self.status_var.set("Image generation failed.")
            self.show_preview()
            messagebox.showerror("Generation failed", result[1])
        else:
            (
                _, self.base_image, width, height, depth, color_count,
                image_type, fractal_type, render_info, fractal_view_state, new_fractal_generation,
            ) = result[:11]
            self._random_unmodified_base_image = (
                result[11] if image_type == "random" and len(result) > 11 else None
            )
            self._random_black_pixel_block_size = (
                int(result[12]) if image_type == "random" and len(result) > 12 else 1
            )
            self._random_black_pixel_percent_applied = (
                normalize_black_pixel_percentage(self.black_pixel_percent_var.get())
                if image_type == "random" and hasattr(self, "black_pixel_percent_var")
                else None
            )
            selected_workspace = getattr(
                self, "_active_generator_workspace", image_type
            )
            # The operation can finish after the user has switched workspaces.
            # Process its preview with the originating workspace's settings,
            # cache that render, then restore whichever workspace is selected.
            activate_depth = getattr(self, "_activate_color_depth_mode", None)
            if callable(activate_depth):
                activate_depth(image_type)
            activate_visuals = getattr(self, "_activate_workspace_visual_preferences", None)
            if callable(activate_visuals):
                activate_visuals(image_type)
            self._pixelated_preview_cache = None
            # A fractal pan/zoom/undo/redo re-renders the same logical image
            # from a new viewport. Keep its manual cursor-centered rotation
            # operations so the rotated presentation survives navigation.
            # A newly generated fractal or a newly generated random image is
            # a different source image, so those operations must be cleared.
            if image_type != "fractal" or new_fractal_generation:
                self._cursor_rotation_operations = []
            self._cursor_rotation_drag = None
            self.current_depth = depth
            self.current_color_count = color_count
            self.current_image_type = image_type
            image_seed_bytes = np.asarray(self.base_image).tobytes()
            self._pixel_width_seed = (
                int.from_bytes(
                    hashlib.blake2b(image_seed_bytes, digest_size=8).digest(),
                    "little",
                )
                if image_type == "random" else None
            )
            self._pixel_height_seed = (
                int.from_bytes(
                    hashlib.blake2b(image_seed_bytes, digest_size=8, person=b"pg-px-height").digest(),
                    "little",
                )
                if image_type == "random" else None
            )
            self._set_pixel_interaction_hint_visible(image_type)
            self.current_render_backend = (
                render_info.get("backend") if image_type == "fractal" and render_info else None
            )
            self.current_numba_threads = (
                int(render_info["cpu_threads"])
                if image_type == "fractal" and render_info and render_info.get("cpu_threads")
                else None
            )
            self.current_render_device = (
                opencl_device_label(render_info["device"])
                if image_type == "fractal" and render_info and render_info.get("device") is not None
                else None
            )
            self.current_render_seconds = (
                float(render_info["render_seconds"])
                if image_type == "fractal" and render_info and render_info.get("render_seconds") is not None
                else None
            )
            self.current_backend_setup_seconds = (
                float(render_info["backend_setup_seconds"])
                if image_type == "fractal" and render_info and render_info.get("backend_setup_seconds") is not None
                else None
            )
            self.current_render_reason = (
                str(render_info.get("reason"))
                if image_type == "fractal" and render_info and render_info.get("reason")
                else None
            )
            if image_type == "fractal":
                self.current_fractal_type = fractal_type or DEFAULT_FRACTAL_TYPE
                self.current_fractal_view_state = fractal_view_state
            else:
                self.current_fractal_view_state = None
                self._reset_fractal_history(None)
            self._on_pixel_size_change()
            self.save_button.configure(state="normal")
            if image_type == "fractal" and isinstance(fractal_view_state, dict):
                if new_fractal_generation:
                    self._reset_fractal_history(fractal_view_state)
                    if self.gallery_auto_save_var.get():
                        try:
                            self._save_current_fractal_to_gallery(auto_saved=True)
                        except Exception as gallery_exc:
                            self.status_var.set(f"Fractal rendered; gallery save failed: {gallery_exc}")
                elif self.fractal_history_index >= 0 and self.fractal_history_index < len(self.fractal_history):
                    self.fractal_history[self.fractal_history_index] = dict(fractal_view_state)
                else:
                    self._reset_fractal_history(fractal_view_state)
            save_workspace_state = getattr(self, "_save_workspace_render_state", None)
            if callable(save_workspace_state):
                save_workspace_state(image_type)
            else:
                RandomPixelGenerator._save_workspace_render_state(self, image_type)
            if selected_workspace != image_type:
                # Restore the selected workspace's control values after the
                # background result has been stored under its own generator.
                if callable(activate_depth):
                    activate_depth(selected_workspace)
                if callable(activate_visuals):
                    activate_visuals(selected_workspace)
                restore_workspace_state = getattr(
                    self, "_restore_workspace_render_state", None
                )
                if callable(restore_workspace_state):
                    restore_workspace_state(selected_workspace)
                else:
                    RandomPixelGenerator._restore_workspace_render_state(
                        self, selected_workspace
                    )
                self.status_var.set(
                    f"{image_type.title()} render completed and saved. "
                    f"Showing the {selected_workspace.title()} workspace."
                )
                if hasattr(self, "workspace_subtitle_label"):
                    if self.image is None:
                        action = {
                            "random": "Generate Pixels",
                            "fractal": "Generate Fractal",
                            "3d": "Generate 3D Pixels",
                        }.get(selected_workspace, "Generate Pixels")
                        self.workspace_subtitle_label.configure(
                            text=f"No {selected_workspace.title()} render yet · use {action} to create content"
                        )
                    else:
                        label = {"random": "Pixel", "fractal": "Fractal", "3d": "3D voxel"}.get(
                            selected_workspace, "Pixel"
                        )
                        self.workspace_subtitle_label.configure(
                            text=f"Last {label} render restored · ready to continue"
                        )
            self._set_action_buttons()

        self.root.after(60, self._poll_image_result)

    def _export_voxel_video(self):
        """Start the shared H.264/H.265 MP4 workflow for the current 3D scene."""
        if (self.is_generating or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return
        scene = getattr(self, "_voxel3d_scene", None)
        if not isinstance(scene, dict):
            messagebox.showinfo(
                "Generate a 3D object first",
                "Generate a Sphere, Cube or Pyramid in 3D Pixel Generation before exporting a video.",
            )
            return
        try:
            width, height = (int(value) for value in scene["output_size"])
            duration_seconds = int(self.duration_var.get())
            fps = int(self._get_selected_fps())
            rotation_degrees = int(self.rotation_degrees_var.get())
            preferences = getattr(self, "_voxel_preferences", {}) or {}
            rotation_x_var = getattr(self, "voxel_video_rotation_x_var", None)
            rotation_z_var = getattr(self, "voxel_video_rotation_z_var", None)
            rotation_x_degrees = int(
                rotation_x_var.get() if rotation_x_var is not None
                else preferences.get("video_rotation_x_degrees", 0)
            )
            rotation_z_degrees = int(
                rotation_z_var.get() if rotation_z_var is not None
                else preferences.get("video_rotation_z_degrees", 0)
            )
            rotation_direction = str(self.rotation_direction_var.get())
            video_codec = str(self.video_codec_var.get())
            voxel_backend = str(self.voxel_backend_var.get())
            encoder_mode = str(self.rendering_mode_var.get())
            if not VIDEO_MIN_SECONDS <= duration_seconds <= VIDEO_MAX_SECONDS:
                raise ValueError("Video duration must be between 1 and 60 seconds.")
            if fps not in VIDEO_FPS_OPTIONS:
                raise ValueError("Frame rate must be 30, 60 or 120 FPS.")
            if not -360 <= rotation_degrees <= 360:
                raise ValueError("Object Y rotation must be between -360 and 360 degrees.")
            if not -360 <= rotation_x_degrees <= 360:
                raise ValueError("Object X rotation must be between -360 and 360 degrees.")
            if not -360 <= rotation_z_degrees <= 360:
                raise ValueError("Object Z rotation must be between -360 and 360 degrees.")
            if rotation_direction not in ("Clockwise", "Counterclockwise"):
                raise ValueError("Choose a valid object rotation direction.")
            if voxel_backend not in ("Automatic", "OpenCL GPU", "CPU"):
                raise ValueError("Choose Automatic, OpenCL GPU or CPU for 3D rendering.")
            if encoder_mode not in ("Automatic", "CPU", "GPU"):
                raise ValueError("Choose Automatic, CPU or GPU for video encoding.")
            validate_video_dimensions(width, height, video_codec)
        except (KeyError, TypeError, ValueError, tk.TclError) as exc:
            messagebox.showerror("Invalid 3D video settings", str(exc))
            return

        bitrate_kbps = _video_bitrate_for_resolution(
            width, height, VIDEO_DEFAULT_BITRATE_KBPS
        )
        default_name, export_number = next_export_filename("3d", ".mp4")
        output_path = filedialog.asksaveasfilename(
            title=f"Export 3D {video_codec} video",
            initialfile=default_name,
            defaultextension=".mp4",
            filetypes=[("MP4 video (H.264 / H.265)", "*.mp4")],
        )
        if not output_path:
            return
        save_export_sequence_number(export_number)

        scene_snapshot = dict(scene)
        for key in ("positions", "colors", "low_bit_palette"):
            value = scene_snapshot.get(key)
            if isinstance(value, np.ndarray):
                scene_snapshot[key] = np.ascontiguousarray(value).copy()
        view_state = dict(getattr(self, "_voxel3d_view_state", {}) or {})
        orientation = view_state.get("orientation_matrix")
        if orientation is not None:
            view_state["orientation_matrix"] = np.asarray(orientation, dtype=np.float32).copy()
        screen_effect = str(getattr(self, "applied_voxel_screen_effect", "None"))
        screen_shape = str(getattr(self, "applied_voxel_screen_shape", "Default"))
        total_frames = duration_seconds * fps

        self.is_exporting_video = True
        video_cancel_control = VideoExportControl()
        self.active_video_export_control = video_cancel_control
        self._set_action_buttons()
        self.current_video_fps = fps
        self.current_video_frames = total_frames
        self.current_video_duration = duration_seconds
        self.current_video_codec = video_codec
        self.current_video_bitrate_kbps = bitrate_kbps
        self.current_video_quality_mode = False
        self.progress.configure(maximum=total_frames, value=0)
        self.progress.pack(fill="x", padx=12, pady=(0, 5))
        self.status_var.set(
            f"Exporting 3D {scene.get('object_shape', 'voxel').lower()} video: "
            f"{width} × {height}, {duration_seconds}s at {fps} FPS, "
            f"fresh random 3D scene per frame, rotations X/Y/Z: "
            f"{rotation_x_degrees}° / {rotation_degrees}° / {rotation_z_degrees}° "
            f"({rotation_direction.lower()}), "
            f"{video_codec}, {bitrate_kbps // 1000} Mbit/s..."
        )
        threading.Thread(
            target=self._voxel_video_worker,
            args=(
                output_path, scene_snapshot, view_state, duration_seconds, fps,
                bitrate_kbps, rotation_degrees, rotation_direction,
                voxel_backend, encoder_mode, video_codec, video_cancel_control,
                screen_effect, screen_shape, rotation_x_degrees, rotation_z_degrees,
            ),
            daemon=True,
        ).start()

    def _voxel_video_worker(
        self, output_path, scene, view_state, duration_seconds, fps,
        bitrate_kbps, rotation_degrees, rotation_direction, voxel_backend,
        encoder_mode, video_codec, cancel_control, screen_effect, screen_shape,
        rotation_x_degrees=0, rotation_z_degrees=0,
    ):
        """Render and encode 3D MP4 frames on a worker thread."""
        try:
            def report_progress(frame_number):
                self.video_queue.put(("progress", frame_number))

            video_info = encode_voxel_rotation_video(
                output_path,
                scene,
                view_state,
                duration_seconds=duration_seconds,
                fps=fps,
                bitrate_kbps=bitrate_kbps,
                rotation_degrees=rotation_degrees,
                rotation_direction=rotation_direction,
                voxel_backend=voxel_backend,
                encoder_mode=encoder_mode,
                video_codec=video_codec,
                cancel_control=cancel_control,
                screen_effect=screen_effect,
                screen_shape=screen_shape,
                progress_callback=report_progress,
                rotation_x_degrees=rotation_x_degrees,
                rotation_z_degrees=rotation_z_degrees,
            )
            if cancel_control is not None:
                cancel_control.check()
            self.video_queue.put(("success", output_path, video_info))
        except VideoExportCancelled:
            removed, cleanup_error = _remove_incomplete_video_file(output_path)
            self.video_queue.put(("cancelled", output_path, removed, cleanup_error))
        except Exception as exc:
            if cancel_control is not None and cancel_control.cancelled:
                removed, cleanup_error = _remove_incomplete_video_file(output_path)
                self.video_queue.put(("cancelled", output_path, removed, cleanup_error))
            else:
                self.video_queue.put(("error", str(exc)))

    def export_video(self):
        if (
            getattr(self, "_active_generator_workspace", None) == "3d"
            or getattr(self, "current_image_type", None) == "3d"
        ):
            return self._export_voxel_video()
        if (self.is_generating or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return
        if self.image is None:
            messagebox.showinfo(
                "Generate an image first",
                "Generate a random image or fractal before exporting a video.",
            )
            return

        source_type = "fractal" if self.current_image_type == "fractal" else "random"
        width, height = self.image.size
        if source_type == "fractal":
            messagebox.showinfo(
                "Use Fractal Animation Studio",
                self._current_video_export_restriction_message(),
            )
            return
        pixel_size_for_export = int(self.pixel_size_var.get())
        random_limit_message = random_video_export_resolution_limit_message(
            source_type, pixel_size_for_export, width, height
        )
        if random_limit_message:
            messagebox.showwarning("1×1 Random Video Resolution Limit", random_limit_message)
            return
        video_codec = self.video_codec_var.get()
        try:
            validate_video_dimensions(width, height, video_codec)
        except ValueError as exc:
            messagebox.showerror("Video resolution too large", str(exc))
            return
        source_image = (
            self.image.copy().convert("RGB") if source_type == "fractal" else None
        )

        duration_seconds = int(self.duration_var.get())
        fps = self._get_selected_fps()
        export_pixel_size = int(self.pixel_size_var.get()) if source_type == "random" else 1
        bitrate_kbps = _video_bitrate_for_resolution(
            width, height, VIDEO_DEFAULT_BITRATE_KBPS
        )
        if (
            source_type == "random" and 2 <= export_pixel_size <= 32
            and normalize_video_codec(video_codec) == "h264"
        ):
            # Resolve the same encoder mode as the worker so the displayed
            # bitrate description matches the actual command line.
            encoder_mode = (
                "CPU" if str(self.rendering_mode_var.get()).strip().capitalize() == "Cpu"
                else "Automatic"
            )
            try:
                profile_encoder = select_video_encoder(
                    video_codec, quality_mode=False, encoder_mode=encoder_mode
                )
            except Exception as exc:
                messagebox.showerror("Video encoder unavailable", str(exc))
                return
            bitrate_kbps = _random_pixel_cpu_h264_bitrate_kbps(
                export_pixel_size, profile_encoder, bitrate_kbps
            )
        rotation_degrees = int(self.rotation_degrees_var.get())
        rotation_direction = self.rotation_direction_var.get()
        total_frames = fps * duration_seconds
        quality_mode = (
            source_type == "random"
            and _random_video_uses_quality_mode(export_pixel_size, width, height)
        )
        default_name, export_number = next_export_filename(source_type, ".mp4")
        output_path = filedialog.asksaveasfilename(
            title=f"Export {video_codec} video",
            initialfile=default_name,
            defaultextension=".mp4",
            filetypes=[("MP4 video (H.264 / H.265)", "*.mp4")],
        )
        if not output_path:
            return
        save_export_sequence_number(export_number)

        self.is_exporting_video = True
        video_cancel_control = VideoExportControl()
        self.active_video_export_control = video_cancel_control
        self._set_action_buttons()
        self.current_video_fps = fps
        self.current_video_frames = total_frames
        self.current_video_duration = duration_seconds
        self.current_video_codec = video_codec
        self.current_video_bitrate_kbps = bitrate_kbps
        self.current_video_quality_mode = quality_mode
        self.progress.configure(maximum=total_frames, value=0)
        self.progress.pack(fill="x", padx=12, pady=(0, 5))
        if source_type == "random":
            export_depth = int(self.current_depth or self.depth_var.get())
            export_pixel_size = int(self.pixel_size_var.get())
            export_bilinear = bool(self.bilinear_var.get())
            source_description = (
                f"fresh random frames, {export_depth}-bit, "
                f"{export_pixel_size}×{export_pixel_size} pixels"
            )
        else:
            export_depth = None
            export_pixel_size = 1
            export_bilinear = False
            source_description = "the current fractal image"
        if quality_mode:
            quality_maxrate = (
                _h264_quality_mode_maxrate_kbps(width, height, fps)
                if normalize_video_codec(video_codec) == "h264"
                else _hevc_quality_mode_maxrate_kbps(width, height, fps)
            )
            rate_description = (
                f"constrained quality (max {quality_maxrate // 1000} Mbit/s)"
            )
        else:
            rate_description = f"fixed target {bitrate_kbps // 1000} Mbit/s"
        selected_generator, selected_seed = self._selected_random_settings()
        export_palette = None
        if source_type == "random" and export_depth is not None and export_depth <= 8:
            export_palette = indexed_palette_from_image(
                getattr(self, "base_image", None), export_depth
            )
            if export_palette is None:
                export_palette = palette_for_depth(
                    getattr(self, "low_bit_palettes", {}), export_depth
                )
        self.status_var.set(
            f"Exporting {source_description} as {video_codec}: {width} × {height}, "
            f"{duration_seconds} seconds, {fps} fps, {rate_description}, "
            f"rotating {rotation_degrees}° {rotation_direction.lower()}, "
            f"generator: {selected_generator}, "
            f"effect: {self.applied_screen_effect}..."
        )

        threading.Thread(
            target=self._video_worker,
            args=(
                output_path, source_type, source_image, width, height,
                duration_seconds, fps, bitrate_kbps, rotation_degrees,
                rotation_direction, export_depth, export_pixel_size,
                export_bilinear, self.rendering_mode_var.get(), video_codec,
                video_cancel_control, self.applied_screen_effect, export_palette,
                selected_generator, selected_seed, getattr(self, "applied_screen_shape", "Default"),
            ),
            kwargs={
                "random_pixel_width": bool(self.random_pixel_width_var.get()) if hasattr(self, "random_pixel_width_var") else False,
                "random_pixel_height": bool(self.random_pixel_height_var.get()) if hasattr(self, "random_pixel_height_var") else False,
                "black_pixel_percent": normalize_black_pixel_percentage(self.black_pixel_percent_var.get()) if source_type == "random" and hasattr(self, "black_pixel_percent_var") else DEFAULT_BLACK_PIXEL_PERCENT,
            },
            daemon=True,
        ).start()

    def export_gif(self):
        """Export a preset-resolution animated GIF at the selected frame rate."""
        if getattr(self, "current_image_type", None) == "3d":
            messagebox.showinfo("3D GIF export", "3D voxel GIF export is not part of this first 3D workspace build. Save the transparent PNG instead.")
            return
        if (self.is_generating or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return

        try:
            depth = int(self.depth_var.get())
            pixel_size = int(self.pixel_size_var.get())
            duration_seconds = int(self.gif_duration_var.get())
            gif_resolution = normalize_gif_resolution(self.gif_resolution_var.get())
            gif_fps = normalize_gif_fps(
                self.gif_fps_var.get() if hasattr(self, "gif_fps_var") else GIF_DEFAULT_FPS
            )
            if depth not in COLOR_DEPTH_OPTIONS:
                raise ValueError("Select one of the available color depths: 1, 2, 4, 8, 16 or 24 bits.")
            if not 1 <= pixel_size <= 32:
                raise ValueError("Pixel size must be between 1x1 and 32x32.")
            if not GIF_MIN_SECONDS <= duration_seconds <= GIF_MAX_SECONDS:
                raise ValueError(
                    f"GIF duration must be between {GIF_MIN_SECONDS} and {GIF_MAX_SECONDS} seconds."
                )
        except ValueError as exc:
            messagebox.showerror("Invalid GIF settings", str(exc))
            return
        bilinear = bool(self.bilinear_var.get())
        screen_effect = self.applied_screen_effect
        rotation_var = getattr(self, "rotation_degrees_var", None)
        direction_var = getattr(self, "rotation_direction_var", None)
        rotation_degrees = int(rotation_var.get()) if rotation_var is not None else 0
        rotation_direction = (
            str(direction_var.get()) if direction_var is not None else "Clockwise"
        )

        gif_width, gif_height = gif_resolution
        total_frames = duration_seconds * gif_fps

        default_name, export_number = next_export_filename(
            getattr(self, "current_image_type", "random"), ".gif"
        )
        output_path = filedialog.asksaveasfilename(
            title="Export animated GIF",
            initialfile=default_name,
            defaultextension=".gif",
            filetypes=[("Animated GIF", "*.gif")],
        )
        if not output_path:
            return
        save_export_sequence_number(export_number)

        self.is_exporting_gif = True
        self.current_gif_duration = duration_seconds
        self.current_gif_resolution = gif_resolution
        self.current_gif_fps = gif_fps
        self.current_gif_frames = total_frames
        self._set_action_buttons()
        self.progress.configure(maximum=total_frames, value=0)
        self.progress.pack(fill="x", padx=12, pady=(0, 5))
        selected_generator, selected_seed = self._selected_random_settings()
        export_palette = None
        if depth <= 8 and getattr(self, "current_depth", depth) == depth:
            export_palette = indexed_palette_from_image(
                getattr(self, "base_image", None), depth
            )
        if export_palette is None and depth <= 4:
            export_palette = palette_for_depth(
                getattr(self, "low_bit_palettes", {}), depth
            )
        self.status_var.set(
            f"Exporting GIF: {gif_width} × {gif_height}, "
            f"{duration_seconds} seconds, {gif_fps} FPS ({total_frames} frames), "
            f"{depth}-bit source, {pixel_size}×{pixel_size} pixel blocks, "
            f"rotation: {rotation_degrees}° {rotation_direction.lower()}, "
            f"random generator: {DEFAULT_RANDOM_GENERATOR}, "
            f"screen effect: {screen_effect}..."
        )

        threading.Thread(
            target=self._gif_worker,
            args=(
                output_path, depth, pixel_size, bilinear,
                duration_seconds, gif_resolution, export_palette,
                screen_effect, selected_generator, selected_seed,
                rotation_degrees, rotation_direction, gif_fps,
                getattr(self, "applied_screen_shape", "Default"),
            ),
            kwargs={
                "random_pixel_width": bool(self.random_pixel_width_var.get()) if hasattr(self, "random_pixel_width_var") else False,
                "random_pixel_height": bool(self.random_pixel_height_var.get()) if hasattr(self, "random_pixel_height_var") else False,
                "black_pixel_percent": normalize_black_pixel_percentage(self.black_pixel_percent_var.get()) if hasattr(self, "black_pixel_percent_var") else DEFAULT_BLACK_PIXEL_PERCENT,
            },
            daemon=True,
        ).start()

    def _gif_worker(
        self, output_path, depth, pixel_size, bilinear,
        duration_seconds, gif_resolution, custom_palette=None,
        screen_effect="None", random_generator=DEFAULT_RANDOM_GENERATOR,
        random_seed=None, rotation_degrees=0, rotation_direction="Clockwise",
        gif_fps=GIF_DEFAULT_FPS, screen_shape="Default",
        random_pixel_width=False, random_pixel_height=False,
        black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT,
    ):
        try:
            gif_fps = normalize_gif_fps(gif_fps)
            black_pixel_percent = normalize_black_pixel_percentage(black_pixel_percent)
            def report_progress(frame_number):
                self.gif_queue.put(("progress", frame_number))

            encode_random_gif(
                output_path,
                depth,
                pixel_size=pixel_size,
                duration_seconds=duration_seconds,
                bilinear=bilinear,
                progress_callback=report_progress,
                resolution=gif_resolution,
                custom_palette=custom_palette if depth <= 8 else None,
                screen_effect=screen_effect,
                random_generator=random_generator,
                random_seed=random_seed,
                rotation_degrees=rotation_degrees,
                rotation_direction=rotation_direction,
                fps=gif_fps,
                screen_shape=screen_shape,
                random_pixel_width=random_pixel_width,
                random_pixel_height=random_pixel_height,
                black_pixel_percent=black_pixel_percent,
            )
            self.gif_queue.put(("success", output_path))
        except Exception as exc:
            self.gif_queue.put(("error", str(exc)))

    def _poll_gif_result(self):
        try:
            while True:
                result = self.gif_queue.get_nowait()
                if result[0] == "progress":
                    completed = result[1]
                    self.progress.configure(value=completed)
                    self.status_var.set(
                        f"Encoding GIF: frame {completed}/{self.current_gif_frames} "
                        f"({completed / self.current_gif_fps:.2f}/{self.current_gif_duration} seconds)"
                    )
                elif result[0] == "success":
                    self.is_exporting_gif = False
                    self.progress.configure(value=self.current_gif_frames)
                    self._set_action_buttons()
                    self.status_var.set(f"Saved animated GIF: {result[1]}")
                    messagebox.showinfo(
                        "GIF export complete",
                        f"Your {self.current_gif_resolution[0]} × "
                        f"{self.current_gif_resolution[1]}, "
                        f"{self.current_gif_duration}-second animated GIF "
                        f"({self.current_gif_frames} frames, {self.current_gif_fps} FPS) has been saved:\n\n"
                        + result[1],
                    )
                    self.progress.pack_forget()
                elif result[0] == "error":
                    self.is_exporting_gif = False
                    self._set_action_buttons()
                    self.progress.pack_forget()
                    self.status_var.set("GIF export failed.")
                    messagebox.showerror("GIF export failed", result[1])
        except queue.Empty:
            pass

        self.root.after(80, self._poll_gif_result)

    def cancel_video_export(self):
        """Cancel the active H.264/H.265 or Fractal Animation Studio export."""
        control = self.active_video_export_control
        if control is None or control.cancelled:
            return
        control.cancel()
        self.cancel_video_button.configure(text="Cancelling...", state="disabled")
        self.status_var.set("Cancelling export and removing the incomplete output file...")

    def _video_worker(
        self,
        output_path,
        source_type,
        source_image,
        width,
        height,
        duration_seconds,
        fps,
        bitrate_kbps,
        rotation_degrees,
        rotation_direction,
        export_depth,
        export_pixel_size,
        export_bilinear,
        rendering_mode="Automatic",
        video_codec=VIDEO_DEFAULT_CODEC,
        cancel_control=None,
        screen_effect="None",
        custom_palette=None,
        random_generator=DEFAULT_RANDOM_GENERATOR,
        random_seed=None,
        screen_shape="Default",
        random_pixel_width=False,
        random_pixel_height=False,
        black_pixel_percent=DEFAULT_BLACK_PIXEL_PERCENT,
    ):
        try:
            black_pixel_percent = normalize_black_pixel_percentage(black_pixel_percent)
            if cancel_control is not None:
                cancel_control.check()
            def report_progress(frame_number):
                self.video_queue.put(("progress", frame_number))

            if source_type == "random":
                # Every output frame gets a fresh pattern from the selected
                # PRNG. OpenCL accelerates batch rotation when GPU is available.
                video_info = encode_random_h264_video(
                    output_path,
                    width,
                    height,
                    export_depth,
                    duration_seconds=duration_seconds,
                    fps=fps,
                    bitrate_kbps=bitrate_kbps,
                    pixel_size=export_pixel_size,
                    progress_callback=report_progress,
                    bilinear=export_bilinear,
                    rotation_degrees=rotation_degrees,
                    rotation_direction=rotation_direction,
                    compute_backend=rendering_mode,
                    video_codec=video_codec,
                    cancel_control=cancel_control,
                    custom_palette=custom_palette if export_depth <= 8 else None,
                    screen_effect=screen_effect,
                    random_generator=random_generator,
                    random_seed=random_seed,
                    screen_shape=screen_shape,
                    random_pixel_width=random_pixel_width,
                    random_pixel_height=random_pixel_height,
                    black_pixel_percent=black_pixel_percent,
                )
            else:
                video_info = encode_rotating_image_h264_video(
                    output_path,
                    source_image,
                    duration_seconds=duration_seconds,
                    fps=fps,
                    bitrate_kbps=bitrate_kbps,
                    rotation_degrees=rotation_degrees,
                    rotation_direction=rotation_direction,
                    progress_callback=report_progress,
                    compute_backend=rendering_mode,
                    video_codec=video_codec,
                    cancel_control=cancel_control,
                )
            if cancel_control is not None:
                cancel_control.check()
            if not isinstance(video_info, dict):
                video_info = None
            self.video_queue.put(("success", output_path, video_info))
        except VideoExportCancelled:
            removed, cleanup_error = _remove_incomplete_video_file(output_path)
            self.video_queue.put(("cancelled", output_path, removed, cleanup_error))
        except Exception as exc:
            if cancel_control is not None and cancel_control.cancelled:
                removed, cleanup_error = _remove_incomplete_video_file(output_path)
                self.video_queue.put(("cancelled", output_path, removed, cleanup_error))
            else:
                self.video_queue.put(("error", str(exc)))

    def _poll_video_result(self):
        try:
            while True:
                result = self.video_queue.get_nowait()
                if result[0] == "progress":
                    if self.active_video_export_control is not None and self.active_video_export_control.cancelled:
                        continue
                    completed = result[1]
                    self.progress.configure(value=completed)
                    self.status_var.set(
                        f"Encoding {self.current_video_codec}: frame {completed}/{self.current_video_frames} "
                        f"({completed / self.current_video_fps:.1f}/"
                        f"{self.current_video_duration} seconds)"
                    )
                elif result[0] == "success":
                    self.is_exporting_video = False
                    self.active_video_export_control = None
                    self.progress.configure(value=self.current_video_frames)
                    self._set_action_buttons()
                    info = result[2] if len(result) > 2 and isinstance(result[2], dict) else {}
                    fallback_reason = info.get("fallback_reason")
                    encoder_fallback = info.get("encoder_fallback_reason")
                    if info.get("backend") == "GPU":
                        renderer_label = (
                            f"OpenCL GPU post-processing: {info.get('device') or 'GPU'}; "
                            "PCG64DXSM frame generation: CPU"
                        )
                    elif fallback_reason:
                        renderer_label = "CPU renderer (Automatic OpenCL fallback)"
                    else:
                        renderer_label = "CPU renderer"
                    codec_label = info.get("codec", video_codec_label(self.current_video_codec))
                    encoder_label = info.get("encoder_label", f"{codec_label} encoder")
                    self.status_var.set(
                        f"Saved {codec_label} MP4 ({encoder_label}; {renderer_label}): {result[1]}"
                    )
                    notes = []
                    if fallback_reason:
                        notes.append(
                            "Automatic rendering mode used the CPU because OpenCL was unavailable:\n"
                            + fallback_reason
                        )
                    if encoder_fallback:
                        notes.append(
                            f"NVENC was unavailable, so {codec_label} was encoded on the CPU:\n"
                            + encoder_fallback
                        )
                    completion_note = "\n\n" + "\n\n".join(notes) if notes else ""
                    quality_mode = bool(info.get("quality_mode", getattr(self, "current_video_quality_mode", False)))
                    rate_description = (
                        f"Rate control: {info.get('rate_control', 'Constrained constant-quality mode')}\n"
                        if quality_mode else
                        f"Target bitrate: {self.current_video_bitrate_kbps // 1000} Mbit/s\n"
                    )
                    messagebox.showinfo(
                        f"{codec_label} video export complete",
                        f"Your {self.current_video_duration}-second, "
                        f"{self.current_video_fps}-fps {codec_label} MP4 video has been saved.\n\n"
                        + rate_description
                        + f"Video encoder: {encoder_label}\n"
                        + f"Frame renderer: {renderer_label}\n\n" + result[1] + completion_note,
                    )
                    self.progress.pack_forget()
                elif result[0] == "cancelled":
                    self.is_exporting_video = False
                    self.active_video_export_control = None
                    self.progress.configure(value=0)
                    self.progress.pack_forget()
                    self._set_action_buttons()
                    removed = result[2] if len(result) > 2 else not os.path.exists(result[1])
                    cleanup_error = result[3] if len(result) > 3 else None
                    if removed:
                        self.status_var.set("Video export cancelled. Incomplete MP4 deleted.")
                    else:
                        self.status_var.set("Video export cancelled, but the incomplete MP4 could not be deleted.")
                        messagebox.showwarning(
                            "Incomplete video could not be deleted",
                            "The export was cancelled, but Windows still has the incomplete file locked. "
                            "Close any application using it and delete it manually.\n\n"
                            f"File: {result[1]}\nReason: {cleanup_error or 'File is still in use.'}",
                        )
                elif result[0] == "error":
                    self.is_exporting_video = False
                    self.active_video_export_control = None
                    self._set_action_buttons()
                    self.progress.pack_forget()
                    self.status_var.set("Video export failed.")
                    messagebox.showerror("Video export failed", result[1])
        except queue.Empty:
            pass

        self.root.after(80, self._poll_video_result)

    # ------------------------------------------------------------------
    # Fractal workspace: bookmarks, history, gallery and custom palettes
    # ------------------------------------------------------------------
    def _save_gallery_auto_save_preference(self):
        try:
            save_gallery_auto_save(self.gallery_auto_save_var.get())
        except OSError as exc:
            messagebox.showerror("Gallery preference", f"Could not save gallery preference: {exc}")

    def save_current_bookmark(self):
        if self.current_image_type != "fractal" or not isinstance(self.current_fractal_view_state, dict):
            messagebox.showinfo("Fractal bookmark", "Generate or load a fractal before saving a bookmark.")
            return
        name = simpledialog.askstring(
            "Save fractal bookmark", "Bookmark name:", parent=self.root,
            initialvalue=f"{self.current_fractal_type} view",
        )
        if not name or not name.strip():
            return
        width, height = self.base_image.size if self.base_image is not None else DEFAULT_IMAGE_RESOLUTION
        record = {
            "name": name.strip(),
            "created": datetime.now().isoformat(timespec="seconds"),
            "fractal_type": self.current_fractal_type,
            "view_state": dict(self.current_fractal_view_state),
            "width": int(width), "height": int(height),
            "depth": int(self.current_depth or int(self.depth_var.get())),
            "pixel_size": int(self.pixel_size_var.get()),
            "bilinear": bool(self.bilinear_var.get()),
            "screen_effect": self.applied_screen_effect,
            "screen_shape": self.applied_screen_shape,
        }
        self.bookmarks.append(record)
        try:
            save_fractal_bookmarks(self.bookmarks, self.bookmarks_path)
            self.status_var.set(f"Saved fractal bookmark: {record['name']}")
        except Exception as exc:
            self.bookmarks.pop()
            messagebox.showerror("Bookmark save failed", str(exc))

    def _restore_saved_view_settings(self, record):
        state = dict(record.get("view_state", {}))
        fractal_type = record.get("fractal_type", state.get("fractal_type", DEFAULT_FRACTAL_TYPE))
        if fractal_type not in FRACTAL_TYPE_OPTIONS:
            raise ValueError("The saved fractal type is not supported by this version.")
        width = int(record.get("width", self.width_var.get()))
        height = int(record.get("height", self.height_var.get()))
        if width <= 0 or height <= 0 or width * height > IMAGE_MAX_PIXELS:
            raise ValueError("The saved image dimensions are no longer supported.")
        self.width_var.set(str(width))
        self.height_var.set(str(height))
        for label, preset_width, preset_height in IMAGE_RESOLUTION_PRESETS:
            if (preset_width, preset_height) == (width, height):
                self.resolution_var.set(label)
                break
        self._activate_color_depth_mode("fractal")
        self._activate_workspace_visual_preferences("fractal")
        depth = int(record.get("depth", self.depth_var.get()))
        if depth in COLOR_DEPTH_OPTIONS:
            self.depth_var.set(str(depth))
            self._remember_color_depth_selection("fractal")
        pixel_size = int(record.get("pixel_size", self.pixel_size_var.get()))
        if 1 <= pixel_size <= 32:
            self.pixel_size_var.set(pixel_size)
            self._on_pixel_size_change()
        self.bilinear_var.set(bool(record.get("bilinear", self.bilinear_var.get())))
        saved_effect = str(record.get("screen_effect", self.applied_screen_effect))
        if saved_effect in SCREEN_EFFECT_OPTIONS:
            self.applied_screen_effect = saved_effect
            self.screen_effect_var.set(saved_effect)
        saved_shape = str(record.get("screen_shape", self.applied_screen_shape))
        if saved_shape in SCREEN_SHAPE_OPTIONS:
            self.applied_screen_shape = saved_shape
            self.screen_shape_var.set(saved_shape)
        # Legacy bookmark random-generator and random-seed values are ignored;
        # the application now uses PCG64DXSM exclusively.
        state["fractal_type"] = fractal_type
        self.current_fractal_type = fractal_type
        self.fractal_type_var.set(fractal_type)
        self.current_image_type = "fractal"
        if state.get("palette_stops"):
            self.active_palette_stops = normalize_palette_stops(state["palette_stops"])
            self.active_palette_name = str(state.get("palette_name", "Custom"))
            save_active_palette(self.active_palette_name)
        else:
            self.active_palette_stops = None
            self.active_palette_name = "Random"
            save_active_palette("Random")
        self._reset_fractal_history(state)
        self._render_fractal_view(state)

    def manage_bookmarks_dialog(self):
        self.bookmarks = load_fractal_bookmarks(self.bookmarks_path)
        window = tk.Toplevel(self.root)
        window.title("Fractal Bookmarks")
        window.transient(self.root)
        window.geometry("620x390")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1)
        listbox = tk.Listbox(window, height=14, activestyle="dotbox")
        listbox.grid(row=0, column=0, columnspan=3, sticky="nsew", padx=10, pady=10)
        scrollbar = ttk.Scrollbar(window, orient="vertical", command=listbox.yview)
        scrollbar.grid(row=0, column=3, sticky="ns", pady=10)
        listbox.configure(yscrollcommand=scrollbar.set)

        def refresh():
            listbox.delete(0, "end")
            for item in self.bookmarks:
                state = item.get("view_state", {})
                zoom = float(state.get("home_horizontal_span", 1.0)) / max(1e-14, float(state.get("horizontal_span", 1.0)))
                listbox.insert("end", f"{item.get('name', 'Untitled')}  |  {item.get('fractal_type', 'Fractal')}  |  {zoom:.2f}× zoom  |  {item.get('created', '')}")

        def load_selected():
            selection = listbox.curselection()
            if not selection:
                messagebox.showinfo("Fractal Bookmarks", "Select a bookmark first.", parent=window)
                return
            try:
                self._restore_saved_view_settings(self.bookmarks[selection[0]])
                window.destroy()
            except Exception as exc:
                messagebox.showerror("Could not load bookmark", str(exc), parent=window)

        def delete_selected():
            selection = listbox.curselection()
            if not selection:
                return
            item = self.bookmarks[selection[0]]
            if not messagebox.askyesno("Delete bookmark", f"Delete '{item.get('name', 'Untitled')}'?", parent=window):
                return
            del self.bookmarks[selection[0]]
            try:
                save_fractal_bookmarks(self.bookmarks, self.bookmarks_path)
                refresh()
            except Exception as exc:
                messagebox.showerror("Bookmark delete failed", str(exc), parent=window)

        ttk.Button(window, text="Load selected", command=load_selected).grid(row=1, column=0, sticky="w", padx=10, pady=(0, 10))
        ttk.Button(window, text="Delete selected", command=delete_selected).grid(row=1, column=1, sticky="w", padx=4, pady=(0, 10))
        ttk.Button(window, text="Close", command=window.destroy).grid(row=1, column=2, sticky="e", padx=10, pady=(0, 10))
        listbox.bind("<Double-Button-1>", lambda _event: load_selected())
        refresh()

    def _save_current_fractal_to_gallery(self, auto_saved=False):
        if self.current_image_type != "fractal" or self.image is None or not isinstance(self.current_fractal_view_state, dict):
            return None
        width, height = self.image.size
        metadata = {
            "name": f"{self.current_fractal_type} – {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "fractal_type": self.current_fractal_type,
            "view_state": dict(self.current_fractal_view_state),
            "width": int(width), "height": int(height),
            "depth": int(self.current_depth or 24),
            "pixel_size": int(self.pixel_size_var.get()),
            "bilinear": bool(self.bilinear_var.get()),
            "screen_effect": self.applied_screen_effect,
            "screen_shape": self.applied_screen_shape,
            "palette_name": self.active_palette_name,
            "render_backend": self.current_render_backend,
            "render_seconds": self.current_render_seconds,
            "auto_saved": bool(auto_saved),
        }
        return save_gallery_entry(self.image, metadata)

    def open_fractal_gallery(self):
        window = tk.Toplevel(self.root)
        window.title("Fractal Gallery")
        window.transient(self.root)
        window.geometry("760x460")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1)
        listbox = tk.Listbox(window, height=16, activestyle="dotbox")
        listbox.grid(row=0, column=0, columnspan=4, sticky="nsew", padx=10, pady=10)
        scrollbar = ttk.Scrollbar(window, orient="vertical", command=listbox.yview)
        scrollbar.grid(row=0, column=4, sticky="ns", pady=10)
        listbox.configure(yscrollcommand=scrollbar.set)
        entries = []

        def refresh():
            nonlocal entries
            entries = list_gallery_entries()
            listbox.delete(0, "end")
            for item in entries:
                listbox.insert("end", f"{item.get('name', item.get('fractal_type', 'Fractal'))}  |  {item.get('width')}×{item.get('height')}  |  {item.get('created', '')}")

        def load_selected():
            selection = listbox.curselection()
            if not selection:
                return
            try:
                self._restore_saved_view_settings(entries[selection[0]])
                window.destroy()
            except Exception as exc:
                messagebox.showerror("Gallery load failed", str(exc), parent=window)

        def delete_selected():
            selection = listbox.curselection()
            if not selection:
                return
            entry = entries[selection[0]]
            if not messagebox.askyesno("Delete gallery item", f"Delete '{entry.get('name', 'Fractal')}'?", parent=window):
                return
            for path in (entry.get("metadata_file"), entry.get("image_path")):
                try:
                    if path and os.path.isfile(path):
                        os.remove(path)
                except OSError as exc:
                    messagebox.showerror("Gallery delete failed", str(exc), parent=window)
                    return
            refresh()

        def open_folder():
            folder = get_gallery_directory()
            os.makedirs(folder, exist_ok=True)
            try:
                if os.name == "nt":
                    os.startfile(folder)
                elif platform.system() == "Darwin":
                    subprocess.Popen(["open", folder])
                else:
                    subprocess.Popen(["xdg-open", folder])
            except Exception as exc:
                messagebox.showerror("Could not open gallery folder", str(exc), parent=window)

        ttk.Button(window, text="Load selected", command=load_selected).grid(row=1, column=0, sticky="w", padx=10, pady=(0, 10))
        ttk.Button(window, text="Delete selected", command=delete_selected).grid(row=1, column=1, sticky="w", padx=4, pady=(0, 10))
        ttk.Button(window, text="Open folder", command=open_folder).grid(row=1, column=2, sticky="w", padx=4, pady=(0, 10))
        ttk.Button(window, text="Close", command=window.destroy).grid(row=1, column=3, sticky="e", padx=10, pady=(0, 10))
        listbox.bind("<Double-Button-1>", lambda _event: load_selected())
        refresh()

    def reset_low_bit_palettes(self):
        """Restore low-bit palettes without changing the active workspace."""
        self.low_bit_palettes = {
            1: {
                "name": "Black & White",
                "colors": [ImageColor.getrgb(c) for c in LOW_BIT_PALETTE_PRESETS["Black & White"][1]],
            }
        }
        save_low_bit_palettes(self.low_bit_palettes, self.low_bit_palettes_path)
        self.status_var.set("Low-bit palettes reset to defaults.")
        self._refresh_after_low_bit_palette_apply()

    def _refresh_after_low_bit_palette_apply(self):
        """Refresh the active image while preserving the current generator mode."""
        image_type = getattr(self, "current_image_type", "random")
        if image_type == "3d":
            # Low-bit palette edits in 3D recolor the existing voxel cloud in
            # place. Do not route through generate_image(), which would switch
            # the active workspace back to Random Pixel and replace its preview.
            return self._recolor_voxel3d_current_scene()
        if image_type == "fractal":
            view_state = getattr(self, "current_fractal_view_state", None)
            if isinstance(view_state, dict):
                return self._render_fractal_view(view_state)
            return self.generate_fractal()
        return self.generate_image()

    def open_low_bit_palette_editor(self):
        window = tk.Toplevel(self.root)
        window.title("Custom Low-Bit Color Palettes")
        window.transient(self.root)
        # The one-bit palette contains only two swatches and can use the
        # compact dialog width. Two- and four-bit palettes use four columns
        # of swatches, so the dialog expands to show the entire grid rather
        # than clipping its right-hand columns.
        # Start with a comfortable size; repaint() will expand the height
        # to the actual requested content size after all palette controls
        # and the bottom action buttons have been created.
        window.geometry("620x500")
        window.resizable(True, True)
        depth_var = tk.StringVar(value=self.depth_var.get() if self.depth_var.get() in ("1", "2", "4") else "1")
        preset_var = tk.StringVar(value="Custom")
        name_var = tk.StringVar(value="My Palette")
        colors = []
        swatch_buttons = []
        ttk.Label(window, text="Color depth:").grid(row=0, column=0, padx=10, pady=10, sticky="w")
        depth_combo = ttk.Combobox(window, textvariable=depth_var, values=("1", "2", "4"), state="readonly", width=6)
        depth_combo.grid(row=0, column=1, sticky="w")
        ttk.Label(window, text="Preset:").grid(row=0, column=2, padx=(12, 4), sticky="w")
        preset_combo = ttk.Combobox(window, textvariable=preset_var, values=tuple(LOW_BIT_PALETTE_PRESETS)+("Custom",), state="readonly", width=20)
        preset_combo.grid(row=0, column=3, sticky="w", padx=(0, 10))
        palette_frame = ttk.Frame(window, padding=10)
        palette_frame.grid(row=1, column=0, columnspan=4, sticky="nsew")
        ttk.Label(window, text="Click a color swatch to edit it. Colors are applied to Random Pixel, Fractal and 3D voxel generation in 1/2/4-bit modes; GIF and video exports reuse the matching palette where supported.", wraplength=530).grid(row=2, column=0, columnspan=4, padx=10, pady=5, sticky="w")
        ttk.Label(window, text="Save palette name:").grid(row=3, column=0, padx=10, sticky="w")
        name_entry = ttk.Entry(window, textvariable=name_var, width=24)
        name_entry.grid(row=3, column=1, sticky="w")
        status_var = tk.StringVar(value="")
        ttk.Label(window, textvariable=status_var).grid(row=4, column=0, columnspan=4, padx=10, sticky="w")

        def current_depth(): return int(depth_var.get())

        def keep_dialog_visible():
            """Keep the transient palette editor in front after native combo popups close.

            On some Windows/Tk combinations, resizing a transient Toplevel from
            a ComboboxSelected callback can leave it behind its owner. It then
            looks as though the editor disappeared even though it still exists.
            Reassert visibility after Tk has completed the selection event.
            """
            try:
                if not window.winfo_exists():
                    return
                if window.state() == "withdrawn":
                    window.deiconify()
                window.lift()
            except tk.TclError:
                # The user may have closed the dialog while an idle callback
                # was pending.
                return

        def repaint():
            for w in palette_frame.winfo_children(): w.destroy()
            swatch_buttons.clear()
            # Two colors fit comfortably in two columns at 1-bit depth.
            # The 4-color and 16-color palettes use four columns, which need
            # a wider top-level window to keep every swatch fully visible.
            columns = 2 if current_depth() == 1 else 4
            for i, color in enumerate(colors):
                btn = tk.Button(palette_frame, text=f"{i}: #{color[0]:02X}{color[1]:02X}{color[2]:02X}", bg="#%02X%02X%02X" % tuple(color), fg=("white" if sum(color)<380 else "black"), width=17, height=2, command=lambda idx=i: edit_color(idx))
                btn.grid(row=i//columns, column=i%columns, padx=4, pady=4)
                swatch_buttons.append(btn)
            # Measure the actual requested width after the swatches have
            # been created. This adapts to Windows DPI scaling and the active
            # Tk font while preserving the original compact 1-bit dialog.
            window.update_idletasks()
            required_width = max(
                620,
                palette_frame.winfo_reqwidth() + 48,
                window.winfo_reqwidth(),
            )
            work_area = detect_screen_work_area(window)
            max_dialog_width = max(520, work_area[2] - 32 - 24)
            dialog_width = min(required_width, max_dialog_width)
            # The old fixed 430px height clipped the palette name/status
            # area and the Apply & Save / Close buttons on Windows, especially
            # with larger DPI scaling or themed fonts. Use the complete
            # requested height after the swatches have settled, while keeping
            # the dialog within the current display's usable bounds.
            required_height = max(470, window.winfo_reqheight() + 8)
            available_height = max(360, work_area[3] - 80)
            dialog_height = min(required_height, available_height)
            window.geometry(f"{dialog_width}x{dialog_height}")
            # Keep the dialog manually resizable. When the monitor is too small
            # for the complete swatch grid, users can enlarge it after changing
            # display scaling/resolution rather than losing the right columns.
            window.resizable(True, True)
            window.update_idletasks()
            # Center over the main window and keep the complete dialog inside
            # the usable desktop area (excluding the taskbar on Windows).
            parent_x = int(self.root.winfo_rootx())
            parent_y = int(self.root.winfo_rooty())
            parent_width = max(1, int(self.root.winfo_width()))
            parent_height = max(1, int(self.root.winfo_height()))
            min_x = work_area[0] + 8
            min_y = work_area[1] + 8
            max_x = max(min_x, work_area[0] + work_area[2] - dialog_width - 8)
            max_y = max(min_y, work_area[1] + work_area[3] - dialog_height - 8)
            x = max(min_x, min(parent_x + (parent_width - dialog_width) // 2, max_x))
            y = max(min_y, min(parent_y + (parent_height - dialog_height) // 2, max_y))
            window.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")
            # Geometry changes initiated by a native ttk combobox selection
            # can cause a transient window to lose the foreground on Windows.
            # Restore it after the current event has completely unwound.
            window.after_idle(keep_dialog_visible)

        def edit_color(index):
            old = "#%02X%02X%02X" % tuple(colors[index])
            _rgb, picked = colorchooser.askcolor(color=old, parent=window, title=f"Edit palette color {index}")
            if picked:
                colors[index] = ImageColor.getrgb(picked)
                preset_var.set("Custom")
                repaint()
        def load_palette():
            d = current_depth()
            selected = preset_var.get()
            entry = self.low_bit_palettes.get(d, {})
            saved = entry.get("saved", {})
            preset_combo.configure(values=tuple(LOW_BIT_PALETTE_PRESETS)+("Custom",)+tuple(sorted(saved, key=str.casefold)))
            if selected in LOW_BIT_PALETTE_PRESETS:
                colors[:] = [ImageColor.getrgb(c) for c in LOW_BIT_PALETTE_PRESETS[selected][d]]
                name_var.set(selected)
            elif selected in saved:
                colors[:] = list(saved[selected])
                name_var.set(selected)
            else:
                colors[:] = list(entry.get("colors", [])) if len(entry.get("colors", [])) == (1 << d) else [ImageColor.getrgb(c) for c in LOW_BIT_PALETTE_PRESETS["Black & White"][d]]
                name_var.set(entry.get("name", "Custom") if entry else "Custom")
            repaint()
            window.after_idle(keep_dialog_visible)

        def save_apply():
            d = current_depth()
            if len(colors) != 1 << d:
                messagebox.showerror("Palette error", f"{d}-bit palettes require exactly {1 << d} colors.", parent=window)
                return
            palette_name = name_var.get().strip() or "Custom"
            previous = self.low_bit_palettes.get(d, {})
            saved = dict(previous.get("saved", {}))
            saved[palette_name] = list(colors)
            self.low_bit_palettes[d] = {"name": palette_name, "colors": list(colors), "saved": saved}
            save_low_bit_palettes(self.low_bit_palettes, self.low_bit_palettes_path)
            status_var.set(f"Saved and applied {d}-bit palette: {self.low_bit_palettes[d]['name']}")
            if self.depth_var.get() == str(d):
                # Applying a palette must refresh the currently active workspace,
                # not force the user back into the Random Pixel Generator view.
                self._refresh_after_low_bit_palette_apply()
        preset_combo.bind("<<ComboboxSelected>>", lambda _e: load_palette())
        depth_combo.bind("<<ComboboxSelected>>", lambda _e: load_palette())
        ttk.Button(window, text="Apply & Save", command=save_apply).grid(row=5, column=0, padx=10, pady=10, sticky="w")
        ttk.Button(window, text="Close", command=window.destroy).grid(row=5, column=3, padx=10, pady=10, sticky="e")
        load_palette()

    def open_palette_editor(self):
        window = tk.Toplevel(self.root)
        window.title("Custom Fractal Color Palettes")
        window.transient(self.root)
        window.geometry("820x500")
        window.columnconfigure(0, weight=1)
        window.columnconfigure(1, weight=1)
        window.rowconfigure(1, weight=1)

        ttk.Label(window, text="Saved palettes").grid(row=0, column=0, sticky="w", padx=10, pady=(10, 4))
        ttk.Label(window, text="Gradient color stops").grid(row=0, column=1, sticky="w", padx=10, pady=(10, 4))
        saved_list = tk.Listbox(window, height=14, activestyle="dotbox")
        saved_list.grid(row=1, column=0, sticky="nsew", padx=(10, 5), pady=4)
        stops_list = tk.Listbox(window, height=14, activestyle="dotbox")
        stops_list.grid(row=1, column=1, sticky="nsew", padx=(5, 10), pady=4)
        name_var = tk.StringVar(value="My Gradient")
        ttk.Label(window, text="Palette name:").grid(row=2, column=0, sticky="w", padx=10, pady=(8, 2))
        name_entry = ttk.Entry(window, textvariable=name_var)
        name_entry.grid(row=3, column=0, sticky="ew", padx=10)
        draft = ["#050816", "#00B7C7", "#F9C74F", "#FFFFFF"]

        def refresh_stops():
            stops_list.delete(0, "end")
            for stop in draft:
                stops_list.insert("end", stop)

        def refresh_saved(select_name=None):
            saved_list.delete(0, "end")
            saved_list.insert("end", "Random (built-in spectrum)")
            for name in sorted(self.custom_palettes, key=str.casefold):
                saved_list.insert("end", name)
                if name == select_name:
                    saved_list.selection_set(saved_list.size() - 1)
            if select_name == "Random":
                saved_list.selection_set(0)

        def load_saved(_event=None):
            selection = saved_list.curselection()
            if not selection:
                return
            index = selection[0]
            if index == 0:
                name_var.set("Random")
                draft[:] = ["#000000", "#00B7C7", "#FFFFFF"]
            else:
                selected_name = saved_list.get(index)
                name_var.set(selected_name)
                draft[:] = list(self.custom_palettes.get(selected_name, draft))
            refresh_stops()

        def add_stop():
            _rgb, color = colorchooser.askcolor(parent=window, title="Add gradient color")
            if color:
                if len(draft) >= 16:
                    messagebox.showinfo("Palette editor", "A gradient can have at most 16 stops.", parent=window)
                    return
                draft.append(color.upper())
                refresh_stops()
                stops_list.selection_set(stops_list.size() - 1)

        def edit_stop():
            selection = stops_list.curselection()
            if not selection:
                return
            index = selection[0]
            _rgb, color = colorchooser.askcolor(color=draft[index], parent=window, title="Edit gradient color")
            if color:
                draft[index] = color.upper()
                refresh_stops()
                stops_list.selection_set(index)

        def edit_stop_on_double_click(event):
            # Match the row under the pointer explicitly, so double-clicking a
            # color value edits that value even if another row was selected
            # before the click. Reuse edit_stop() to keep the dialog identical
            # to the Edit Selected button.
            index = stops_list.nearest(event.y)
            bounds = stops_list.bbox(index) if index >= 0 else None
            if bounds is None or not (bounds[1] <= event.y < bounds[1] + bounds[3]):
                return "break"
            stops_list.selection_clear(0, "end")
            stops_list.selection_set(index)
            stops_list.activate(index)
            edit_stop()
            return "break"

        def remove_stop():
            selection = stops_list.curselection()
            if not selection:
                return
            if len(draft) <= 2:
                messagebox.showinfo("Palette editor", "A gradient needs at least two color stops.", parent=window)
                return
            del draft[selection[0]]
            refresh_stops()

        def save_palette():
            name = name_var.get().strip()
            try:
                if not name or name.lower() == "random":
                    raise ValueError("Choose a palette name other than Random.")
                stops = normalize_palette_stops(draft)
                self.custom_palettes[name] = stops
                save_custom_palettes(self.custom_palettes, self.custom_palettes_path)
                refresh_saved(name)
                self.status_var.set(f"Saved custom palette: {name}")
            except Exception as exc:
                messagebox.showerror("Palette save failed", str(exc), parent=window)

        def apply_palette():
            name = name_var.get().strip()
            if name.lower() == "random":
                self.active_palette_name = "Random"
                self.active_palette_stops = None
                save_active_palette("Random")
                if self.current_image_type == "fractal" and isinstance(self.current_fractal_view_state, dict):
                    state = dict(self.current_fractal_view_state)
                    state["palette_stops"] = None
                    state["palette_name"] = "Random"
                    self._commit_fractal_view(state)
                else:
                    self.status_var.set("Random fractal color spectrum selected for the next generation.")
                return
            try:
                stops = normalize_palette_stops(draft)
                if name not in self.custom_palettes:
                    self.custom_palettes[name] = stops
                    save_custom_palettes(self.custom_palettes, self.custom_palettes_path)
                self.active_palette_name = name
                self.active_palette_stops = stops
                save_active_palette(name)
                if self.current_image_type == "fractal" and isinstance(self.current_fractal_view_state, dict):
                    state = dict(self.current_fractal_view_state)
                    state["palette_stops"] = list(stops)
                    state["palette_name"] = name
                    self._commit_fractal_view(state)
                else:
                    self.status_var.set(f"Custom palette '{name}' will be used for the next fractal.")
            except Exception as exc:
                messagebox.showerror("Palette apply failed", str(exc), parent=window)

        def delete_palette():
            selection = saved_list.curselection()
            if not selection or selection[0] == 0:
                return
            name = saved_list.get(selection[0])
            if not messagebox.askyesno("Delete palette", f"Delete '{name}'?", parent=window):
                return
            self.custom_palettes.pop(name, None)
            save_custom_palettes(self.custom_palettes, self.custom_palettes_path)
            if self.active_palette_name == name:
                self.active_palette_name = "Random"
                self.active_palette_stops = None
                save_active_palette("Random")
            refresh_saved()

        saved_list.bind("<<ListboxSelect>>", load_saved)
        saved_list.bind("<Double-Button-1>", load_saved)
        # Double-clicking a color value on the right opens the same color
        # chooser as the Edit Selected action button.
        stops_list.bind("<Double-Button-1>", edit_stop_on_double_click)
        controls = ttk.Frame(window, padding=(10, 8))
        controls.grid(row=4, column=0, columnspan=2, sticky="ew")
        palette_actions = (
            ("Add stop", add_stop), ("Edit selected", edit_stop),
            ("Remove selected", remove_stop), ("Save palette", save_palette),
            ("Apply palette", apply_palette), ("Delete palette", delete_palette),
            ("Close", window.destroy),
        )
        # Two short action rows avoid horizontal clipping on Windows systems
        # with larger display scaling or wider themed button fonts.
        for column in range(4):
            controls.columnconfigure(column, weight=1, uniform="palette-action")
        for index, (label, command) in enumerate(palette_actions):
            row, column = divmod(index, 4)
            ttk.Button(controls, text=label, command=command).grid(
                row=row, column=column, padx=4, pady=3, sticky="ew"
            )
        refresh_saved(self.active_palette_name)
        refresh_stops()
        window.update_idletasks()
        # Measure the dialog after its actual themed buttons have been created.
        # This preserves enough width for both list panes and prevents controls
        # on the right edge from being hidden by a hard-coded geometry.
        work_area = detect_screen_work_area(window)
        desired_width = max(820, window.winfo_reqwidth(), controls.winfo_reqwidth() + 32)
        max_dialog_width = max(520, work_area[2] - 32 - 24)
        dialog_width = min(desired_width, max_dialog_width)
        dialog_height = min(max(500, window.winfo_reqheight()), max(420, work_area[3] - 72))
        window.minsize(min(760, dialog_width), min(470, dialog_height))
        x = work_area[0] + max(8, (work_area[2] - dialog_width) // 2)
        y = work_area[1] + max(8, (work_area[3] - dialog_height) // 2)
        window.geometry(f"{dialog_width}x{dialog_height}+{x}+{y}")

    # ------------------------------------------------------------------
    # Batch fractal generation
    # ------------------------------------------------------------------
    def open_batch_generation_dialog(self):
        if (self.is_generating or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation or getattr(self, "is_exporting_audio", False)):
            return
        window = tk.Toplevel(self.root)
        window.title("Batch Fractal Generation")
        window.transient(self.root)
        window.resizable(False, False)
        count_var = tk.StringVar(value="100")
        family_var = tk.StringVar(value="Random (all seven families)")
        folder_var = tk.StringVar(value=os.path.join(os.path.expanduser("~"), "Pictures", "Pixel Generator Batch"))
        ttk.Label(window, text="Number of fractals:").grid(row=0, column=0, sticky="w", padx=12, pady=(12, 4))
        count_combo = ttk.Combobox(window, textvariable=count_var, values=[str(v) for v in BATCH_GENERATION_COUNTS], width=12, state="readonly")
        count_combo.grid(row=0, column=1, sticky="w", padx=8, pady=(12, 4))
        ttk.Label(window, text="Fractal family:").grid(row=1, column=0, sticky="w", padx=12, pady=4)
        family_combo = ttk.Combobox(window, textvariable=family_var, values=["Random (all seven families)"] + list(FRACTAL_TYPE_OPTIONS), width=28, state="readonly")
        family_combo.grid(row=1, column=1, sticky="w", padx=8, pady=4)
        ttk.Label(window, text="Output folder:").grid(row=2, column=0, sticky="w", padx=12, pady=4)
        ttk.Entry(window, textvariable=folder_var, width=42).grid(row=2, column=1, sticky="ew", padx=8, pady=4)

        def choose_folder():
            selected = filedialog.askdirectory(parent=window, initialdir=folder_var.get())
            if selected:
                folder_var.set(selected)

        ttk.Button(window, text="Browse...", command=choose_folder).grid(row=2, column=2, padx=(0, 12), pady=4)
        width, height = int(self.width_var.get()), int(self.height_var.get())
        ttk.Label(window, text=f"Current output: {width} × {height}, {self.depth_var.get()}-bit, {self.rendering_mode_var.get()} renderer").grid(row=3, column=0, columnspan=3, sticky="w", padx=12, pady=8)
        ttk.Label(window, text="Each image is saved as PNG with a matching JSON file containing its fractal coordinates and parameters.", wraplength=520).grid(row=4, column=0, columnspan=3, sticky="w", padx=12, pady=4)

        def start_batch():
            try:
                count = int(count_var.get())
                if count not in BATCH_GENERATION_COUNTS:
                    raise ValueError("Choose either 100 or 1,000 images.")
                folder = folder_var.get().strip()
                if not folder:
                    raise ValueError("Choose an output folder.")
                os.makedirs(folder, exist_ok=True)
                settings = self.read_settings()
                if settings is None:
                    return
                width, height, depth, pixel_size = settings
            except Exception as exc:
                messagebox.showerror("Batch settings", str(exc), parent=window)
                return
            if count == 1000 and not messagebox.askyesno(
                "Generate 1,000 fractals?",
                f"This will render and save 1,000 images at {width}×{height}. It may take a long time and use substantial disk space. Continue?",
                parent=window,
            ):
                return
            family = family_var.get()
            window.destroy()
            self._start_batch_generation(count, family, folder, width, height, depth, pixel_size)

        button_row = ttk.Frame(window, padding=12)
        button_row.grid(row=5, column=0, columnspan=3, sticky="e")
        ttk.Button(button_row, text="Start batch", command=start_batch).pack(side="right", padx=4)
        ttk.Button(button_row, text="Cancel", command=window.destroy).pack(side="right", padx=4)

    def _start_batch_generation(self, count, family, folder, width, height, depth, pixel_size):
        if self.is_batch_generating:
            return
        self.is_batch_generating = True
        self.batch_cancel_event.clear()
        self._set_action_buttons()
        self.progress.configure(maximum=count, value=0)
        self.progress.pack(fill="x", padx=12, pady=(0, 5))
        self.status_var.set(f"Preparing batch of {count} fractals...")
        window = tk.Toplevel(self.root)
        window.title("Batch Generation Progress")
        window.transient(self.root)
        self.batch_window = window
        ttk.Label(window, text=f"Generating {count} fractals").pack(padx=15, pady=(14, 4))
        self.batch_status_label = ttk.Label(window, text="Starting...")
        self.batch_status_label.pack(padx=15, pady=4)
        self.batch_progress = ttk.Progressbar(window, maximum=count, value=0, length=420)
        self.batch_progress.pack(padx=15, pady=8)
        ttk.Button(window, text="Cancel batch", command=self.batch_cancel_event.set).pack(pady=(2, 14))
        selected_generator, selected_seed = self._selected_random_settings()
        threading.Thread(
            target=self._batch_generation_worker,
            args=(count, family, folder, width, height, depth, pixel_size,
                  bool(self.bilinear_var.get()), self.rendering_mode_var.get(),
                  list(self.active_palette_stops) if self.active_palette_stops else None,
                  self.active_palette_name, bool(self.gallery_auto_save_var.get()),
                  palette_for_depth(self.low_bit_palettes, depth),
                  selected_generator, selected_seed),
            daemon=True,
        ).start()

    def _batch_generation_worker(self, count, family, folder, width, height, depth, pixel_size, bilinear, rendering_mode, palette_stops, palette_name, auto_save_gallery, low_bit_palette=None, random_generator=DEFAULT_RANDOM_GENERATOR, random_seed=None):
        completed = 0
        rng = create_random_generator(random_generator, random_seed)
        families = list(FRACTAL_TYPE_OPTIONS)
        try:
            gallery_dir = get_gallery_directory()
            for index in range(int(count)):
                if self.batch_cancel_event.is_set():
                    break
                fractal_type = str(rng.choice(families)) if family.startswith("Random") else family
                backend, renderer, _info = resolve_fractal_render_backend(width, height, fractal_type, rendering_mode)
                image, color_count, view_state = generate_fractal_image(
                    width, height, depth, fractal_type=fractal_type,
                    compute_backend=backend, opencl_renderer=renderer, rng=rng,
                    return_view_state=True, custom_palette=palette_stops,
                    custom_index_palette=low_bit_palette if depth <= 4 else None,
                )
                view_state["palette_name"] = palette_name
                final_image = pixelate_image(image, pixel_size, bilinear=bilinear)
                filename = f"fractal_{index + 1:04d}_{fractal_type.lower().replace(' ', '_').replace('(', '').replace(')', '')}_{width}x{height}.png"
                output_path = os.path.join(folder, filename)
                final_image.save(output_path, "PNG", optimize=False)
                metadata = {
                    "name": filename, "fractal_type": fractal_type,
                    "view_state": view_state, "width": width, "height": height,
                    "depth": depth, "pixel_size": pixel_size, "bilinear": bilinear,
                    "palette_name": palette_name, "batch_index": index + 1,
                    "random_generator": random_generator,
                }
                _atomic_write_json(os.path.splitext(output_path)[0] + ".json", metadata)
                if auto_save_gallery:
                    try:
                        save_gallery_entry(final_image, metadata, gallery_dir)
                    except Exception:
                        pass
                completed = index + 1
                self.batch_queue.put(("progress", completed, count, fractal_type))
            self.batch_queue.put(("success", completed, count, folder, self.batch_cancel_event.is_set()))
        except Exception as exc:
            self.batch_queue.put(("error", str(exc), completed, count))

    def _poll_batch_result(self):
        try:
            while True:
                item = self.batch_queue.get_nowait()
                if item[0] == "progress":
                    _, completed, total, family = item
                    if self.batch_progress is not None:
                        self.batch_progress.configure(value=completed)
                    if self.batch_status_label is not None:
                        self.batch_status_label.configure(text=f"{completed:,} / {total:,} completed — {family}")
                    self.status_var.set(f"Batch generation: {completed:,}/{total:,} fractals")
                elif item[0] == "success":
                    _, completed, total, folder, cancelled = item
                    self.is_batch_generating = False
                    self._set_action_buttons()
                    self.progress.pack_forget()
                    if self.batch_window is not None:
                        self.batch_window.destroy()
                        self.batch_window = None
                    message = f"Saved {completed:,} of {total:,} fractals to:\n\n{folder}"
                    if cancelled:
                        message = "Batch cancelled.\n\n" + message
                    self.status_var.set(f"Batch complete: {completed:,}/{total:,} fractals saved")
                    messagebox.showinfo("Batch generation complete", message)
                elif item[0] == "error":
                    _, error, completed, total = item
                    self.is_batch_generating = False
                    self._set_action_buttons()
                    self.progress.pack_forget()
                    if self.batch_window is not None:
                        self.batch_window.destroy()
                        self.batch_window = None
                    messagebox.showerror("Batch generation failed", f"{error}\n\nCompleted before failure: {completed}/{total}")
        except queue.Empty:
            pass
        self.root.after(100, self._poll_batch_result)

    # ------------------------------------------------------------------
    # Fractal Animation Studio
    # ------------------------------------------------------------------
    def open_fractal_animation_studio(self):
        if self.current_image_type != "fractal" or not isinstance(self.current_fractal_view_state, dict):
            messagebox.showinfo("Fractal Animation Studio", "Generate or load a fractal first, then open the Animation Studio.")
            return
        if self.is_generating or self.is_batch_generating or self.is_exporting_animation:
            return
        window = tk.Toplevel(self.root)
        window.title("Fractal Animation Studio")
        window.transient(self.root)
        window.resizable(False, False)
        duration_var = tk.StringVar(value=str(ANIMATION_DEFAULT_SECONDS))
        fps_var = tk.StringVar(value=str(ANIMATION_DEFAULT_FPS))
        zoom_var = tk.StringVar(value="25")
        target_x_var = tk.StringVar(value="50")
        target_y_var = tk.StringVar(value="50")
        rotation_var = tk.IntVar(value=int(self.rotation_degrees_var.get()))
        rotation_direction_var = tk.StringVar(value=self.rotation_direction_var.get())
        animation_codec_var = tk.StringVar(value=self.video_codec_var.get())
        animation_gif_resolution_var = tk.StringVar(value=self.gif_resolution_var.get())
        ttk.Label(window, text=f"Current fractal: {self.current_fractal_type}").grid(row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(14, 8))
        ttk.Label(window, text="Duration (seconds):").grid(row=1, column=0, sticky="w", padx=14, pady=5)
        ttk.Spinbox(window, from_=1, to=60, textvariable=duration_var, width=12).grid(row=1, column=1, sticky="w", padx=10, pady=5)
        ttk.Label(window, text="Frame rate:").grid(row=2, column=0, sticky="w", padx=14, pady=5)
        ttk.Combobox(window, textvariable=fps_var, values=["30", "60", "120"], width=10, state="readonly").grid(row=2, column=1, sticky="w", padx=10, pady=5)
        ttk.Label(window, text="Zoom factor (0 = no zoom):").grid(row=3, column=0, sticky="w", padx=14, pady=5)
        ttk.Combobox(window, textvariable=zoom_var, values=[str(v) for v in ANIMATION_ZOOM_OPTIONS], width=10, state="readonly").grid(row=3, column=1, sticky="w", padx=10, pady=5)
        ttk.Label(window, text="Target position X (%):").grid(row=4, column=0, sticky="w", padx=14, pady=5)
        ttk.Spinbox(window, from_=0, to=100, textvariable=target_x_var, width=12).grid(row=4, column=1, sticky="w", padx=10, pady=5)
        ttk.Label(window, text="Target position Y (%):").grid(row=5, column=0, sticky="w", padx=14, pady=5)
        ttk.Spinbox(window, from_=0, to=100, textvariable=target_y_var, width=12).grid(row=5, column=1, sticky="w", padx=10, pady=5)
        ttk.Label(window, text="Rotation angle (0–720°):").grid(row=6, column=0, sticky="w", padx=14, pady=5)
        rotation_frame = ttk.Frame(window)
        rotation_frame.grid(row=6, column=1, sticky="w", padx=10, pady=5)
        rotation_label_var = tk.StringVar(value=f"{rotation_var.get()}°")
        def update_animation_rotation(value=None):
            if value is not None:
                rotation_var.set(max(0, min(VIDEO_MAX_ROTATION_DEGREES, int(round(float(value))))))
            rotation_label_var.set(f"{rotation_var.get()}°")
        tk.Scale(
            rotation_frame, variable=rotation_var, from_=0, to=VIDEO_MAX_ROTATION_DEGREES,
            resolution=1, orient="horizontal", showvalue=False,
            length=220, width=14, sliderlength=18,
            highlightthickness=0, borderwidth=0,
            command=update_animation_rotation,
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(rotation_frame, textvariable=rotation_label_var, width=5).grid(row=0, column=1, padx=(6, 0))
        ttk.Label(window, text="Rotation direction:").grid(row=7, column=0, sticky="w", padx=14, pady=5)
        ttk.Combobox(
            window, textvariable=rotation_direction_var,
            values=["Clockwise", "Counterclockwise"],
            width=18, state="readonly",
        ).grid(row=7, column=1, sticky="w", padx=10, pady=5)
        ttk.Label(window, text="Video codec:").grid(row=8, column=0, sticky="w", padx=14, pady=5)
        animation_format_frame = ttk.Frame(window)
        animation_format_frame.grid(row=8, column=1, sticky="w", padx=10, pady=5)
        ttk.Combobox(
            animation_format_frame, textvariable=animation_codec_var,
            values=VIDEO_CODEC_OPTIONS, width=14, state="readonly",
        ).pack(side="left", padx=(0, 12))
        animation_target_bitrate = _video_bitrate_for_resolution(
            self.base_image.width, self.base_image.height, VIDEO_DEFAULT_BITRATE_KBPS
        )
        ttk.Label(window, text=f"MP4 output resolution: {self.base_image.width} × {self.base_image.height}\nMP4 target bitrate: {animation_target_bitrate // 1000} Mbit/s\nRenderer: {self.rendering_mode_var.get()}\nThe animation smoothly zooms toward the selected target while rotating.", justify="left").grid(row=9, column=0, columnspan=2, sticky="w", padx=14, pady=8)
        ttk.Label(window, text="GIF resolution:").grid(row=10, column=0, sticky="w", padx=14, pady=5)
        ttk.Combobox(
            window,
            textvariable=animation_gif_resolution_var,
            values=[format_gif_resolution(size) for size in GIF_RESOLUTION_OPTIONS],
            width=12,
            state="readonly",
        ).grid(row=10, column=1, sticky="w", padx=10, pady=5)
        animation_gif_fps_frame = ttk.Frame(window)
        animation_gif_fps_frame.grid(row=10, column=2, sticky="w", padx=(14, 6), pady=5)
        ttk.Label(animation_gif_fps_frame, text="GIF frame rate:").grid(
            row=0, column=0, sticky="w"
        )
        theme_colors = getattr(getattr(self, "theme_style", None), "colors", None)
        self.animation_gif_fps_switch = GIFFrameRateSwitch(
            animation_gif_fps_frame, self.gif_fps_var, theme_colors
        )
        self.animation_gif_fps_switch.grid(row=1, column=0, sticky="w")
        ttk.Label(
            window,
            text=f"Choose 25 or 50 FPS for GIF exports. GIF duration supports {GIF_MIN_SECONDS}–{GIF_MAX_SECONDS} seconds. All 13 standard GIF resolutions are available.",
            justify="left",
        ).grid(row=11, column=0, columnspan=4, sticky="w", padx=14, pady=(2, 8))

        def start_animation():
            try:
                duration = int(duration_var.get())
                fps = int(fps_var.get())
                zoom = float(zoom_var.get())
                x_ratio = float(target_x_var.get()) / 100.0
                y_ratio = float(target_y_var.get()) / 100.0
                rotation_degrees = int(rotation_var.get())
                rotation_direction = rotation_direction_var.get()
                animation_codec = animation_codec_var.get()
                if not 1 <= duration <= 60 or fps not in VIDEO_FPS_OPTIONS:
                    raise ValueError("Check duration and frame rate.")
                normalize_animation_zoom_factor(zoom)
                if not 0 <= rotation_degrees <= VIDEO_MAX_ROTATION_DEGREES or rotation_direction not in ("Clockwise", "Counterclockwise"):
                    raise ValueError("Check the rotation angle and direction.")
                if not (0 <= x_ratio <= 1 and 0 <= y_ratio <= 1):
                    raise ValueError("Target position percentages must be between 0 and 100.")
                width, height, depth, pixel_size = self.read_settings()
                if width is None:
                    return
                validate_video_dimensions(width, height, animation_codec)
                animation_bitrate_kbps = _video_bitrate_for_resolution(
                    width, height, VIDEO_DEFAULT_BITRATE_KBPS
                )
                filename, export_number = next_export_filename("fractal", ".mp4")
                output_path = filedialog.asksaveasfilename(parent=window, title=f"Save {animation_codec} fractal animation", initialfile=filename, defaultextension=".mp4", filetypes=[("MP4 video (H.264 / H.265)", "*.mp4")])
                if not output_path:
                    return
                save_export_sequence_number(export_number)
                state = dict(self.current_fractal_view_state)
                _selected_palette = palette_for_depth(self.low_bit_palettes, depth)
                state["custom_index_palette"] = _selected_palette.tolist() if depth <= 4 and _selected_palette is not None else None
                fractal_type = self.current_fractal_type
                bilinear = bool(self.bilinear_var.get())
                rendering_mode = self.rendering_mode_var.get()
                window.destroy()
                self._start_fractal_animation_export(
                    output_path, width, height, depth, pixel_size, bilinear,
                    fractal_type, state, duration, fps, zoom, x_ratio, y_ratio,
                    rendering_mode, rotation_degrees, rotation_direction,
                    animation_codec, animation_bitrate_kbps,
                    self.applied_screen_effect, getattr(self, "applied_screen_shape", "Default"),
                )
            except Exception as exc:
                messagebox.showerror("Animation settings", str(exc), parent=window)

        def start_gif_animation():
            try:
                duration = int(duration_var.get())
                zoom = float(zoom_var.get())
                x_ratio = float(target_x_var.get()) / 100.0
                y_ratio = float(target_y_var.get()) / 100.0
                rotation_degrees = int(rotation_var.get())
                rotation_direction = rotation_direction_var.get()
                gif_resolution = normalize_gif_resolution(animation_gif_resolution_var.get())
                gif_fps = normalize_gif_fps(self.gif_fps_var.get())
                if not GIF_MIN_SECONDS <= duration <= GIF_MAX_SECONDS:
                    raise ValueError(
                        f"Animated GIF duration must be between {GIF_MIN_SECONDS} and "
                        f"{GIF_MAX_SECONDS} seconds. Reduce the duration before exporting GIF."
                    )
                normalize_animation_zoom_factor(zoom)
                if not 0 <= rotation_degrees <= VIDEO_MAX_ROTATION_DEGREES:
                    raise ValueError("Rotation angle must be between 0 and 720 degrees.")
                if rotation_direction not in ("Clockwise", "Counterclockwise"):
                    raise ValueError("Choose a valid rotation direction.")
                if not (0 <= x_ratio <= 1 and 0 <= y_ratio <= 1):
                    raise ValueError("Target position percentages must be between 0 and 100.")
                settings = self.read_settings()
                if settings is None:
                    return
                _width, _height, depth, pixel_size = settings
                state = dict(self.current_fractal_view_state)
                _selected_palette = palette_for_depth(self.low_bit_palettes, depth)
                state["custom_index_palette"] = _selected_palette.tolist() if depth <= 4 and _selected_palette is not None else None
                fractal_type = self.current_fractal_type
                bilinear = bool(self.bilinear_var.get())
                rendering_mode = self.rendering_mode_var.get()
                gif_width, gif_height = gif_resolution
                filename, export_number = next_export_filename("fractal", ".gif")
                output_path = filedialog.asksaveasfilename(
                    parent=window,
                    title="Save animated fractal GIF",
                    initialfile=filename,
                    defaultextension=".gif",
                    filetypes=[("Animated GIF", "*.gif")],
                )
                if not output_path:
                    return
                save_export_sequence_number(export_number)
                window.destroy()
                self._start_fractal_animation_gif_export(
                    output_path, gif_width, gif_height, depth, pixel_size,
                    bilinear, fractal_type, state, duration, zoom,
                    x_ratio, y_ratio, rendering_mode,
                    rotation_degrees, rotation_direction,
                    self.applied_screen_effect, gif_fps, getattr(self, "applied_screen_shape", "Default"),
                )
            except Exception as exc:
                messagebox.showerror("GIF animation settings", str(exc), parent=window)

        buttons = ttk.Frame(window, padding=12)
        buttons.grid(row=12, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Export GIF", command=start_gif_animation).pack(side="right", padx=4)
        ttk.Button(buttons, text="Export MP4", command=start_animation).pack(side="right", padx=4)
        ttk.Button(buttons, text="Cancel", command=window.destroy).pack(side="right", padx=4)

    def _start_fractal_animation_gif_export(
        self, output_path, width, height, depth, pixel_size, bilinear,
        fractal_type, view_state, duration, zoom, target_x, target_y,
        rendering_mode, rotation_degrees=0, rotation_direction="Clockwise",
        screen_effect="None", gif_fps=GIF_DEFAULT_FPS, screen_shape="Default",
    ):
        gif_fps = normalize_gif_fps(gif_fps)
        self.is_exporting_animation = True
        animation_cancel_control = VideoExportControl()
        self.active_video_export_control = animation_cancel_control
        self.current_animation_format = "GIF"
        self.current_animation_gif_resolution = (int(width), int(height))
        self.current_animation_frames = int(duration) * gif_fps
        self.current_animation_duration = int(duration)
        self.current_animation_fps = gif_fps
        self._set_action_buttons()
        self.progress.configure(maximum=self.current_animation_frames, value=0)
        self.progress.pack(fill="x", padx=12, pady=(0, 5))
        self.status_var.set(
            f"Preparing fractal GIF: {fractal_type}, {width}×{height}, "
            f"{duration}s at {gif_fps} FPS..."
        )
        threading.Thread(
            target=self._animation_gif_worker,
            args=(
                output_path, width, height, depth, pixel_size, bilinear,
                fractal_type, view_state, duration, zoom, target_x, target_y,
                rendering_mode, rotation_degrees, rotation_direction,
                animation_cancel_control, screen_effect, gif_fps, screen_shape,
            ),
            daemon=True,
        ).start()

    def _animation_gif_worker(
        self, output_path, width, height, depth, pixel_size, bilinear,
        fractal_type, view_state, duration, zoom, target_x, target_y,
        rendering_mode, rotation_degrees=0, rotation_direction="Clockwise",
        cancel_control=None, screen_effect="None", gif_fps=GIF_DEFAULT_FPS,
        screen_shape="Default",
    ):
        try:
            gif_fps = normalize_gif_fps(gif_fps)
            if cancel_control is not None:
                cancel_control.check()

            def report_progress(frame_number):
                self.animation_queue.put(("gif_progress", frame_number))

            self.animation_queue.put(("gif_status", "Preparing shared GIF color palette..."))
            result = encode_fractal_zoom_animation_gif(
                output_path, width, height, depth, fractal_type, view_state,
                duration_seconds=duration,
                zoom_factor=zoom,
                target_x=target_x,
                target_y=target_y,
                pixel_size=pixel_size,
                bilinear=bilinear,
                rendering_mode=rendering_mode,
                progress_callback=report_progress,
                rotation_degrees=rotation_degrees,
                rotation_direction=rotation_direction,
                resolution=(width, height),
                cancel_control=cancel_control,
                screen_effect=screen_effect,
                fps=gif_fps,
                screen_shape=screen_shape,
            )
            if cancel_control is not None:
                cancel_control.check()
            self.animation_queue.put(("gif_success", output_path, result))
        except VideoExportCancelled:
            removed, cleanup_error = _remove_incomplete_video_file(output_path)
            self.animation_queue.put(("gif_cancelled", output_path, removed, cleanup_error))
        except Exception as exc:
            if cancel_control is not None and cancel_control.cancelled:
                removed, cleanup_error = _remove_incomplete_video_file(output_path)
                self.animation_queue.put(("gif_cancelled", output_path, removed, cleanup_error))
            else:
                _remove_incomplete_video_file(output_path)
                self.animation_queue.put(("gif_error", str(exc)))

    def _start_fractal_animation_export(self, output_path, width, height, depth, pixel_size, bilinear, fractal_type, view_state, duration, fps, zoom, target_x, target_y, rendering_mode, rotation_degrees=0, rotation_direction="Clockwise", video_codec=VIDEO_DEFAULT_CODEC, bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS, screen_effect="None", screen_shape="Default"):
        self.is_exporting_animation = True
        animation_cancel_control = VideoExportControl()
        self.active_video_export_control = animation_cancel_control
        self.current_animation_format = "MP4"
        self.current_animation_video_codec = video_codec
        self.current_animation_bitrate_kbps = int(bitrate_kbps)
        self.current_animation_frames = int(duration) * int(fps)
        self.current_animation_duration = int(duration)
        self.current_animation_fps = int(fps)
        self._set_action_buttons()
        self.progress.configure(maximum=self.current_animation_frames, value=0)
        self.progress.pack(fill="x", padx=12, pady=(0, 5))
        self.status_var.set(f"Preparing {fractal_type} zoom animation: {width}×{height}, {duration}s at {fps} FPS...")
        threading.Thread(
            target=self._animation_worker,
            args=(output_path, width, height, depth, pixel_size, bilinear, fractal_type, view_state, duration, fps, zoom, target_x, target_y, rendering_mode, rotation_degrees, rotation_direction, video_codec, bitrate_kbps, animation_cancel_control, screen_effect, screen_shape),
            daemon=True,
        ).start()

    def _animation_worker(self, output_path, width, height, depth, pixel_size, bilinear, fractal_type, view_state, duration, fps, zoom, target_x, target_y, rendering_mode, rotation_degrees=0, rotation_direction="Clockwise", video_codec=VIDEO_DEFAULT_CODEC, bitrate_kbps=VIDEO_DEFAULT_BITRATE_KBPS, cancel_control=None, screen_effect="None", screen_shape="Default"):
        try:
            if cancel_control is not None:
                cancel_control.check()
            def report_progress(frame_number):
                self.animation_queue.put(("progress", frame_number))
            result = encode_fractal_zoom_animation(
                output_path, width, height, depth, fractal_type, view_state,
                duration_seconds=duration, fps=fps, zoom_factor=zoom,
                target_x=target_x, target_y=target_y, pixel_size=pixel_size,
                bilinear=bilinear, rendering_mode=rendering_mode,
                progress_callback=report_progress,
                rotation_degrees=rotation_degrees,
                rotation_direction=rotation_direction,
                video_codec=video_codec,
                bitrate_kbps=bitrate_kbps,
                cancel_control=cancel_control,
                screen_effect=screen_effect,
                screen_shape=screen_shape,
            )
            if cancel_control is not None:
                cancel_control.check()
            self.animation_queue.put(("success", output_path, result))
        except VideoExportCancelled:
            removed, cleanup_error = _remove_incomplete_video_file(output_path)
            self.animation_queue.put(("cancelled", output_path, removed, cleanup_error))
        except Exception as exc:
            if cancel_control is not None and cancel_control.cancelled:
                removed, cleanup_error = _remove_incomplete_video_file(output_path)
                self.animation_queue.put(("cancelled", output_path, removed, cleanup_error))
            else:
                self.animation_queue.put(("error", str(exc)))

    def _poll_animation_result(self):
        try:
            while True:
                item = self.animation_queue.get_nowait()
                if item[0] == "progress":
                    if self.active_video_export_control is not None and self.active_video_export_control.cancelled:
                        continue
                    frame_number = item[1]
                    self.progress.configure(value=frame_number)
                    self.status_var.set(f"Rendering fractal animation: frame {frame_number}/{self.current_animation_frames} ({frame_number / self.current_animation_fps:.1f}/{self.current_animation_duration}s)")
                elif item[0] == "gif_status":
                    if self.active_video_export_control is None or not self.active_video_export_control.cancelled:
                        self.status_var.set(item[1])
                elif item[0] == "gif_progress":
                    if self.active_video_export_control is not None and self.active_video_export_control.cancelled:
                        continue
                    frame_number = item[1]
                    self.progress.configure(value=frame_number)
                    self.status_var.set(
                        f"Rendering fractal GIF: frame {frame_number}/{self.current_animation_frames} "
                        f"({frame_number / self.current_animation_fps:.1f}/{self.current_animation_duration}s)"
                    )
                elif item[0] == "gif_success":
                    _, output_path, render_info = item
                    self.is_exporting_animation = False
                    self.active_video_export_control = None
                    self.progress.configure(value=self.current_animation_frames)
                    self.progress.pack_forget()
                    self._set_action_buttons()
                    self.status_var.set(
                        f"Saved fractal animation GIF ({render_info['width']}×{render_info['height']}): {output_path}"
                    )
                    messagebox.showinfo(
                        "Fractal GIF complete",
                        f"Your {render_info['duration_seconds']}-second animated fractal GIF has been saved.\n\n"
                        f"Resolution: {render_info['width']} × {render_info['height']}\n"
                        f"Frame rate: {render_info['fps']} FPS\n"
                        f"Frames: {render_info['frames']}\n"
                        f"Fractal renderer: {render_info.get('backend', 'Renderer')}\n\n"
                        + output_path,
                    )
                elif item[0] == "gif_cancelled":
                    self.is_exporting_animation = False
                    self.active_video_export_control = None
                    self.progress.configure(value=0)
                    self.progress.pack_forget()
                    self._set_action_buttons()
                    removed = item[2] if len(item) > 2 else not os.path.exists(item[1])
                    cleanup_error = item[3] if len(item) > 3 else None
                    if removed:
                        self.status_var.set("Fractal GIF export cancelled. Incomplete GIF deleted.")
                    else:
                        self.status_var.set("Fractal GIF cancelled, but the incomplete GIF could not be deleted.")
                        messagebox.showwarning(
                            "Incomplete GIF could not be deleted",
                            "The GIF export was cancelled, but Windows still has the incomplete file locked. "
                            "Close any application using it and delete it manually.\n\n"
                            f"File: {item[1]}\nReason: {cleanup_error or 'File is still in use.'}",
                        )
                elif item[0] == "gif_error":
                    self.is_exporting_animation = False
                    self.active_video_export_control = None
                    self.progress.pack_forget()
                    self._set_action_buttons()
                    self.status_var.set("Fractal GIF export failed.")
                    messagebox.showerror("Fractal GIF failed", item[1])
                elif item[0] == "success":
                    _, output_path, render_info = item
                    self.is_exporting_animation = False
                    self.active_video_export_control = None
                    self.progress.configure(value=self.current_animation_frames)
                    self.progress.pack_forget()
                    self._set_action_buttons()
                    backend = render_info.get("backend", "Renderer")
                    codec_label = render_info.get("codec", video_codec_label(self.video_codec_var.get()))
                    encoder_label = render_info.get("encoder_label", f"{codec_label} encoder")
                    self.status_var.set(
                        f"Saved {codec_label} fractal animation ({backend}; {encoder_label}): {output_path}"
                    )
                    encoder_note = (
                        f"\n\nNVENC was unavailable, so the CPU encoder for {codec_label} was used:\n"
                        + str(render_info.get("encoder_fallback_reason"))
                        if render_info.get("encoder_fallback_reason") else ""
                    )
                    messagebox.showinfo(
                        "Fractal animation complete",
                        f"Your {self.current_animation_duration}-second, {self.current_animation_fps}-FPS "
                        f"{codec_label} fractal zoom animation has been saved.\n\n"
                        f"Target bitrate: {self.current_animation_bitrate_kbps // 1000} Mbit/s\n"
                        f"Fractal renderer: {backend}\nVideo encoder: {encoder_label}\n\n"
                        + output_path + encoder_note,
                    )
                elif item[0] == "cancelled":
                    self.is_exporting_animation = False
                    self.active_video_export_control = None
                    self.progress.configure(value=0)
                    self.progress.pack_forget()
                    self._set_action_buttons()
                    removed = item[2] if len(item) > 2 else not os.path.exists(item[1])
                    cleanup_error = item[3] if len(item) > 3 else None
                    if removed:
                        self.status_var.set("Fractal animation cancelled. Incomplete MP4 deleted.")
                    else:
                        self.status_var.set("Fractal animation cancelled, but the incomplete MP4 could not be deleted.")
                        messagebox.showwarning(
                            "Incomplete video could not be deleted",
                            "The animation was cancelled, but Windows still has the incomplete file locked. "
                            "Close any application using it and delete it manually.\n\n"
                            f"File: {item[1]}\nReason: {cleanup_error or 'File is still in use.'}",
                        )
                elif item[0] == "error":
                    self.is_exporting_animation = False
                    self.active_video_export_control = None
                    self.progress.pack_forget()
                    self._set_action_buttons()
                    self.status_var.set("Fractal animation export failed.")
                    messagebox.showerror("Fractal animation failed", item[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll_animation_result)

    def _current_random_video_resolution_limit_message(self):
        """Return the active random 1x1 video-export warning, if any."""
        source_type = getattr(self, "current_image_type", "random")
        pixel_size_var = getattr(self, "pixel_size_var", None)
        try:
            pixel_size = int(pixel_size_var.get()) if pixel_size_var is not None else 1
        except (TypeError, ValueError, tk.TclError):
            pixel_size = 1

        current_image = getattr(self, "base_image", None) or getattr(self, "image", None)
        if current_image is not None and hasattr(current_image, "size"):
            width, height = current_image.size
        else:
            try:
                width = int(self.width_var.get())
                height = int(self.height_var.get())
            except (AttributeError, TypeError, ValueError, tk.TclError):
                return None
        return random_video_export_resolution_limit_message(
            source_type, pixel_size, width, height
        )

    def _current_video_export_restriction_message(self):
        """Return the reason standard video export is unavailable, if any."""
        workspace = getattr(self, "_active_generator_workspace", None)
        current_type = getattr(self, "current_image_type", "random")
        if workspace == "3d" or current_type == "3d":
            if not isinstance(getattr(self, "_voxel3d_scene", None), dict):
                return "Generate a 3D voxel object before exporting a video."
            return None
        if workspace == "fractal" or current_type == "fractal":
            return (
                "Export Video is disabled in Fractal Render mode because it would "
                "only repeat a static fractal image. For animated fractal videos, "
                "open Fractal Tools → Fractal Animation Studio."
            )
        return self._current_random_video_resolution_limit_message()

    def _update_random_video_resolution_restriction_ui(self, busy=None):
        """Refresh the video-export warning and button state for current mode."""
        message = self._current_video_export_restriction_message()
        restricted = bool(message)
        if busy is None:
            busy = any(bool(getattr(self, name, False)) for name in (
                "is_generating", "is_exporting_video", "is_exporting_gif",
                "is_batch_generating", "is_exporting_animation", "is_exporting_audio",
            ))
        if hasattr(self, "video_button"):
            self.video_button.configure(
                state="disabled" if busy or restricted else "normal"
            )
        if hasattr(self, "random_video_resolution_warning"):
            if restricted:
                self.random_video_resolution_warning.configure(text=message)
                self.random_video_resolution_warning.grid()
            else:
                self.random_video_resolution_warning.grid_remove()

    def _hear_pixels_is_available(self):
        """Return whether the current 8/16/24-bit grayscale Random Pixel render supports Hear Pixels."""
        try:
            selected_depth = int(self.depth_var.get())
        except (AttributeError, TypeError, ValueError, tk.TclError):
            return False
        return bool(
            getattr(self, "_active_generator_workspace", "random") == "random"
            and getattr(self, "current_image_type", None) == "random"
            and getattr(self, "current_depth", None) in (8, 16, 24)
            and selected_depth in (8, 16, 24)
            and getattr(self, "current_depth", None) == selected_depth
            and bool(self.grayscale_var.get())
            and getattr(self, "base_image", None) is not None
        )

    def _selected_pixel_scan_rate(self):
        """Return the currently selected, validated pixels-per-second rate."""
        value = self.pixel_audio_scan_rate_var.get()
        return normalize_pixel_scan_rate(value)

    @staticmethod
    def _format_pixel_audio_time(seconds):
        """Format a short or long audio timeline position compactly."""
        value = max(0.0, float(seconds))
        if value < 60.0:
            return f"{value:.1f}s"
        total = int(value)
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"

    def _hear_pixels_duration_seconds(self):
        """Return the exact rounded 48 kHz stream duration for the current image."""
        image = getattr(self, "base_image", None)
        if image is None:
            return 0.0
        width, height = image.size
        pixel_count = max(0, int(width) * int(height))
        rate = self._selected_pixel_scan_rate()
        output_frames = (pixel_count * AUDIO_SAMPLE_RATE + rate - 1) // rate
        return output_frames / float(AUDIO_SAMPLE_RATE)

    def _update_hear_pixels_position_controls(self, eligible=None, busy=False):
        """Refresh the seek range/label while preserving a chosen pixel position."""
        scale = getattr(self, "hear_pixels_position_scale", None)
        if scale is None:
            return
        image = getattr(self, "base_image", None)
        try:
            width, height = image.size if image is not None else (0, 0)
            rate = self._selected_pixel_scan_rate()
            pixel_count = max(0, int(width) * int(height))
            output_frames = (pixel_count * AUDIO_SAMPLE_RATE + rate - 1) // rate
            duration = output_frames / float(AUDIO_SAMPLE_RATE)
        except (AttributeError, TypeError, ValueError, tk.TclError):
            pixel_count, duration = 0, 0.0
            rate = getattr(self, "_pixel_audio_last_rate", DEFAULT_PIXEL_SCAN_RATE)

        signature = (id(image) if image is not None else None, pixel_count)
        if signature != getattr(self, "_pixel_audio_position_source_signature", None):
            self._pixel_audio_position_source_signature = signature
            self._pixel_audio_position_dragging = False
            self._pixel_audio_position_syncing = True
            try:
                self.pixel_audio_position_var.set(0.0)
            finally:
                self._pixel_audio_position_syncing = False

        try:
            current = float(self.pixel_audio_position_var.get())
        except (AttributeError, TypeError, ValueError, tk.TclError):
            current = 0.0
        current = min(max(0.0, current), duration)
        self._pixel_audio_position_syncing = True
        try:
            scale.configure(from_=0.0, to=max(duration, 0.001))
            self.pixel_audio_position_var.set(current)
            self.pixel_audio_position_display_var.set(
                f"{self._format_pixel_audio_time(current)} / "
                f"{self._format_pixel_audio_time(duration)}"
            )
            if eligible is None:
                eligible = self._hear_pixels_is_available()
            scale.configure(state="normal" if eligible and not busy else "disabled")
        except (AttributeError, tk.TclError):
            pass
        finally:
            self._pixel_audio_position_syncing = False

    def _on_hear_pixels_rate_changed(self, _event=None):
        """Apply a selected pixel rate immediately, even during playback."""
        try:
            old_rate = max(
                1, int(getattr(self, "_pixel_audio_last_rate", DEFAULT_PIXEL_SCAN_RATE))
            )
            new_rate = self._selected_pixel_scan_rate()
            playback = getattr(self, "_pixel_audio_playback", None)
            new_seconds = None
            if playback is not None and not playback.finished_event.is_set():
                # The cursor converts its current sample position to the
                # equivalent source-pixel location under a shared lock. Its
                # next callback uses the new rate without reopening the stream.
                new_seconds = playback.set_scan_rate(new_rate)

            if new_seconds is None:
                old_seconds = float(self.pixel_audio_position_var.get())
                source_pixel = old_seconds * old_rate
                new_seconds = source_pixel / float(new_rate)

            self._pixel_audio_last_rate = new_rate
            self._pixel_audio_position_syncing = True
            try:
                self.pixel_audio_position_var.set(new_seconds)
            finally:
                self._pixel_audio_position_syncing = False
            self._update_hear_pixels_position_controls()
            if playback is not None and not playback.finished_event.is_set():
                self.status_var.set(
                    f"Hearing pixels: {new_rate:,} pixels/s · 48 kHz · "
                    "16-bit stereo PCM · paired L/R"
                )
        except (AttributeError, TypeError, ValueError, tk.TclError) as exc:
            try:
                self.status_var.set(f"Could not change live pixel rate: {exc}")
            except (AttributeError, tk.TclError):
                pass

    def _on_hear_pixels_position_changed(self, value=None):
        """Seek continuously as the user drags the audio position slider."""
        if getattr(self, "_pixel_audio_position_syncing", False):
            return
        try:
            seconds = float(value if value not in (None, "") else self.pixel_audio_position_var.get())
            if not np.isfinite(seconds):
                return
            playback = getattr(self, "_pixel_audio_playback", None)
            if playback is not None and not playback.finished_event.is_set():
                seconds = playback.seek_seconds(seconds)
            self.pixel_audio_position_var.set(max(0.0, seconds))
            image = getattr(self, "base_image", None)
            duration = self._hear_pixels_duration_seconds() if image is not None else 0.0
            self.pixel_audio_position_display_var.set(
                f"{self._format_pixel_audio_time(seconds)} / "
                f"{self._format_pixel_audio_time(duration)}"
            )
        except (AttributeError, TypeError, ValueError, tk.TclError):
            pass

    def _on_hear_pixels_position_drag_start(self, _event=None):
        self._pixel_audio_position_dragging = True

    def _on_hear_pixels_position_drag_end(self, _event=None):
        self._pixel_audio_position_dragging = False

    def _sync_hear_pixels_position_from_playback(self, playback):
        """Reflect callback progress without fighting the user's active drag."""
        if playback is None or getattr(self, "_pixel_audio_position_dragging", False):
            return
        position = playback.position_seconds
        self._pixel_audio_position_syncing = True
        try:
            self.pixel_audio_position_var.set(position)
            duration = playback.duration_seconds
            self.pixel_audio_position_display_var.set(
                f"{self._format_pixel_audio_time(position)} / "
                f"{self._format_pixel_audio_time(duration)}"
            )
        except (AttributeError, TypeError, ValueError, tk.TclError):
            pass
        finally:
            self._pixel_audio_position_syncing = False

    def _update_hear_pixels_controls(self, busy=None):
        """Show and enable the latched Play/Stop controls when eligible."""
        frame = getattr(self, "hear_pixels_frame", None)
        if frame is None:
            return
        if busy is None:
            busy = self._workspace_operation_busy()
        eligible = self._hear_pixels_is_available()
        playing = getattr(self, "_pixel_audio_playback", None) is not None
        self._update_hear_pixels_position_controls(eligible=eligible, busy=busy)
        if not eligible or busy:
            if playing:
                self._stop_hear_pixels(update_status=False)
                playing = False
            if not eligible:
                frame.pack_forget()
                return
        if not frame.winfo_manager():
            frame.pack(side="left", padx=(12, 0))
        try:
            # Scan rate is intentionally adjustable while audio is playing;
            # the active cursor applies it safely at the next callback boundary.
            self.hear_pixels_rate_combo.configure(
                state="disabled" if busy else "readonly"
            )
            self.hear_pixels_button.configure(
                state="disabled" if busy or playing else "normal"
            )
            self.hear_pixels_stop_button.configure(
                state="normal" if playing and not busy else "disabled"
            )
            if hasattr(self, "hear_pixels_export_button"):
                self.hear_pixels_export_button.configure(
                    state="disabled" if busy or playing else "normal"
                )
        except tk.TclError:
            pass

    def _build_hear_pixels_pcm16(self):
        """Build the current audible pixel stream, including live pixel geometry."""
        image = getattr(self, "base_image", None)
        if image is None:
            raise ValueError("Generate a Random Pixel image before playing audio.")

        # Hear Pixels follows the current pixel-processing controls. Applying
        # the same deterministic width/height maps used by the preview means
        # those controls can alter the sound without regenerating the source.
        width_var = getattr(self, "random_pixel_width_var", None)
        height_var = getattr(self, "random_pixel_height_var", None)
        random_width = (
            getattr(self, "current_image_type", None) == "random"
            and bool(width_var.get()) if width_var is not None else False
        )
        random_height = (
            getattr(self, "current_image_type", None) == "random"
            and bool(height_var.get()) if height_var is not None else False
        )
        # Pixel doubling is deliberately excluded from audio sonification.
        # The audio timeline scans source pixels at their native resolution;
        # only the independent random width/height geometry options may alter
        # the sequence. This keeps the Pixel Doubling slider purely visual.
        if random_width or random_height:
            image = pixelate_image(
                image,
                pixel_size=1,
                bilinear=False,
                random_pixel_width=random_width,
                random_width_seed=getattr(self, "_pixel_width_seed", None),
                random_pixel_height=random_height,
                random_height_seed=getattr(self, "_pixel_height_seed", None),
            )

        rgb_pixels = np.asarray(image.convert("RGB"), dtype=np.uint8)
        pixel_values = rgb_to_grayscale_values(rgb_pixels)
        return grayscale_pixels_to_pcm16(pixel_values)

    def _refresh_hear_pixels_audio_source(self):
        """Apply live image-control changes to the active audio stream in place."""
        playback = getattr(self, "_pixel_audio_playback", None)
        if playback is None or playback.finished_event.is_set():
            return False
        if not self._hear_pixels_is_available():
            return False
        try:
            pcm16_pixels = self._build_hear_pixels_pcm16()
            # Building the new PCM source can take long enough for playback to
            # finish or be stopped. Never update a stale playback instance.
            if (getattr(self, "_pixel_audio_playback", None) is not playback
                    or playback.finished_event.is_set()):
                return False
            updated = playback.replace_pixel_samples(pcm16_pixels)
            if not updated:
                return False
            self._pixel_audio_source_revision = int(
                getattr(self, "_pixel_audio_source_revision", 0)
            ) + 1
            # Do not seek or reopen the stream: the audio callback adopts
            # the new source data at its next block boundary.
            return True
        except Exception as exc:
            try:
                self.status_var.set(f"Could not update live pixel audio: {exc}")
            except (AttributeError, tk.TclError):
                pass
            return False

    def _on_hear_pixels_start(self):
        """Start pixel playback with a normal click; it runs until Stop or EOF."""
        if getattr(self, "_pixel_audio_playback", None) is not None:
            return
        if not self._hear_pixels_is_available():
            return
        try:
            scan_rate = self._selected_pixel_scan_rate()
            # Use the current image processing state, including black-pixel
            # distribution and optional random 1–4 width/height dimensions.
            pcm16_pixels = self._build_hear_pixels_pcm16()
            playback = PixelAudioPlayback(pcm16_pixels, scan_rate)
            start_seconds = max(0.0, float(self.pixel_audio_position_var.get()))
            if start_seconds >= playback.duration_seconds:
                start_seconds = 0.0
            playback.seek_seconds(start_seconds)
            playback.start()
            self._pixel_audio_last_rate = scan_rate
            self._pixel_audio_playback = playback
            self.pixel_audio_position_var.set(start_seconds)
            self._on_hear_pixels_position_changed(start_seconds)
            self._update_hear_pixels_controls()
            self.status_var.set(
                f"Hearing pixels: {scan_rate:,} pixels/s · 48 kHz · 16-bit stereo PCM · paired L/R"
            )
            self._schedule_hear_pixels_poll()
        except Exception as exc:
            self._pixel_audio_playback = None
            self._update_hear_pixels_controls()
            self.status_var.set(f"Pixel audio could not start: {exc}")
            messagebox.showerror("Hear Pixels", str(exc))

    def _on_hear_pixels_stop(self):
        """Stop playback when the separate Stop button is clicked."""
        self._stop_hear_pixels(update_status=True)

    def _open_hear_pixels_export_dialog(self):
        """Open duration/format settings for a single-pass WAV or FLAC export."""
        if not self._hear_pixels_is_available() or self._workspace_operation_busy():
            return
        try:
            scan_rate = self._selected_pixel_scan_rate()
            width, height = self.base_image.size
            pixel_count = int(width) * int(height)
            maximum_minutes = maximum_export_duration_minutes(pixel_count, scan_rate)
        except Exception as exc:
            messagebox.showerror("Export Audio", str(exc))
            return

        previous_minutes = getattr(self, "_pixel_audio_export_duration_minutes", None)
        try:
            initial_minutes = (
                maximum_minutes if previous_minutes is None
                else min(maximum_minutes, max(1, int(previous_minutes)))
            )
        except (TypeError, ValueError):
            initial_minutes = maximum_minutes

        dialog = tk.Toplevel(self.root)
        dialog.title("Export Hear Pixels Audio")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        self._pixel_audio_export_settings_dialog = dialog
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill="both", expand=True)

        ttk.Label(body, text="Export the current image as a single audio pass.").pack(anchor="w")
        ttk.Label(
            body,
            text=f"Source image: {width} × {height} · Pixel rate: {scan_rate:,} pixels/s",
        ).pack(anchor="w", pady=(4, 12))

        duration_row = ttk.Frame(body)
        duration_row.pack(fill="x", pady=3)
        ttk.Label(duration_row, text="Duration:", width=15).pack(side="left")
        duration_var = tk.StringVar(value=str(initial_minutes))
        duration_spin = ttk.Spinbox(
            duration_row, from_=1, to=maximum_minutes, increment=1,
            textvariable=duration_var, width=9, justify="right",
        )
        duration_spin.pack(side="left")
        ttk.Label(duration_row, text="min").pack(side="left", padx=(6, 0))

        format_row = ttk.Frame(body)
        format_row.pack(fill="x", pady=3)
        ttk.Label(format_row, text="Audio format:", width=15).pack(side="left")
        format_var = tk.StringVar(value=getattr(self, "_pixel_audio_export_format", "WAV"))
        format_combo = ttk.Combobox(
            format_row, textvariable=format_var, state="readonly", width=23,
            values=("WAV · PCM 16-bit", "FLAC · PCM 16-bit"),
        )
        format_combo.current(0 if format_var.get().upper() != "FLAC" else 1)
        format_combo.pack(side="left")

        maximum_label = ttk.Label(
            body, text=f"Maximum for this image and rate: {maximum_minutes} min",
            style="StudioMuted.TLabel",
        )
        maximum_label.pack(anchor="w", pady=(9, 2))
        ttk.Label(
            body,
            text="48 kHz · 16-bit · Stereo · No looping. Export stops at the selected duration.",
            style="StudioMuted.TLabel",
            wraplength=390,
        ).pack(anchor="w", pady=(0, 12))

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(4, 0))

        def close_dialog():
            try:
                dialog.grab_release()
            except tk.TclError:
                pass
            if dialog.winfo_exists():
                dialog.destroy()

        def begin_export():
            try:
                minutes = int(duration_var.get().strip())
            except (AttributeError, TypeError, ValueError):
                messagebox.showerror("Export Audio", "Enter a whole number of minutes.", parent=dialog)
                return
            if not 1 <= minutes <= maximum_minutes:
                messagebox.showerror(
                    "Export Audio",
                    f"Choose a duration from 1 to {maximum_minutes} minutes.",
                    parent=dialog,
                )
                return
            selected_format = "FLAC" if format_var.get().upper().startswith("FLAC") else "WAV"
            extension = ".flac" if selected_format == "FLAC" else ".wav"
            output_path = filedialog.asksaveasfilename(
                parent=dialog,
                title=f"Save {selected_format} audio",
                initialfile=f"random_pixels_audio{extension}",
                defaultextension=extension,
                filetypes=(
                    ("FLAC audio", "*.flac"), ("WAV audio", "*.wav")
                ) if selected_format == "FLAC" else (
                    ("WAV audio", "*.wav"), ("FLAC audio", "*.flac")
                ),
            )
            if not output_path:
                return
            requested_output_path = output_path
            output_root, _old_extension = os.path.splitext(output_path)
            output_path = output_root + extension
            if (output_path != requested_output_path and os.path.exists(output_path)):
                overwrite = messagebox.askyesno(
                    "Overwrite existing audio",
                    f"The selected {selected_format} file already exists:\n\n{output_path}\n\nReplace it?",
                    parent=dialog,
                )
                if not overwrite:
                    return
            try:
                rgb_pixels = np.asarray(self.base_image.convert("RGB"), dtype=np.uint8)
                gray_pixels = rgb_to_grayscale_values(rgb_pixels)
                pcm16_pixels = grayscale_pixels_to_pcm16(gray_pixels)
                expected_frames = estimate_export_frames(
                    pcm16_pixels.size, scan_rate, minutes
                )
            except Exception as exc:
                messagebox.showerror("Export Audio", str(exc), parent=dialog)
                return
            self._pixel_audio_export_duration_minutes = minutes
            self._pixel_audio_export_format = selected_format
            close_dialog()
            self._start_hear_pixels_audio_export(
                pcm16_pixels, scan_rate, minutes, output_path,
                selected_format, expected_frames,
            )

        ttk.Button(
            buttons, text="Export", command=begin_export,
            style="StudioPrimary.TButton",
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            buttons, text="Cancel", command=close_dialog,
            style="StudioUtility.TButton",
        ).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        dialog.bind("<Escape>", lambda _event: close_dialog())
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dialog.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - dialog.winfo_height()) // 2)
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        duration_spin.focus_set()
        duration_spin.selection_range(0, "end")

    def _start_hear_pixels_audio_export(
        self, pcm16_pixels, scan_rate, duration_minutes, output_path,
        audio_format, expected_frames,
    ):
        """Start a cancellable background WAV/FLAC writer."""
        if self.is_exporting_audio:
            return
        self.is_exporting_audio = True
        self._pixel_audio_export_cancel_event = threading.Event()
        self._pixel_audio_export_progress = {"frames": 0, "total": int(expected_frames)}
        self._pixel_audio_export_queue = queue.Queue()

        progress_window = tk.Toplevel(self.root)
        progress_window.title("Exporting Pixel Audio")
        progress_window.transient(self.root)
        progress_window.resizable(False, False)
        self._pixel_audio_export_progress_window = progress_window
        progress_body = ttk.Frame(progress_window, padding=16)
        progress_body.pack(fill="both", expand=True)
        progress_label = ttk.Label(
            progress_body, text=f"Preparing {audio_format} export…", width=48
        )
        progress_label.pack(anchor="w", pady=(0, 8))
        progress_bar = ttk.Progressbar(
            progress_body, orient="horizontal", mode="determinate",
            maximum=1000, length=390,
        )
        progress_bar.pack(fill="x")
        cancel_button = ttk.Button(
            progress_body, text="Cancel Export", style="StudioDanger.TButton",
            command=self._cancel_hear_pixels_audio_export,
        )
        cancel_button.pack(anchor="e", pady=(12, 0))
        progress_window.protocol("WM_DELETE_WINDOW", self._cancel_hear_pixels_audio_export)
        progress_window.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - progress_window.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - progress_window.winfo_height()) // 2)
        progress_window.geometry(f"+{x}+{y}")

        self._pixel_audio_export_progress_widgets = (progress_label, progress_bar, cancel_button)
        self.status_var.set(f"Preparing {audio_format} audio export ({duration_minutes} min)…")
        self._set_action_buttons()

        def report_progress(frames_written, total_frames):
            state = self._pixel_audio_export_progress
            if state is not None:
                state["frames"] = int(frames_written)
                state["total"] = int(total_frames)

        def worker():
            try:
                result = export_pixel_audio_file(
                    pcm16_pixels, scan_rate, duration_minutes, output_path,
                    audio_format=audio_format,
                    cancel_event=self._pixel_audio_export_cancel_event,
                    progress_callback=report_progress,
                )
                self._pixel_audio_export_queue.put(("success", result))
            except PixelAudioExportCancelled:
                self._pixel_audio_export_queue.put(("cancelled", None))
            except Exception as exc:
                self._pixel_audio_export_queue.put(("error", f"{type(exc).__name__}: {exc}"))

        self._pixel_audio_export_thread = threading.Thread(
            target=worker, name="HearPixelsExport", daemon=True
        )
        self._pixel_audio_export_thread.start()
        self._schedule_hear_pixels_audio_export_poll()

    def _cancel_hear_pixels_audio_export(self):
        """Request cancellation of the active streamed audio export."""
        event = getattr(self, "_pixel_audio_export_cancel_event", None)
        if event is not None:
            event.set()
        widgets = getattr(self, "_pixel_audio_export_progress_widgets", None)
        if widgets:
            try:
                widgets[0].configure(text="Cancelling export…")
                widgets[2].configure(state="disabled", text="Cancelling…")
            except tk.TclError:
                pass

    def _schedule_hear_pixels_audio_export_poll(self):
        if self._pixel_audio_export_poll_after_id is None:
            self._pixel_audio_export_poll_after_id = self.root.after(150, self._poll_hear_pixels_audio_export)

    def _poll_hear_pixels_audio_export(self):
        self._pixel_audio_export_poll_after_id = None
        state = self._pixel_audio_export_progress
        widgets = getattr(self, "_pixel_audio_export_progress_widgets", None)
        if state is not None and widgets:
            total = max(1, int(state.get("total", 1)))
            written = min(total, max(0, int(state.get("frames", 0))))
            fraction = written / total
            try:
                widgets[1].configure(value=int(fraction * 1000))
                widgets[0].configure(text=f"Exporting audio: {fraction * 100:.1f}%")
            except tk.TclError:
                pass
        try:
            result_kind, result = self._pixel_audio_export_queue.get_nowait()
        except queue.Empty:
            if self.is_exporting_audio:
                self._schedule_hear_pixels_audio_export_poll()
            return

        self.is_exporting_audio = False
        self._pixel_audio_export_thread = None
        self._pixel_audio_export_cancel_event = None
        self._pixel_audio_export_progress = None
        self._pixel_audio_export_progress_widgets = None
        window = self._pixel_audio_export_progress_window
        self._pixel_audio_export_progress_window = None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                pass
        self._set_action_buttons()

        if result_kind == "success":
            actual_minutes = max(1, int(round(result["duration_minutes"])))
            self.status_var.set(f"Audio export completed: {result['path']}")
            messagebox.showinfo(
                "Audio export complete",
                f"Saved {result['format']} audio.\n\n"
                f"Duration: {actual_minutes} min\n"
                f"Audio: 48 kHz · 16-bit · Stereo\n"
                f"Pixels: {result['pixels']:,}\n\n"
                f"{result['path']}",
            )
        elif result_kind == "cancelled":
            self.status_var.set("Audio export cancelled. Incomplete file removed.")
        else:
            self.status_var.set("Audio export failed.")
            messagebox.showerror("Audio export failed", str(result))

    def _schedule_hear_pixels_poll(self):
        """Poll the audio callback's completion flag without touching Tk off-thread."""
        if getattr(self, "_pixel_audio_poll_after_id", None) is None:
            self._pixel_audio_poll_after_id = self.root.after(
                40, self._poll_hear_pixels_playback
            )

    def _poll_hear_pixels_playback(self):
        self._pixel_audio_poll_after_id = None
        playback = getattr(self, "_pixel_audio_playback", None)
        if playback is None:
            return
        self._sync_hear_pixels_position_from_playback(playback)
        if playback.finished_event.is_set():
            error = playback.error
            self._stop_hear_pixels(update_status=False)
            if error:
                self.status_var.set(f"Pixel audio playback failed: {error}")
            else:
                self.status_var.set("Pixel audio scan completed at the final image pixel.")
            return
        self._schedule_hear_pixels_poll()

    def _stop_hear_pixels(self, update_status=False):
        """Stop and release any active pixel-audio output stream."""
        playback = getattr(self, "_pixel_audio_playback", None)
        self._pixel_audio_playback = None
        if playback is not None:
            self._sync_hear_pixels_position_from_playback(playback)
            try:
                playback.stop()
            except Exception:
                pass
        after_id = getattr(self, "_pixel_audio_poll_after_id", None)
        if after_id is not None:
            try:
                self.root.after_cancel(after_id)
            except (AttributeError, tk.TclError):
                pass
            self._pixel_audio_poll_after_id = None
        if hasattr(self, "hear_pixels_rate_combo"):
            try:
                can_play = (self._hear_pixels_is_available()
                            and not self._workspace_operation_busy())
                self.hear_pixels_rate_combo.configure(
                    state="readonly" if can_play else "disabled"
                )
                if hasattr(self, "hear_pixels_button"):
                    self.hear_pixels_button.configure(
                        state="normal" if can_play else "disabled"
                    )
                if hasattr(self, "hear_pixels_stop_button"):
                    self.hear_pixels_stop_button.configure(state="disabled")
                if hasattr(self, "hear_pixels_export_button"):
                    self.hear_pixels_export_button.configure(
                        state="normal" if can_play and self._pixel_audio_playback is None else "disabled"
                    )
                if hasattr(self, "hear_pixels_position_scale"):
                    self.hear_pixels_position_scale.configure(
                        state="normal" if can_play else "disabled"
                    )
            except tk.TclError:
                pass
        if update_status and playback is not None:
            self.status_var.set("Pixel audio playback stopped.")

    def _set_action_buttons(self):
        busy = (self.is_generating or self.is_exporting_video or self.is_exporting_gif
                or self.is_batch_generating or self.is_exporting_animation
                or getattr(self, "is_exporting_audio", False))
        self.generate_button.configure(state="disabled" if busy else "normal")
        self.fractal_button.configure(state="disabled" if busy else "normal")
        if hasattr(self, "voxel3d_button"):
            self.voxel3d_button.configure(state="disabled" if busy else "normal")
        self.fractal_type_combo.configure(state="disabled" if busy else "readonly")
        self.rendering_mode_combo.configure(state="disabled" if busy else "readonly")
        if hasattr(self, "reset_view_button"):
            self.reset_view_button.configure(
                state="normal" if self.current_image_type == "fractal" and self.current_fractal_view_state and not busy else "disabled"
            )
        self._update_random_video_resolution_restriction_ui(busy=busy)
        export_active = bool(self.is_exporting_video or self.is_exporting_animation)
        if export_active:
            if not self.cancel_video_button.winfo_manager():
                if self.gif_button.winfo_manager():
                    self.cancel_video_button.pack(side="left", padx=6, before=self.gif_button)
                else:
                    self.cancel_video_button.pack(side="left", padx=6)
            cancelling = bool(
                self.active_video_export_control is not None
                and self.active_video_export_control.cancelled
            )
            self.cancel_video_button.configure(
                text="Cancelling..." if cancelling else "Cancel Export",
                state="disabled" if cancelling else "normal",
            )
        else:
            self.cancel_video_button.pack_forget()
            self.cancel_video_button.configure(text="Cancel Export", state="disabled")
        self.video_codec_combo.configure(state="disabled" if busy else "readonly")
        self.gif_button.configure(state="disabled" if busy else "normal")
        self.duration_scale.configure(state="disabled" if busy else "normal")
        self.fps_scale.configure(state="disabled" if busy else "normal")
        self.rotation_scale.configure(state="disabled" if busy else "normal")
        for axis_scale_name in ("rotation_x_scale", "rotation_z_scale"):
            axis_scale = getattr(self, axis_scale_name, None)
            if axis_scale is not None:
                axis_scale.configure(
                    state=("disabled" if busy or getattr(self, "_active_generator_workspace", "random") != "3d" else "normal")
                )
        direction_state = "disabled" if busy else "readonly"
        self.rotation_direction_combo.configure(state=direction_state)
        image_rotation_reset = getattr(self, "rotation_reset_button", None)
        if image_rotation_reset is not None:
            image_rotation_reset.configure(state="disabled" if busy else "normal")
        rotation_3d_reset = getattr(self, "rotation_3d_reset_button", None)
        if rotation_3d_reset is not None:
            rotation_3d_reset.configure(state="disabled" if busy else "normal")
        self.gif_duration_scale.configure(state="disabled" if busy else "normal")
        self.gif_resolution_combo.configure(state="disabled" if busy else "readonly")
        self.resolution_combo.configure(state="disabled" if busy else "readonly")
        self.pixel_size_scale.configure(state="disabled" if busy else "normal")
        self.depth_combo.configure(state="disabled" if busy else "readonly")
        if hasattr(self, "grayscale_check"):
            self.grayscale_check.configure(state="disabled" if busy else "normal")
        for control_name in (
            "voxel_object_shape_combo", "voxel_pixel_shape_combo",
            "voxel_size_combo", "voxel_backend_combo",
        ):
            control = getattr(self, control_name, None)
            if control is not None:
                control.configure(state="disabled" if busy else "readonly")
        for control_name in (
            "pixel_width_check", "pixel_height_check", "pixel_probability_button",
            "black_pixel_percent_scale",
        ):
            control = getattr(self, control_name, None)
            if control is not None:
                control.configure(state="disabled" if busy else "normal")
        self.effect_combo.configure(state="disabled" if busy else "readonly")
        if hasattr(self, "screen_shape_combo"):
            self.screen_shape_combo.configure(state="disabled" if busy else "readonly")
        if hasattr(self, "fractal_tools_menu_button"):
            self.fractal_tools_menu_button.configure(state="disabled" if busy else "normal")
        self.save_button.configure(
            state="normal" if self.image is not None and not busy else "disabled"
        )
        # A user may change workspaces during an active render/export. The view
        # switches immediately, while global grayscale/depth settings are only
        # swapped once the worker no longer reads them.
        if not busy:
            self._sync_selected_workspace_preferences()
        self._update_workspace_navigation_state()
        self._update_workspace_control_states(busy=busy)
        self._update_hear_pixels_controls(busy=busy)

    def show_preview(self):
        if self.image is None:
            return

        canvas_width = max(1, self.canvas.winfo_width())
        canvas_height = max(1, self.canvas.winfo_height())
        max_width = max(1, canvas_width - 20)
        max_height = max(1, canvas_height - 20)
        image_width, image_height = self.image.size
        scale = min(1.0, max_width / image_width, max_height / image_height)
        preview_size = (
            min(max_width, max(1, int(round(image_width * scale)))),
            min(max_height, max(1, int(round(image_height * scale)))),
        )
        # Resize directly from the source image. The former copy()+thumbnail()
        # path duplicated the entire 4K/8K frame before making a small preview.
        preview = (
            self.image
            if preview_size == self.image.size
            else self.image.resize(preview_size, Image.Resampling.NEAREST)
        )
        if preview.mode == "RGBA":
            background = Image.new("RGBA", preview.size, self.preview_canvas_bg)
            preview = Image.alpha_composite(background, preview).convert("RGB")
        elif preview.mode != "RGB":
            preview = preview.convert("RGB")
        self.preview_photo = ImageTk.PhotoImage(preview)
        self.canvas.delete("all")
        left = (canvas_width - preview.width) // 2
        top = (canvas_height - preview.height) // 2
        self.preview_bounds = (left, top, preview.width, preview.height)
        self.canvas.create_image(
            left,
            top,
            image=self.preview_photo,
            anchor="nw",
            tags=("preview_image",),
        )

    def on_resize(self, _event):
        self.show_preview()

    def save_image(self):
        if self.image is None:
            return

        initial_filename, export_number = next_export_filename(
            self.current_image_type, ".png"
        )
        filename = filedialog.asksaveasfilename(
            title="Save generated image",
            initialfile=initial_filename,
            defaultextension=".png",
            filetypes=[("PNG image", "*.png"), ("All files", "*.*")],
        )
        if not filename:
            return

        try:
            save_export_sequence_number(export_number)
            image_to_save = self.image
            if getattr(self, "current_image_type", None) == "3d":
                image_to_save = composite_voxel_png_on_black(self.image)
            image_to_save.save(filename, "PNG", optimize=False)
            self.status_var.set(f"Saved PNG: {filename}")
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))


if __name__ == "__main__":
    app_window = tk.Tk()
    try:
        RandomPixelGenerator(app_window)
    except RuntimeError as exc:
        app_window.withdraw()
        messagebox.showerror("Missing application dependency", str(exc))
        app_window.destroy()
        raise SystemExit(1)
    app_window.mainloop()
