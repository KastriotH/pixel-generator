RPG Studio — Dark Studio Interface (V1.7.12)
=========================================

Workspace preview geometry update (2026-12-05): Pixel and Fractal keep the same preview canvas height by reserving a one-line interaction-help footer in both modes. The footer text changes per workspace without hiding the widget or resizing the main window; the displayed preview bounds remain identical for same-aspect cached images.

Random Pixel Generator and Fractal Generator also retain independent Grayscale and Pixel doubling settings in `workspace_visual_preferences.json`; each restores its own last-used values when switching workspaces and after restarting the app.

The main window now uses a professional studio layout: a compact left navigation rail, a large central live preview, and a right-side settings inspector. The advanced renderer, video codec, duration, GIF, and rotation controls remain available in an expandable export settings drawer. Existing generation, CPU/Numba, OpenCL, PCG64DXSM, PNG/GIF/MP4 export, and saved-preference behavior are retained. All 30 ttkbootstrap themes remain available, with Nord Dark as the default for a new profile.


Independent workspace color depth (2026-12-04): Random Pixel Generator starts at 1-bit for a fresh profile, while Fractal Generator starts at 24-bit. Each workspace retains its own last-used value independently across mode switches and application restarts. Restoring a fractal bookmark also updates the remembered Fractal depth.

Fractal palette editing update (2026-12-04): Double-click any color value in the right-side Gradient color stops list to open the same Edit gradient color chooser used by the Edit Selected button. The clicked row is selected automatically.

Workspace sizing and palette dialog fix (2026-12-04): Startup width now scales to 95% of the monitor's usable horizontal area while respecting a 1450-pixel preferred minimum and safe desktop margins. The width stays fixed while output resolution changes. Both palette editors now adapt to their content; the fractal palette actions are arranged in two rows to avoid clipped buttons, and the low-bit palette editor is centered over the main window.

Main-window layout update: the Image rotation slider is positioned to the left of the Rotation direction selector. The direction selector height is synchronized to the slider height and re-synchronized when the application theme changes.

Random Pixel Image, Fractal, GIF & OpenCL-Accelerated H.264 / H.265 Video Generator — Windows Build

