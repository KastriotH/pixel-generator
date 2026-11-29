
Startup fix (2026-11-28): Removed unsupported `bootstyle` options from standard `ttk.Button` widgets in the visual-hierarchy layout and replaced them with compatible ttk style names (`primary.TButton`, `success.TButton`, `secondary.TButton`, and `info.TButton`). This fixes the `unknown option "-bootstyle"` startup exception.

### Control placement refinement (2026-11-28)
- Main settings now read from left to right as Resolution, Color depth, then Pixel doubling.
- Save PNG, Export Video, Export GIF, Fractal Type, Reset View, and Renderer are arranged immediately to the right of Generate Random Fractal in the main action row.
- Screen Effects and Randomness remain grouped below the action row; generation and export behavior is unchanged.

### Screen effects and CRT shaders

The main window includes a visible **Screen effects** dropdown in its own control row, immediately after the Renderer and Video codec selectors. Choose an effect and select **Apply Effect** to use it in the preview and supported exports. Available CRT/retro options include CRT Scanlines, Fine Scanlines, Heavy Scanlines, Soft Scanlines, Dense Scanlines, Interlaced Scanlines, RGB Scanlines, Bright Scanlines, CRT TV, CRT Monitor, Retro TV, Aperture Grille, Shadow Mask, Phosphor Glow, and VHS / Analog TV. CRT effects use OpenCL when available and fall back to CPU processing when it is not.

## Cosmetic layout update (2026-11-28)
- Moved Screen Effects to the right of Pixel Doubling in the image-settings row.
- Moved Random Generator to the right of Renderer in the Generate & Export row.
- Generation, rendering, and export behavior remains unchanged.

## Export controls cleanup (2026-11-28)
- Removed the bitrate explanation text displayed beside the Video Codec selector to reduce visual clutter.
- Video codec selection and all bitrate/quality behavior are unchanged.


## Export control repositioning (2026-11-28)
- Moved Video Codec into the main Generate & Export action row, immediately to the right of Random Generator.
- Moved Image Rotation and Rotation Direction onto the GIF Resolution row, immediately to its right, in that order.
- Kept the bitrate explanation text removed; codec and rotation behavior are unchanged.

## CPU video encoding selection fix (2026-11-28)

Selecting **CPU** in the Renderer control now also forces software video encoding
for MP4 exports. The application selects FFmpeg's `libx264` or `libx265` encoder
and skips NVENC probing, so the RTX GPU is not used for video encoding in this
mode. This behavior applies to random-video exports, rotating-image exports,
and Fractal Animation Studio MP4 exports. **Automatic** mode retains the prior
behavior of preferring a working NVIDIA NVENC encoder and falling back to the
CPU software encoder when needed.

## Pixel-doubling performance update (2026-11-28)
- Optimized nearest-neighbour pixel doubling for RGB, RGBA, and grayscale images using Pillow's native affine sampling and integer nearest-neighbour enlargement.
- The new path preserves the exact previous pixel-block sampling pattern, including odd image dimensions and all supported block sizes from 2×2 through 32×32.
- Indexed-color images retain their palette-preserving path, and bilinear filtering is unchanged.
- Preview rendering now resizes directly from the processed image instead of cloning the full-resolution image before creating a small on-screen preview.
- Added `benchmark_pixel_doubling.py` for a local 4K benchmark and `test_pixel_doubling_fast_path.py` for pixel-exact regression coverage.


## Resolution-based MP4 bitrate profiles (2026-11-28)
- Normal 1920×1080 exports use a 200 Mbit/s target; the exception is Random Pixel CPU H.264 with 2×2–32×32 pixel doubling, which uses 300 Mbit/s.
- 3840×2160 exports use a 300 Mbit/s target.
- The general targets apply at 30, 60, and 120 FPS across CPU software encoding and NVIDIA NVENC. Random Pixel CPU H.264 with 2×2–32×32 pixel doubling uses 300 Mbit/s, including at 1080p.
- The general profiles apply to random-video, rotating-image, and Fractal Animation Studio MP4 exports for both H.264 and H.265, except for Random Pixel CPU H.264 with 2×2–32×32 pixel doubling, which uses 300 Mbit/s.
- Random-video exports at 1×1 always use codec-specific constant-quality mode at every resolution, because full-resolution random noise is difficult to compress cleanly with fixed bitrate targets. Pixel-doubled exports (2×2 and above) continue using the resolution-based fixed bitrate profiles.
- Other custom resolutions retain their requested/default bitrate.
- Added test_video_bitrate_profiles.py to cover profile selection and CPU/GPU encoder arguments.
- For 1×1 H.265 quality mode, CPU x265 and NVENC HEVC share a 500 Mbit/s maximum-bitrate ceiling at every supported resolution, with a one-second VBV buffer.

H.264 1x1 bitrate ceiling update (2026-11-28): all 1x1 H.264 exports now use a shared 500 Mbit/s constrained-quality ceiling for both CPU x264 and NVIDIA NVENC, regardless of output resolution or frame rate. Pixel-doubled exports retain the existing resolution-based fixed-bitrate profiles.


## H.264 1×1 VBV buffer refinement (2026-11-29)
- H.264 1×1 CPU x264 and NVIDIA NVENC exports retain the 500 Mbit/s maximum-rate setting at every supported resolution and frame rate.
- Reduced the H.264 VBV buffer from 1,000 Mbit to 500 Mbit (one second at the configured maximum rate). The former 1,000 Mbit value was buffer capacity, not a 1,000 Mbit/s bitrate target, but it allowed larger short-term bursts.
- CPU x264 now initializes its VBV buffer at 50% fullness (`vbv-init=0.5`) to reduce startup bursts on short, high-entropy clips.
- H.265/HEVC, 2×2-and-higher fixed-bitrate profiles, and non-1×1 export behavior are unchanged.