Features
--------
- Themes menu includes all 30 curated ttkbootstrap themes: 15 families with Light and Dark variants (Bootstrap, PyData, Nord, Solarized, Catppuccin, Gruvbox, Dracula, Tokyo Night, One, Everforest, Vapor, Minty, Pulse, United and Sandstone)
- Theme changes apply immediately without restarting the application; Nord Dark is the default
- Selected theme is remembered between launches in a separate per-user theme_preference.json settings file
- Themed ttk controls, menus, classic Tk sliders, preview canvas and About hyperlink follow the active palette
- Themes menu is positioned immediately to the left of About at the far-right side of the application menu bar; About remains the rightmost menu and displays: Pixel Generator V1.7.12
- The About window includes a clickable GitHub project link that opens https://github.com/KastriotH/pixel-generator in the default web browser
- Default image size: 1920 × 1080
- Default Random Pixel color depth: 1 bit (pure black and pure white); default Fractal color depth: 24-bit full RGB
- Color depth selector offers exactly six choices: 1, 2, 4, 8, 16 and 24 bits; choosing a depth automatically generates a new image at that depth
- 1, 2, 4 and 8-bit images use indexed palettes; 1-bit defaults to black and white, while 2/4-bit retain randomized palettes unless a custom palette is applied
- 16-bit and 24-bit images use direct RGB color with the selected number of bits distributed across red, green and blue
- 24-bit mode is full RGB888 color with up to 16,777,216 possible colors
- Resolution dropdown replaces the separate X/Y fields and offers 53 practical presets grouped as 4:3, 16:9 and 21:9-class ultrawide
- Default image resolution: 1920 × 1080 (16:9)
- Selecting a resolution immediately resizes the main application window to fit the selected image dimensions and regenerates the current random image or fractal at that resolution
- The application automatically detects the current screen dimensions on each resize; on Windows it uses the desktop work area (excluding the taskbar) where available, and keeps the complete window inside those boundaries
- When an image resolution is larger than the screen, only the application window and preview are constrained to fit; the selected full image resolution is preserved for PNG and other image output
- Saved window coordinates are revalidated against the currently detected screen work area at startup, so a window saved on a previous/larger display is brought back on-screen
- The preset list includes common sizes from compact resolutions through 8K-class output; mathematically possible resolutions are unlimited, so the dropdown uses a curated set of practical presets. Common ultrawide monitor modes are included in the 21:9 class even where panel timings are slightly wider or narrower than an exact 7:3 ratio
- Image preview and PNG export use the selected resolution
- The resolution dropdown and a wide 750-pixel pixel-doubling slider share the top control row
- Generate Random Image, Generate Random Fractal, Save PNG, Export Video and Export GIF controls appear first on the lower control row, followed by the color-depth selector, Screen effect dropdown and Apply Effect button
- Generate Random Fractal button uses an adjacent Fractal type dropdown with seven families: Mandelbrot, Julia Set, Burning Ship, Tricorn (Mandelbar), Multibrot (Power 3), Celtic Mandelbrot and Phoenix; Mandelbrot remains the default
- Each fractal generation randomizes the view center, zoom level and color-cycle mapping; Julia and Phoenix also randomize their defining complex parameters; some generations show broader overviews while others explore detailed regions
- Fractals honor the selected 1–24-bit color depth and use the current pixel-block and applied screen-effect settings
- Changing the fractal type while viewing a fractal regenerates immediately; changing color depth or resolution also regenerates the currently selected fractal family
- Fractal renderer offers three modes: CPU (Numba multi-threaded, default), Automatic (benchmarks CPU vs OpenCL GPU), and GPU (OpenCL); the selected mode is remembered between launches
- Automatic mode benchmarks the selected fractal family at a representative resolution, caches the CPU/GPU decision by device/driver, CPU configuration, fractal family and selected output resolution, and prefers CPU when results are within 3%
- GPU mode uses PyOpenCL and the NVIDIA OpenCL driver; Automatic mode falls back to Numba CPU if no compatible OpenCL GPU is found or GPU initialization fails
- OpenCL GPU kernels use double precision for the fractal escape-time iteration; GPU computation is row-chunked to bound temporary memory and the existing color/palette pipeline is shared with CPU output
- Fractal families use escape-time equations: Mandelbrot (z²+c), Julia Set (z²+c with a randomized complex constant), Burning Ship (absolute real/imaginary components before squaring), Tricorn/Mandelbar (conjugate iteration), cubic Multibrot (z³+c), Celtic Mandelbrot (absolute real component of z²) and Phoenix (quadratic recurrence with a prior-iteration term)
- All fractal families support the same six color depths, pixel-doubling preview and screen effects, and PNG export
- Fast NumPy-based random pixel generation
- Pixel doubling slider: square pixel blocks from 1×1 to 32×32 for still images and video
- Moving the pixel doubling slider updates the image preview immediately; no regeneration button is needed
- Optional Pixel width (1–4) and Pixel height (1–4) switches independently vary horizontal and vertical pixel-run sizes for Random Pixel output; both can be enabled together
- Pixel probabilities dialog provides four independent percentage controls for width and four for height; each distribution always totals exactly 100%, and changing one percentage automatically redistributes the remaining three proportionally
- Width and height probability distributions are independent, default to 25% per length, include a Reset to 25% each action, and are saved between application launches
- Weighted pixel-length probabilities are used consistently by preview, PNG, animated GIF and MP4 processing on CPU and OpenCL; fractal generation is unaffected
- Screen effect dropdown includes blur, sharpen, posterize, grayscale, sepia, invert, edge detection, emboss, high contrast, vignette and vintage effects
- Apply Effect refreshes the current preview; Save PNG and all video/GIF export paths use the applied effect
- Screen Shape dropdown offers Default, Circle, Ellipse, Star, Kite, Triangle, Square, Hexagon, Pentagon, Octagon, Rhombus, Trapezium, Rectangle, Parallelogram, Semi-circle, Heart and Crescent; each non-default shape masks the outside area to black with antialiased edges and preserves natural proportions
- Screen shape updates the preview immediately and is applied to Random Pixel and Fractal Generator output, including PNG, GIF and video exports; Fractal Animation Studio exports use the same selected shape
- Rotating MP4 exports rotate the selected shape with the image synchronously; CPU masking uses a parallel Numba integer kernel and OpenCL applies masking inside the GPU rotation kernel
- During rotating MP4 video exports, the selected screen silhouette rotates synchronously with the image content
- Choosing a different dropdown value does not change the current image until Apply Effect is pressed
- The application remembers the main window position between launches
- Window position is saved automatically after moving the window and when closing the application, in the current user profile
- Exact output dimensions are preserved; partial blocks are clipped at non-divisible edges
- H.264/AVC or H.265/HEVC MP4 export generates a fresh random pixel image on every frame when the current source is Generate Random Image; when the current source is a fractal, it rotates a snapshot of that fractal. Rotation is smooth from 0° to a selected 0–720° angle
- H.264/AVC and H.265/HEVC export use the Renderer dropdown: Automatic prefers the available OpenCL GPU and falls back to CPU, GPU forces OpenCL, and CPU keeps the NumPy/Pillow + FFmpeg filter pipeline
- OpenCL random-video rendering synthesizes fresh random pixel patterns and applies the progressive 0–720° rotation together in a single GPU kernel, then transfers small frame batches to FFmpeg for H.264/AVC or H.265/HEVC encoding
- OpenCL video batches are memory-bounded (approximately 32 MB per batch, maximum four frames) to keep 1080p and 4K exports within practical GPU memory use
- Fractal Animation Studio applies video rotation with OpenCL when the selected fractal renderer is GPU; CPU mode continues to use FFmpeg
- Fractal Animation Studio can also export an animated fractal GIF alongside MP4; it reuses the current fractal family, saved viewport and complex parameters, custom palette, zoom target, pixel size, applied screen effect and 0–720° rotation
- Fractal Animation Studio GIF export includes a dedicated resolution dropdown with exactly the same 13 presets as the normal GIF exporter; its selected resolution is applied to the actual fractal rendering and every saved GIF frame
- Random Pixel and Fractal Animation Studio GIFs offer a shared 25-FPS / 50-FPS graphical toggle switch; 25 FPS is the default and both rates use exact GIF centisecond timing, independently of the MP4 frame-rate selector
- Video codec selector offers H.264/AVC and H.265/HEVC. H.264/AVC is the default.
- Bitrate-controlled H.264/AVC and H.265/HEVC exports use resolution-based fixed targets. Fresh random-image video at 1×1 uses constrained quality mode: H.264 NVENC VBR-CQ 12 and CPU x264 CRF 12 share a 500 Mbit/s ceiling at every resolution; H.265 uses VBR-CQ/CRF 20 with the same 500 Mbit/s maximum-bitrate ceiling at every resolution. Both codecs encode 1×1 frames as intra-only.
- H.264/AVC prefers NVIDIA h264_nvenc and falls back to CPU libx264 when NVENC is unavailable; H.265/HEVC prefers NVIDIA hevc_nvenc and falls back to CPU libx265. Each codec has an independent runtime encoder probe and fallback cache.
- OpenCL accelerates random-frame generation and image rotation; NVENC accelerates video compression when available. If NVENC cannot initialize, CPU software encoding remains available.
- Animated GIF export button follows Export Video; the color-depth selector is followed by the Screen effect dropdown and Apply Effect button
- GIF export offers 13 selectable preset resolutions: 32 × 24, 64 × 48, 96 × 64, 128 × 96, 160 × 128, 256 × 192, 320 × 200, 192 × 108, 384 × 216, 400 × 300, 512 × 384, 640 × 360 and 640 × 480; the default remains 384 × 216
- GIF duration slider provides 30 whole-second positions (1–30 seconds), defaults to 5 seconds and sits alongside the video duration and frame-rate controls; the selected GIF duration and GIF frame-rate setting determine the total frame count (25 or 50 frames per second)
- GIF resolution is selected independently from the 13-item preset dropdown; the chosen width and height are applied to every generated frame and verified in the saved GIF
- GIF frames use the current color depth, pixel-doubling and applied screen effect, with a fresh random pattern for each frame
- Main Random Pixel animated GIF export also honors the Image Rotation slider and Clockwise/Counterclockwise selector; rotation progresses smoothly from 0° to the selected 0–720° angle across the GIF frames and is applied before the selected screen effect
- GIF output uses a shared 256-color palette across frames for stable playback; GIF itself is limited to 256 colors per frame
- GIF timing uses exact 40 ms delays at 25 FPS or 20 ms delays at 50 FPS (GIF stores centisecond delays), preserving the selected whole-second duration
- Video duration: 1–60 seconds
- Frame rate: 30, 60, or 120 FPS; the compact slider has exactly three positions
- Video duration slider has exactly 60 discrete whole-second positions (1–60 seconds), with a 600-pixel track for easier selection; it sits beside the compact three-position frame-rate slider (30, 60 or 120 FPS)
- Video image rotation has a 0–720° slider and Clockwise/Counterclockwise direction selector; 0° leaves the image unchanged, 360° completes one full turn and 720° completes two full turns, and rotation is smooth across the video. FFmpeg CPU-path direction mapping is validated using decoded video frames; OpenCL uses the matching image-coordinate convention
- Fixed-bitrate MP4 exports use resolution-based targets: 200 Mbit/s at 1920×1080 and 300 Mbit/s at 3840×2160. Random Pixel CPU H.264 exports with 2×2–32×32 pixel doubling use a 300 Mbit/s target at every supported resolution; the target bitrate selector has been removed.
- Fresh random-image video at 1×1 automatically uses Constant Quality Mode. GPU H.264, H.265, and Fractal Generator exports retain their existing resolution-based bitrate profiles.
- The codec is selectable in the main video controls and Fractal Animation Studio; H.264/AVC is the default
- FFmpeg child console windows are suppressed on Windows
- Video export streams frames to FFmpeg to limit memory use
- Video resolution limits depend on codec: H.264/AVC remains limited to 8,294,400 pixels per frame (up to 3840 × 2160 / 4K UHD); H.265/HEVC supports up to 35,651,584 pixels per frame (including 7680 × 4320 / 8K UHD, subject to the selected encoder and frame-rate limits)

Memory note
-----------
24-bit images use three bytes per pixel for RGB color data. Large image dimensions
therefore require more memory than indexed 1–8 bit images.


Sequential export filenames
---------------------------
Every accepted PNG, GIF, and MP4 export receives the next number in one shared
sequence across Random Pixel and Fractal Generator/Fractal Animation Studio
exports. The counter is persisted in the per-user application settings folder
and continues after restarting the application. Cancelling a Save dialog does
not consume a number. Example filenames: random pixel-1.mp4,
random fractal-2.gif, random pixel-3.png.

Windows executable build
------------------------
1. Install Python 3.10 or newer for Windows from https://www.python.org/downloads/windows/
   and enable "Add Python to PATH".
2. Extract this ZIP archive.
3. Double-click build_windows.bat.
4. EXE will be created at:
   dist\RandomPixelGenerator.exe

The build installs NumPy, Numba, llvmlite, PyOpenCL, Pillow, imageio-ffmpeg, ttkbootstrap 2.2.7 and PyInstaller. ttkbootstrap supplies the 30 built-in themes; PyOpenCL supplies the OpenCL Python bindings; Pillow provides GIF encoding. GIF palette generation uses a small sample sheet and regenerates frames from internally generated per-frame random values to keep memory use controlled for longer exports.
Window position settings are stored separately in the user profile (under %APPDATA%\RandomPixelGenerator on Windows); they do not need to be packaged with the EXE. The selected theme is saved separately in theme_preference.json in the same folder.
This package was prepared in a non-Windows environment. A native Windows
EXE has not been compiled or tested here.

Video rate-control note
------------------------
Random image video at pixel size 1×1 uses constrained constant-quality mode,
because independent full-resolution random pixels are difficult to compress
under a low fixed bitrate without losing contrast and detail. H.264 NVENC uses
VBR-CQ 12 with a VBV ceiling of 500 Mbit/s at all output resolutions. The
CPU libx264 path uses CRF 12 with the same VBV ceiling; CRF is
used instead of CQP because x264 ignores VBV when constant-QP mode is selected.
This reduces the previous multi-gigabit H.264 output while retaining a
quality-driven encoder mode. H.265 continues to use VBR-CQ/CRF 20 with its
a shared 500 Mbit/s maximum-rate ceiling. Pixel sizes 2×2 through
32×32, fractal snapshots and Fractal Animation Studio continue to use their
resolution-based fixed bitrate targets. Actual output bitrate may be below
the ceiling, depending on content complexity and the encoder.

GIF frame handling
------------------
GIF export preserves every requested frame, including consecutive identical
frames that can occur with very small output resolutions or large pixel blocks.
This keeps the selected 30 FPS frame count and exact total duration consistent
across all supported GIF resolution presets. The Fractal Animation Studio GIF
export builds a shared palette from representative moments in the zoom journey,
then renders and quantizes each final frame at the selected GIF resolution.

Theme startup compatibility
---------------------------
The ttkbootstrap Style engine is initialized with Style(theme=...), not
Style(master=...). ttkbootstrap 2.2.7 binds its process-wide Style singleton to
the existing Tk root window; passing master= is unsupported and causes startup
to fail. The GUI smoke test uses a strict Style stub to catch that regression.



GPU acceleration requirements
-----------------------------
- Install a current NVIDIA GeForce driver for the RTX 3070 Ti. The Windows driver provides the vendor OpenCL implementation; PyOpenCL alone is not an OpenCL device driver.
- PyOpenCL's Windows wheel uses the Khronos OpenCL ICD Loader. The NVIDIA driver registers the actual NVIDIA OpenCL device with Windows.
- The Renderer defaults to CPU. Choose Automatic to benchmark the selected fractal on CPU and GPU, or GPU to force OpenCL. The selected mode is remembered between launches. The same Renderer selection controls H.264 and H.265 video frame generation/rotation: Automatic tries OpenCL and falls back to CPU, GPU forces OpenCL, and CPU forces the CPU frame-generation/FFmpeg rotation path.
- Automatic mode caches a decision for each fractal family and exact selected image resolution, tied to the CPU, Numba version, GPU device, driver and PyOpenCL version.
- If no OpenCL GPU is available, Automatic mode uses the Numba CPU renderer for fractals and the CPU random-frame + FFmpeg rotation path for video exports. Explicit GPU mode displays a diagnostic instead of silently changing modes.
- GPU device compilation is performed by the installed driver on first use. The first GPU render may take extra time while its OpenCL program is compiled; subsequent renders reuse the program.
- GPU rendering uses FP64 to closely match the existing CPU fractal calculations. Small floating-point differences between CPU and GPU implementations can occur at a few escape-boundary pixels.
- To run a CPU/GPU comparison on the PC, run: `py -3 benchmark_cpu_gpu.py`. This script benchmarks all seven fractal families at 1920×1080 and 3840×2160 and writes CSV/JSON results.
- To check CPU/GPU image agreement on a PC with an OpenCL GPU, run: `py -3 test_opencl_fractal_backend.py`. The GPU-specific portion is skipped when no compatible OpenCL GPU is present.


OpenCL GPU validation
---------------------
1. Update/install the NVIDIA GeForce driver for the RTX 3070 Ti. PyOpenCL is a Python binding; the actual OpenCL implementation is supplied by the NVIDIA driver.
2. Rebuild the EXE with build_windows.bat. The build collects PyOpenCL's native extension, required DLLs, package data and metadata without recursively collecting unrelated test modules.
3. Run `py -3 diagnose_opencl.py` from the extracted source folder to list OpenCL platforms/devices and check FP64 support. The RTX 3070 Ti must appear as an OpenCL GPU with double-precision support.
4. Launch Pixel Generator (CPU is the default renderer) and choose GPU to force the RTX 3070 Ti or Automatic to benchmark CPU vs GPU. For fractals, Automatic benchmarks and caches the CPU/GPU choice; for video exports, Automatic uses OpenCL when available and falls back to CPU. The export completion dialog identifies the renderer and video encoder actually used.
5. Run `py -3 test_opencl_fractal_backend.py` to compare CPU/GPU image output on a PC with a compatible OpenCL GPU. Run `py -3 benchmark_cpu_gpu.py` for fractal timings at 1920 × 1080 and 3840 × 2160.
6. Run `py -3 benchmark_video_backends.py` to compare CPU vs OpenCL random-frame generation and rotation at 1920 × 1080. Use `--width`, `--height`, `--seconds` and `--fps` to test other video modes.