## H.264 1×1 4K/120 stability and bitrate refinement (2026-11-29)
- Raw RGB frame writes to FFmpeg now use a write-all loop. This is important for large 4K frames because an unbuffered pipe write can accept fewer bytes than requested; the previous code ignored the returned byte count and could shift rawvideo frame boundaries.
- H.264 1×1 CPU and NVENC paths no longer force every frame to be an I-frame. They use a 10-second GOP with scene-cut insertion disabled, reducing the large bitrate spikes caused by all-I encoding.
- CPU x264 retains CRF 12 and its 500 Mbit/s VBV maximum, with a two-second VBV buffer and variance AQ enabled to reduce quality pumping.
- At 3840×2160/120 FPS, NVENC VBR-CQ 12 uses a 450 Mbit/s average target and a 500 Mbit/s peak ceiling. Other H.264 1×1 resolutions retain CQ mode with the shared 500 Mbit/s maximum.
- Added regression tests for partial pipe writes, long-GOP encoder arguments, and exact 120-FPS frame counts.

H.264 4K/120 1x1 rate-control adjustment (2026-11-29)
Actual MediaInfo checks showed that 4K/120 H.264 exports averaged 545 Mbit/s on x264 and 1,008 Mbit/s on NVENC despite a 500 Mbit/s VBV declaration. The 4K/120 1x1 H.264 profile now uses explicit 500 Mbit/s CBR on both encoders, with a 500 Mbit VBV buffer and a 10-second GOP. x264 also disables MB-tree for this independent-random-frame workload and retains variance AQ. Other 1x1 resolutions retain their previous quality-driven paths; H.265 and pixel-doubled exports are unchanged.

Random 1x1 video resolution safety limit (2026-11-29)
- Random Pixel Generator video exports using 1x1 pixel doubling are limited to 1920x1080 because fully independent random frames at higher resolutions can overwhelm encoders and cause unreliable playback in media players.
- The Export Video button is disabled when this limit applies and an on-screen explanation is shown. The export method also enforces the same guard.
- This restriction is limited to Random Pixel Generator video exports. High-resolution random image generation and PNG exports remain available, and Fractal Generator video exports are not restricted.


### Random Pixel CPU H.264 bitrate adjustment (2026-11-29)

Random Pixel video exports using 2x2 through 32x32 pixel doubling now use a
300 Mbit/s fixed target when encoded with the CPU libx264 encoder. This is a
targeted response to 1080p/120 FPS artifacting observed with 2x2 and 3x3
patterns. The 1x1 constant-quality profile, NVENC H.264, H.265, and all Fractal
Generator video exports keep their previous rate-control settings.

## Fractal workspace export and menu cleanup (2026-11-29)
- Disabled the main **Export Video** action while the active workspace is Fractal Render. That action would otherwise encode a repeated static fractal snapshot rather than an animation.
- Added an on-screen explanation directing users to **Fractal Tools → Fractal Animation Studio** for animated fractal video exports.
- Added the same guard inside the standard export handler, so calling it directly cannot bypass the UI restriction.
- Removed **Batch Generate 100 / 1,000 Fractals...** from the Fractal Tools menu. Other fractal tools and Fractal Animation Studio remain available.
- Random Pixel video-export behavior and all Fractal Animation Studio exports are unchanged.


## Random number generation

The application uses PCG64DXSM exclusively. The random-generator selector and alternative PRNG implementations have been removed. Seeds are generated internally; there are no user-facing seed controls.

## Startup defaults and control grouping (2026-11-29)
- The default renderer is now **CPU**. Automatic and GPU modes remain available. Older saved Automatic defaults migrate to CPU, while explicit Automatic selections made after this update continue to be remembered.
- The default video codec is now **H.264**. H.265/HEVC remains available in the codec selector.
- Renderer and Video codec are grouped side by side in a compact control group in the main Generate & Export row.
- No rendering algorithms, encoder profiles, or export behavior were otherwise changed.

## CRT and retro display shaders
The Screen Shader dropdown now includes CRT Scanlines, CRT TV, CRT Monitor,
Retro TV, Aperture Grille, Shadow Mask, Phosphor Glow, and VHS / Analog TV,
alongside the existing screen effects. Select a shader and press **Apply Effect**
to refresh the preview and include it in supported exports. The Shader selector
is positioned immediately to the right of the Video codec control.

The fifteen CRT/retro shader effects are processed by dedicated OpenCL 1.2 kernels
on the available OpenCL GPU, even when the main image Renderer is set to CPU.
Video and GIF shader work is submitted in small frame batches to reduce dispatch
overhead. If PyOpenCL, a compatible OpenCL device, or kernel compilation is
unavailable, the application automatically uses the existing NumPy/Pillow CPU
implementation. Non-CRT effects retain their existing CPU implementations.
The active preview status reports whether a CRT shader used OpenCL GPU processing
or the CPU fallback.

## Additional scanline styles (2026-11-29)
- Added Fine, Heavy, Soft, Dense, Interlaced, RGB, and Bright Scanlines as separate Screen effects.
- All seven new variants are registered as CRT/OpenCL effects and use dedicated branches in the OpenCL 1.2 kernel.
- Matching CPU fallback implementations are retained for systems without a usable OpenCL device.
- Effects remain available to supported PNG, GIF, and video export pipelines through the existing Screen effects selection.