GPU benchmark note
-----------------
The development environment used to prepare this package has no compatible OpenCL GPU, so it cannot report RTX 3070 Ti timings. The included CPU/GPU benchmark scripts measure your actual hardware; no GPU speedup is assumed or hard-coded. The first OpenCL render includes driver kernel compilation, so the first export may take longer while the video kernels are compiled and cached for subsequent exports.

Fractal Workspace features
--------------------------
The Fractal Tools menu adds five creative-workflow upgrades:

- Fractal bookmarks: save a named fractal view and restore its fractal family, complex parameters, exact center/zoom, image dimensions, color depth, pixel-block size, applied screen effect and custom palette. Manage bookmarks to load or delete them.
- Undo/Redo navigation: mouse-wheel zoom, click-and-drag panning, Reset View and palette changes are tracked in a 100-step history. Ctrl+Z and Ctrl+Y navigate backward and forward through the current fractal session.
- Fractal Gallery: new fractal generations are automatically saved as PNG plus JSON metadata by default. Automatic saving can be toggled from Fractal Tools. The gallery keeps the newest 250 entries; users can load, delete or open the gallery folder. Pan/zoom redraws are not automatically duplicated as new gallery entries.
- Custom color palettes: create named gradients with 2–16 hexadecimal color stops, add/edit/remove stops using the color picker, save and apply palettes, or return to the built-in Random spectrum. Custom gradients are applied in both Numba CPU and OpenCL GPU rendering paths and are retained in bookmarks, gallery metadata and batch outputs.
- Batch fractal generation: generate 100 or 1,000 images, selecting a specific fractal family or randomizing across all seven. Each output is a PNG with a matching JSON file containing the fractal coordinates, family, palette and render settings. Batch jobs show progress and can be cancelled; optional gallery auto-save follows the gallery preference.
- Fractal Animation Studio: render an H.264/AVC or H.265/HEVC MP4 zoom journey from the current fractal view toward a selected target point. Choose a 1–60 second duration, 30/60/120 FPS, zoom factor, target X/Y position, 0–720° rotation and rotation direction. The fractal zoom and rotation happen together. It uses the selected CPU/GPU/Automatic rendering mode and preserves the current fractal family, complex parameters and custom palette, along with selected pixel doubling and the applied screen effect. MP4 output is limited to 4K (8,294,400 pixels per frame).
- Fractal Animation Studio also has an Export GIF action. Select one of the same 13 GIF output resolutions as the main GIF exporter (32×24 through 640×480), then choose 25 or 50 FPS with the graphical toggle switch immediately after the resolution menu. The animated GIF follows the studio's current fractal zoom, target, rotation, pixel size, palette and renderer; it supports 1–30 seconds. It uses a shared sampled palette and preserves the requested frame count, including duplicate frames.

Fractal Workspace data is stored under the per-user application directory:
%APPDATA%\RandomPixelGenerator\FractalWorkspace\
- bookmarks.json stores saved views.
- custom_palettes.json and active_palette.json store user gradients and the selected palette.
- Gallery\ contains auto-saved and manually retained PNG/JSON gallery entries.
- gallery_settings.json stores the gallery auto-save preference.

Workspace tools require no additional third-party dependencies beyond the application requirements. The animation studio and rotating-image export use the shared FFmpeg codec selection. The OpenCL video kernels are embedded in the Python source and are compiled by the installed graphics driver on first use. The regular Export Video button generates fresh random frames (using the selected color depth, pixel size and applied screen effect) when the current source is a random image. When the current source is a fractal, it rotates a snapshot of the current fractal preview. The selected random-number generator creates every source frame; when GPU or Automatic selects an available device and rotation is requested, OpenCL accelerates progressive batch rotation. With 0° rotation there is no GPU operation to perform, so the export reports the CPU path. CPU mode uses FFmpeg's threaded rotation filter. FFmpeg encodes either H.264/AVC or H.265/HEVC. NVIDIA h264_nvenc/hevc_nvenc is preferred when its runtime probe succeeds, falling back to CPU libx264/libx265 when unavailable. Its rotate filter uses positive angles for visually clockwise rotation (opposite Pillow), and the regression suite checks decoded frame orientation for both directions.

Regression tests
----------------
From the extracted source folder, run:

    py -3 test_video_rotation.py
    py -3 test_hevc_encoder.py
    py -3 test_video_codec_bitrate.py
    py -3 test_random_video_quality_mode.py
    py -3 test_quality_mode_encoder_probe.py
    py -3 test_ffmpeg_broken_pipe_diagnostics.py
    py -3 test_opencl_video_export.py
    py -3 test_fractal_workspace_features.py
    py -3 test_fractal_exploration.py
    py -3 test_opencl_fractal_backend.py
    py -3 test_gpu_full_render_pipeline.py
    py -3 test_numba_thread_optimization.py
    py -3 test_theme_gui_smoke.py

The OpenCL-specific hardware checks are skipped when no compatible OpenCL device is present. The OpenCL video-export tests use a mock renderer to verify GPU dispatch, frame batching, and CPU fallback without requiring an OpenCL device. The GUI smoke test requires a working Windows desktop session (or another Tk display server).



NVENC probe correction (November 2026)
--------------------------------------
The hardware-encoder capability test now uses a 256 × 256 input frame instead of
64 × 64. Some NVENC HEVC implementations reject 64 × 64 as below the minimum
supported dimensions and return "Frame dimensions are less than the minimum
supported value". That message refers to the tiny capability-test frame, not the
user's selected 1920 × 1080 output. The corrected probe prevents this false CPU
fallback while preserving the CPU libx265 fallback for genuinely unavailable
NVENC hardware or drivers.

H.264 / H.265 video encoding
----------------------------
- The Video codec selector offers H.264/AVC and H.265/HEVC. H.264/AVC is the default; H.265/HEVC remains available as an option.
- Fixed-bitrate exports use resolution-based targets: 200 Mbit/s at 1920×1080 and 300 Mbit/s at 3840×2160. Random Pixel CPU H.264 exports with 2×2–32×32 pixel doubling use 300 Mbit/s at all supported resolutions; the bitrate selector has been removed from both video dialogs.
- Random-image video at 1×1 uses Constant Quality Mode automatically; GPU H.264, H.265, and Fractal Generator exports retain their existing resolution-based bitrate profiles.
- H.264 probes h264_nvenc and falls back to CPU libx264. H.265 probes hevc_nvenc and falls back to CPU libx265. The two encoder capability results are cached independently.
- NVENC is selected only after FFmpeg successfully encodes an eight-frame 256 × 256 quality-mode probe. H.264 NVENC quality mode uses VBR-CQ 12 (`-b:v 0`) with a 500 Mbit/s ceiling at every resolution, intra-only GOP, no B-frames/AQ/lookahead. CPU H.264 uses CRF 12 with the matching VBV ceiling; CRF is required because x264 ignores VBV in CQP mode. H.265 NVENC quality mode uses VBR-CQ 20 with a 500 Mbit/s ceiling and a one-second VBV buffer; CPU H.265 uses CRF 20 with the matching VBV maximum and 50% initial fullness.
- The app searches for a system FFmpeg on PATH first, then the imageio-ffmpeg bundled executable. This permits a system build with NVIDIA NVENC support to be used when the bundled FFmpeg does not contain it.
- NVENC hardware encoding is independent of OpenCL frame generation and rotation. OpenCL prepares the frames; NVENC performs H.264/H.265 compression. If NVENC fails its runtime probe, the matching libx264/libx265 CPU encoder is selected.
- Normal exports use the resolution-based fixed bitrate target. Both H.264 and H.265 1×1 constrained-quality modes are capped at 500 Mbit/s at every resolution. The output can be lower than the ceiling depending on content and encoder rate control.
- If FFmpeg exits while frames are being streamed, the error dialog now includes the FFmpeg exit code and captured encoder diagnostic instead of only showing `[Errno 32] Broken pipe`.
- To obtain NVENC when the bundled imageio-ffmpeg build lacks it, install a current FFmpeg build with h264_nvenc and/or hevc_nvenc enabled and make sure its ffmpeg.exe is available on PATH. The app tests the requested codec before using it.


H.264 1x1 random-video consistency update
------------------------------------------
H.264 random-image exports in 1x1 Quality Mode now use intra-only encoding: each
source frame is encoded independently instead of using inter-frame prediction.
The NVENC VBR-CQ 12 path disables B-frames, lookahead, spatial AQ and temporal AQ
to avoid temporal/perceptual quantization changes on completely independent
random-noise frames. The libx264 CPU fallback uses CRF 12 with a resolution-based VBV ceiling,
one I-frame per source frame, no B-frames and AQ disabled. The H.265 Quality
Mode path is unchanged.
This intentionally favors consistent frame appearance over compression
efficiency; all-intra random-noise videos can be larger than inter-frame video.
The NVENC hardware path must still be confirmed on a PC with a supported NVIDIA
driver because this development environment has no accessible NVENC device.


H.264 1x1 frame-consistency update
---------------------------------
H.264 1x1 random-image Quality Mode now encodes each frame independently
(intra-only). NVENC uses VBR-CQ 12 with GOP length 0 (intra-only), no B-frames,
no lookahead, and spatial/temporal adaptive quantization disabled. The reason is
that every 1x1 random frame is a new independent noise pattern: inter-frame
prediction and adaptive temporal decisions are not useful and can create visible
frame-to-frame changes in contrast or brightness. The libx264 CPU fallback uses
CRF 12 with a VBV ceiling, one I-frame per source frame, no B-frames and AQ
disabled.

The H.264 NVENC Quality Mode probe encodes an eight-frame sample using the
exact production settings before choosing the hardware encoder. H.265 1×1
Quality Mode now uses all-intra VBR-CQ 20 with a 200 Mbit/s ceiling on NVENC,
and CRF 20 with matching VBV ceiling on the libx265 fallback. Both H.265
encoders disable B-frames and adaptive quantization. This replaces the previous
unbounded constant-QP 12 HEVC mode, which could create multi-gigabit 120 FPS
files. CPU integration tests decode a 120-frame H.265 1×1 export, verify that
every frame is an I-frame, and check luminance consistency. The development
environment does not provide an NVIDIA NVENC device, so the final hardware
path must still be confirmed on the target Windows PC.


H.265 1x1 size and playback update
----------------------------------
H.265/HEVC random-image exports at pixel size 1×1 now use intra-only encoding,
matching the H.264 frame-independence strategy. HEVC NVENC uses VBR-CQ 20 with
a 200 Mbit/s target/maximum, GOP length 0, B-frames disabled, lookahead disabled,
and spatial/temporal AQ disabled. The libx265 fallback uses CRF 20, one I-frame
per source frame, AQ/B-frames disabled, and an x265 VBV ceiling of 200 Mbit/s.
This replaces the previous unbounded constant-QP 12 HEVC path, which could
produce multi-gigabit 120 FPS files that are difficult for desktop players to
handle. H.264 1×1 settings and all other export modes are unchanged. The new
integration tests create a 120 FPS HEVC clip, verify every frame is an I-frame,
and check decoded luminance consistency. The actual hevc_nvenc hardware path
must be confirmed on a Windows machine with a working NVIDIA driver.


VIDEO EXPORT CANCELLATION
-------------------------
The main Export Video workflow and Fractal Animation Studio now include a
Cancel Export button while a video is being rendered/encoded. Cancelling stops
the active FFmpeg process, interrupts pending frame writes, releases process
handles, and removes the incomplete MP4. The normal export controls become
available again after cancellation completes. Closing the application during a
video export also requests cancellation.

The cancellation control covers random-image videos, rotating fractal
snapshots, Fractal Animation Studio MP4 zoom animations, and Fractal Animation
Studio GIF animations. It stops FFmpeg for video and interrupts frame rendering
for GIF, then removes the incomplete output file. It also works with CPU and
OpenCL fractal rendering. Standalone random-image GIF export and fractal batch
generation are unchanged.

Regression coverage: test_video_export_cancellation.py

Cancellation cleanup reliability update
---------------------------------------
Video cancellation now waits for FFmpeg to exit and close its process streams,
then retries deletion of the incomplete MP4 for up to 10 seconds. This handles
short-lived Windows file-sharing locks caused by process teardown, antivirus
scanning or thumbnail/indexing services. Read-only attributes are cleared
before deletion is attempted. The cancellation result now checks whether the
file is actually gone: if Windows continues to hold the file after all retries,
the application displays a warning with the exact path and reason instead of
incorrectly reporting that the MP4 was deleted. The same cleanup is used for
regular H.264/H.265 exports and Fractal Animation Studio exports.

Regression coverage includes transient Windows-style PermissionError locks,
persistent locks, real FFmpeg process termination and partial-MP4 removal.


Fractal Animation Studio GIF export update
------------------------------------------
Fractal Animation Studio now offers separate Export MP4 and Export GIF
actions. The GIF action has its own resolution dropdown populated from the
exact same GIF_RESOLUTION_OPTIONS list as the main Pixel Generator GIF
exporter: 32×24, 64×48, 96×64, 128×96, 160×128, 256×192, 320×200, 192×108,
384×216, 400×300, 512×384, 640×360 and 640×480. The selected size is used for
fractal rendering, not just post-export scaling.

GIF animation offers 25 or 50 FPS (GIF centisecond timing) and supports 1–30 seconds,
independent of the MP4 frame-rate selector. The same GIF frame-rate switch appears
immediately after the GIF resolution menu in the main window and Animation Studio.
The animation follows the current
fractal family, viewport, zoom factor, target X/Y, complex parameters, palette,
pixel size, the applied screen effect and rotation angle/direction. A representative
set of frames builds one shared 256-color palette for stable color mapping;
every requested frame is kept in the output, including duplicates.

The studio GIF export shares the existing Cancel Export control. Cancellation
interrupts frame generation and removes the incomplete GIF; normal video
cancellation still terminates FFmpeg and cleans up the partial MP4.

Regression coverage: test_fractal_animation_gif.py and
test_fractal_animation_gif_ui.py.

MOUSE-WHEEL PIXEL DOUBLING
--------------------------
In Render Pixel mode, move the pointer over the displayed image and use the
mouse wheel to adjust Pixel doubling: wheel up increases the setting by one
step, and wheel down decreases it by one step, bounded from 1x1 to 32x32.
On high-resolution Windows wheels, multiple reported notches are applied.
Scrolling outside the displayed image does not change the setting. During
generation or export, wheel adjustments are ignored. Fractal mode retains its
existing mouse-wheel zoom behavior. The same control supports Linux Button-4
(up) and Button-5 (down) wheel events.

In Render Pixel mode, left-click and drag the displayed image to pan it. The
image moves with the pointer; when released, newly exposed areas are filled
with fresh random pixels using the current color depth and palette. Dragging
moves by whole pixel-doubling blocks so the pixel grid remains aligned. A
short on-screen hint at the bottom of the preview describes the wheel,
left-drag and right-drag controls. Fractal mode retains its separate
viewport-based left-drag pan and mouse-wheel zoom behavior.

CURSOR-CENTERED IMAGE ROTATION
------------------------------
Hold the right mouse button over the generated image and move the pointer
horizontally. Every 10 horizontal screen pixels applies a 10-degree image
rotation: moving right rotates clockwise and moving left rotates
counterclockwise. The pivot is fixed at the cursor position where the drag
started. The image is transformed from its original source to avoid repeated
resampling. The selected screen-shape mask is applied after the transform and
therefore remains stationary. This manual canvas transform is included in the
current preview and PNG save; animated GIF/MP4 exports continue to use their
separate animation rotation controls.

Regression coverage: test_pixel_size_mousewheel.py, test_random_image_pan.py
and test_cursor_image_rotation.py

Palette Apply behavior fix (2026-11-28): Applying/saving a low-bit palette while in Fractal Generator now refreshes the active fractal view and stays in Fractal Generator. In Random Pixel Generator mode, it still refreshes the random image.

SCREEN EFFECTS (2026-11-28)
--------------------------
The former Bilinear filtering checkbox has been replaced by a Screen effect
selector and an Apply Effect button. Available effects are None, Gaussian Blur,
Soft Blur, Sharpen, Strong Sharpen, Posterize, Grayscale, Sepia, Invert, Edge
Detect, Emboss, High Contrast, Vignette and Vintage.

Applying an effect updates the active preview while preserving the original
source image for future pixel-size changes. The processed result is saved by
Save PNG. The same selected effect is applied to every frame in the main random
GIF and random video exporters, and to the Fractal Animation Studio GIF/MP4
renderers. For a rotating fractal snapshot video, the already-processed preview
is used as the source, so the effect remains visible throughout the rotation.
Effects are applied only after pressing Apply Effect; changing the dropdown by
itself does not alter the current image or exports.

Regression coverage: test_screen_effects.py

RANDOM GENERATOR (PCG64DXSM)
---------------------------
Pixel Generator now uses PCG64DXSM exclusively for random pixel images,
randomized fractal parameters, MP4 frames, GIF frames and other random
generation. Other PRNG implementations and the generator selector have been
removed. The main window displays the fixed generator name instead of a
selector.

User-facing seed controls remain disabled. Each new generation or export
obtains fresh internal entropy automatically. Legacy bookmark generator and
seed fields are ignored. PCG64DXSM is NumPy's 64-bit PCG-family BitGenerator.

OpenCL continues to accelerate supported rendering and rotation operations;
random numbers are produced consistently by PCG64DXSM on the CPU before GPU
processing where applicable.

Regression coverage: test_random_generators.py and test_opencl_video_export.py

Visual hierarchy / cosmetic refresh (2026-11-28)
------------------------------------------------
- Added titled sections for Image Generation & Appearance, Main Actions,
  Screen Effects, Randomness, Animation/Rotation/Export Settings, and Image Preview.
- Promoted Generate Random Image and Generate Random Fractal with primary
  accent styles; secondary PNG and video/GIF export actions use restrained
  styles.
- Improved outer spacing and padding to make control groups easier to scan.
- This update changes presentation only; existing controls and commands remain.

UI layout refinement (2026-11-28):
- Simplified the main action row to the two primary generation actions.
- Split generation settings and export buttons into separate rows.
- Screen Effects and Randomness panels now share a row.
- Animation/rotation/export settings are collapsed by default and can be shown
  with the dedicated toggle, leaving substantially more room for the preview.
- Preview area is positioned above the status line and expands to fill space.

Pixel-doubling performance update (2026-11-28)
- Optimized nearest-neighbour pixel doubling for RGB, RGBA, and grayscale images using Pillow's native affine sampling and integer nearest-neighbour enlargement.
- The new path preserves the exact previous pixel-block sampling pattern, including odd image dimensions and all supported block sizes from 2x2 through 32x32.
- Indexed-color images retain their palette-preserving path, and bilinear filtering is unchanged.
- Preview rendering now resizes directly from the processed image instead of cloning the full-resolution image before creating a small on-screen preview.
- Added benchmark_pixel_doubling.py for a local 4K benchmark and test_pixel_doubling_fast_path.py for pixel-exact regression coverage.

CPU H.264 4K120 quality adjustment (2026-11-28)
------------------------------------------------
- Diagnosed a quality-efficiency mismatch: the NVENC H.264 path uses the p5
  quality preset, while the CPU libx264 path previously used ultrafast for all
  resolutions and frame rates.
- CPU H.264 now selects the fast preset for 4K UHD (3840x2160) and larger
  exports at 120 FPS and above. This improves compression efficiency at the
  existing bitrate/QP settings; offline export may take longer, but output FPS
  and frame count are unchanged.
- Other resolutions and frame rates retain the existing ultrafast CPU preset.
- Added test_h264_4k120_cpu_quality.py for both fixed-bitrate and constrained-
  quality CPU H.264 paths.


Resolution-based MP4 bitrate profiles (2026-11-28)
-------------------------------------------------
- 1920x1080 exports use a 200 Mbit/s target.
- 3840x2160 exports use a 300 Mbit/s target.
- The general resolution targets are unchanged at 30, 60, and 120 FPS. Random Pixel CPU H.264 with 2×2–32×32 pixel doubling is the exception and uses 300 Mbit/s, including at 1080p.
- The general profiles apply to random-video, rotating-image, and Fractal Animation
  Studio MP4 exports for both H.264 and H.265, except for the Random Pixel CPU
  H.264 2×2–32×32 profile, which uses 300 Mbit/s.
- Random-video exports at 1x1 always use codec-specific constant-quality mode
  at every resolution, because full-resolution random noise is difficult to
  compress cleanly with fixed bitrate targets. Pixel-doubled exports (2x2 and
  above) continue using the resolution-based fixed bitrate profiles.
- H.265 and H.264 constant-quality modes both use a shared 500 Mbit/s VBV
  ceiling at every resolution. H.265 uses VBR-CQ/CRF 20 with a one-second
  VBV buffer; H.264 uses VBR-CQ/CRF 12.
- Other custom resolutions retain their requested/default bitrate.
- Added test_video_bitrate_profiles.py for profile and encoder-argument coverage.


Full-resolution 1x1 constant-quality export update (2026-11-28)
----------------------------------------------------------------
- Random-video exports now always use the existing codec-specific constant-
  quality mode whenever Pixel Doubling is set to 1x1, including at 1920x1080,
  3840x2160, and larger resolutions.
- This avoids forcing independently generated full-resolution pixels into the
  fixed 200/300 Mbit/s bitrate profiles, which can create visible artifacts.
- Pixel-doubled exports at 2x2 and above continue to use the fixed resolution
  profiles: 200 Mbit/s at 1080p and 300 Mbit/s at 4K.
- H.265 and H.264 quality-mode VBV ceilings are now both 500 Mbit/s at all
  supported resolutions. H.265 uses a one-second VBV buffer for tighter burst
  control; pixel-doubled exports retain the normal resolution-based profiles.
- Filenames and status text identify the selected codec's actual quality mode.
- Added coverage for CPU x264/x265 and NVIDIA NVENC argument generation.

H.264 1x1 constrained-quality bitrate ceiling update
----------------------------------------------------
H.264 1x1 exports no longer use unbounded VBR-CQ/CQP. NVENC uses VBR-CQ 12
with `-b:v 0` and a VBV maximum of 500 Mbit/s at every output resolution.
The CPU x264 path uses CRF 12 plus the same VBV maximum;
using CRF rather than CQP is important because x264 ignores VBV in constant-QP
mode. Both paths remain intra-only with B-frames and adaptive quantization
disabled. This is a quality-driven ceiling, not a promise that every export
will average the maximum bitrate.

H.264 1x1 bitrate ceiling update (2026-11-28)
------------------------------------------------
All 1x1 H.264 exports now use the same 500 Mbit/s constrained-quality VBV
maximum at every output resolution and frame rate, for both CPU x264 and
NVIDIA NVENC. Pixel-doubled exports keep their existing fixed-bitrate profiles.


H.265 1x1 bounded-quality bitrate update (2026-11-29)
------------------------------------------------------
- All 1x1 H.265 exports now use a shared 500 Mbit/s maximum-rate ceiling at
  every supported output resolution and frame rate.
- NVENC HEVC uses VBR-CQ 20 with -b:v 0, -maxrate 500000k and a one-second
  VBV buffer, so the ceiling is not also used as an average-bitrate target.
- CPU x265 uses CRF 20 with vbv-maxrate=500000, vbv-bufsize=500000 and
  vbv-init=0.5. Tiny-frame safety scaling remains enabled.
- Non-1x1 HEVC exports retain the normal resolution-based fixed-bitrate
  profiles; H.264 behavior is unchanged.
- Added/updated HEVC quality-mode tests across 1080p, 1440p, 4K, 8K, and
  30/60/120 FPS.


## H.264 1×1 4K/120 stability and bitrate refinement (2026-11-29)
- Raw RGB frame writes to FFmpeg now use a write-all loop. This is important for large 4K frames because an unbuffered pipe write can accept fewer bytes than requested; the previous code ignored the returned byte count and could shift rawvideo frame boundaries.
- H.264 1×1 CPU and NVENC paths no longer force every frame to be an I-frame. They use a 10-second GOP with scene-cut insertion disabled, reducing the large bitrate spikes caused by all-I encoding.
- CPU x264 retains CRF 12 and its 500 Mbit/s VBV maximum, with a two-second VBV buffer and variance AQ enabled to reduce quality pumping.
- At 3840×2160/120 FPS, NVENC VBR-CQ 12 uses a 450 Mbit/s average target and a 500 Mbit/s peak ceiling. Other H.264 1×1 resolutions retain CQ mode with the shared 500 Mbit/s maximum.
- Added regression tests for partial pipe writes, long-GOP encoder arguments, and exact 120-FPS frame counts.

H.264 4K/120 1x1 rate-control adjustment (2026-11-29)
Actual MediaInfo checks showed that 4K/120 H.264 exports averaged 545 Mbit/s on x264 and 1,008 Mbit/s on NVENC despite a 500 Mbit/s VBV declaration. The 4K/120 1x1 H.264 profile now uses explicit 500 Mbit/s CBR on both encoders, with a 500 Mbit VBV buffer and a 10-second GOP. x264 also disables MB-tree for this independent-random-frame workload and retains variance AQ. Other 1x1 resolutions retain their previous quality-driven paths; H.265 and pixel-doubled exports are unchanged.

Random Pixel CPU H.264 bitrate adjustment (2026-11-29)

Random Pixel video exports using 2x2 through 32x32 pixel doubling now use a
300 Mbit/s fixed target when encoded with the CPU libx264 encoder. This is a
targeted response to 1080p/120 FPS artifacting observed with 2x2 and 3x3
patterns. The 1x1 constant-quality profile, NVENC H.264, H.265, and all Fractal
Generator video exports keep their previous rate-control settings.


Current startup defaults (2026-11-29)
-------------------------------------
- Renderer: CPU (Numba). Automatic and GPU remain selectable. Legacy saved Automatic defaults from earlier versions migrate to CPU; an explicit Automatic selection in this version is remembered.
- Video codec: H.264/AVC. H.265/HEVC remains selectable.
- The Renderer and Video codec controls are grouped side by side in the main Generate & Export row.

CURRENT SCREEN EFFECTS MENU
---------------------------
The Screen effects dropdown retains ordinary image effects and only four
scanline effects from the former CRT/retro group: True Scanlines, True Scanlines 2x,
True Scanlines 1+2, and True Scanlines 2+3. The other CRT/retro choices have been
removed from the menu. All four effects use OpenCL 1.2 when available and matching
CPU fallbacks otherwise.


TRUE SCANLINES (2026-11-30)
---------------------------
Added True Scanlines to the Screen effects dropdown. Every even-numbered
output row (rows 2, 4, 6, ...) is set to zero brightness (black); odd-numbered
rows retain their original pixels. The effect uses an OpenCL 1.2 kernel when
a compatible GPU is available and the same exact behavior in the CPU fallback.
It uses the existing preview and supported image, GIF, and video export paths.


SCREEN EFFECTS MENU CLEANUP AND TRUE SCANLINES 2X (2026-11-30)
--------------------------------------------------------------
The Screen effects dropdown now retains the ordinary image effects plus only
True Scanlines, True Scanlines 2x, and True Scanlines 1+2 from the CRT/retro effect family. The
other CRT/retro choices have been removed from the menu. True Scanlines makes
every even-numbered output row black. True Scanlines 2x repeats a four-row
pattern: image, image, black, black. Both effects use OpenCL 1.2 when available
and matching CPU fallbacks otherwise, through the shared preview and supported
export paths.


CURRENT SCREEN EFFECTS AND TRUE SCANLINES 2X (2026-11-30)
---------------------------------------------------------
The Screen effects dropdown retains the ordinary image effects plus only
True Scanlines, True Scanlines 2x, and True Scanlines 1+2 from the former CRT/retro group. The other
CRT/retro choices have been removed from the menu. True Scanlines makes every
even-numbered output row black. True Scanlines 2x repeats a four-row pattern:
two original image rows followed by two pure-black rows. Both effects use
OpenCL 1.2 when available and matching CPU fallbacks otherwise, through the
shared preview and supported export paths.


True Scanlines 1+2 (2026-11-30)
Added True Scanlines 1+2 to the Screen effects dropdown. It preserves every
first row at the original image brightness, sets the following two rows to
pure black, and repeats this three-row pattern. OpenCL 1.2 and CPU fallback
implementations are used for previews and supported exports.


True Scanlines 1+2 (2026-11-30)
Added True Scanlines 1+2 to the Screen effects dropdown. It preserves every
first row at the original image brightness, sets the following two rows to
pure black, and repeats this three-row pattern. OpenCL 1.2 and CPU fallback
implementations are used for previews and supported exports.


TRUE SCANLINES 2+3 (2026-11-30)
-------------------------------
Added True Scanlines 2+3 to the existing Screen effects dropdown. The pattern
repeats every five rows: preserve rows 1 and 2 at their original brightness,
then set rows 3, 4, and 5 to pure black. The effect uses a dedicated OpenCL 1.2
kernel when a compatible GPU is available and matching CPU fallback behavior
for previews and supported exports.

Selectable GIF frame rates (2026-11-30)
--------------------------------------
The former fixed 30-FPS GIF rate has been replaced with a shared 25-FPS / 50-FPS
switch, defaulting to 25 FPS. The switch appears immediately after the GIF
resolution menu in the main window and Fractal Animation Studio. Both UI
switches share one value, and both Random Pixel GIF and fractal animation GIF
exports use the selected rate. MP4 frame-rate controls are unchanged.

25 FPS produces 25 frames per second with exact 40 ms delays. 50 FPS produces
50 frames per second with exact 20 ms delays. Both are exact multiples of GIF's
10 ms centisecond timebase, so exports preserve their selected whole-second
duration. The 30-second maximum therefore produces up to 1,500 frames at 50 FPS.

Animation & Export Settings: expand "Show Animation & Export Settings" to access Renderer and Video codec, video/GIF duration and frame rate, GIF resolution, and image rotation controls.


SCREEN SHAPE (2026-11-30)
-------------------------
Added a Screen Shape dropdown with Default, Circle, Ellipse, Star, Kite, Triangle,
Square, Hexagon, Pentagon, Octagon, Rhombus, Trapezium, Rectangle, Parallelogram,
Semi-circle, Heart and Crescent. Default preserves the full rectangular image.
Non-default shapes mask pixels outside their antialiased silhouette to black.
The selected shape applies to Random Pixel and Fractal Generator previews, PNG
saves, random GIF/MP4 exports, and Fractal Animation Studio GIF/MP4 exports.
Rotating MP4 exports rotate the masked image and silhouette together. CPU masking
uses a parallel Numba integer kernel instead of allocating multiple full-frame
float arrays; OpenCL video rotation applies the cached shape mask in the same GPU
kernel that rotates the image, avoiding a separate GPU/CPU round trip.

### Fractal Animation Studio zoom

- The Zoom factor selector includes **0**, meaning no zoom: the current fractal viewport stays fixed for the animation. Rotation and all other animation settings continue to work. Existing positive zoom choices keep their prior behavior.


Random pixel height option (2026-12-03)
--------------------------------------
- Added an independent Pixel height (1–4) switch alongside Pixel width (1–4).
- Random vertical runs use sizes of 1, 2, 3 or 4 sampled pixels and preserve the selected pixel-doubling scale.
- Width and height modes can be enabled independently or together.
- The preview, PNG, animated GIF and MP4 paths use the same setting.
- CPU processing uses a parallel Numba kernel; OpenCL has matching single-image and batched video expansion kernels.
- Fractal rendering is unchanged.
- Regression coverage: test_random_pixel_height.py, test_opencl_image_processing.py and test_opencl_video_export.py.


Random pixel width/height probability controls (2026-12-03)
---------------------------------------------------------
- Added a Pixel probabilities dialog with four adjustable percentages for Pixel width and four separate percentages for Pixel height.
- Each group represents the chance of selecting 1, 2, 3 or 4 pixels, respectively.
- Editing one percentage keeps that value and proportionally redistributes the other three, always maintaining an exact 100% total for that dimension.
- Width and height distributions are fully independent; the defaults are 25% for each of the four lengths.
- Added Reset to 25% each and persistent per-user settings.
- CPU/Numba and OpenCL preview and export paths use weighted sampling for Random Pixel output, including PNG, GIF and MP4.
- Regression coverage: test_pixel_length_probabilities.py, test_random_pixel_width.py, test_random_pixel_height.py and test_opencl_image_processing.py.

V1.7.3 vertical workspace sizing (2026-12-04): Main window startup height used 92% of the monitor usable work area, excluding taskbar/window decorations and preserving safe margins. The initial height is independent of selected output resolution and remains stable when output presets change. Small displays are clamped to the available work area.


V1.7.4 monitor workspace sizing (2026-12-04): Main window startup width and height now target 95% of the monitor's usable work area. Taskbar/window-decoration allowances and safe edge margins are removed before applying the ratio. The window remains centered, is clamped to smaller displays, and retains the same dimensions when output image resolution changes.

V1.7.5 aspect-aware preview workspace: Main window keeps its 95% monitor-height workspace and calculates horizontal width from the live preview height and selected image aspect ratio. The measurement includes the left navigation rail, right inspector, shell padding, and panel gaps. The window is clamped to the monitor work area; same-aspect resolutions use the same width, and output/export dimensions are unchanged.


Workspace navigation update (V1.7.8): The left Pixel Generator and Fractal Generator buttons now only switch workspaces and restore each mode's saved settings. They preserve the existing preview and never generate content. Use the central Generate Pixels or Generate Fractal button to create new content.


Workspace navigation correction (V1.7.9): The left navigation rail now sizes itself from the actual button label font widths to avoid clipped text. Pixel Generator and Fractal Generator now switch the visible workspace controls and show only that workspace's Generate action. Switching workspaces preserves the current preview and does not generate new content.

Workspace switching during active operations (V1.7.10): Pixel Generator and Fractal Generator navigation remains usable while rendering or exporting. Switching immediately updates the workspace view, but does not cancel, replace, or start content generation. Because the render pipeline uses shared grayscale and color-depth globals, the selected workspace's independent settings are applied after the running operation completes. The latest selected workspace wins if navigation is used repeatedly while busy.

Independent workspace render previews (V1.7.11): Random Pixel and Fractal keep separate in-memory render states. Switching workspaces restores that generator's own last rendered image, metadata, and Fractal exploration state. If a render completes after navigating away, it is saved to the originating workspace and does not replace the currently displayed workspace's preview. Switching workspaces remains navigation-only and never starts a render.
