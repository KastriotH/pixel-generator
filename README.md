# RPG Studio V1.8.21

## V1.8.21 – Equal X/Y/Z rotation slider dimensions (2026-12-05)

- Fixed the Y-axis rotation slider appearing taller/thicker than the X- and Z-axis sliders. The direction-combobox styling no longer changes the Y slider's Tk thickness.
- All three axis sliders now retain the same shared construction settings and dimensions, with a −360° to +360° range and a 0° default.

## V1.8.20 – Fix signed rotation validation during video export (2026-12-05)

- Fixed the 3D video Export button validation, which still incorrectly required all three axis values to be between 0° and 720° after the sliders were changed.
- X, Y and Z rotation values are now each accepted from −360° through +360°, matching the slider ranges and renderer validation.
- Added a regression test to prevent the export-button validation from reverting to the old unsigned range.

## V1.8.19 – Signed, uniform 3D rotation controls (2026-12-05)

- Set the independent X-, Y- and Z-axis rotation sliders to a shared range of −360° to +360°, with all three controls using identical dimensions and a 0° default.
- Negative angles are supported by the 3D video exporter and saved 3D workspace preferences.

## V1.8.18 – Independent 3D video rotation axes (2026-12-05)

- Added separate X-, Y- and Z-axis rotation sliders to the 3D Pixel Generation video-export settings. Each slider ranges from 0° to 720° and defaults to 0°.
- X and Z rotation values are saved independently in the 3D workspace preferences; the existing Y slider retains its independent 3D value and continues to serve as the image-rotation slider in Pixel and Fractal video settings.
- The shared Clockwise/Counterclockwise setting controls the direction of all selected 3D axes.
- Each generated video frame applies the requested world-axis rotations in a fixed X → Y → Z order while continuing to create a fresh random voxel scene for every frame.
- The exporter samples the combined three-axis path to calculate a conservative zoom ceiling, preventing clipping as multiple axes rotate together.
- Regression coverage verifies separate slider values, preference validation/persistence, GUI workspace visibility, and combined per-frame orientation matrices.

# RPG Studio V1.8.17

## V1.8.17 – Fresh random 3D scene per video frame (2026-12-05)

- 3D MP4 export now generates a completely new random voxel arrangement and new voxel colors for every output frame. At 30/60/120 FPS, the encoded clip contains exactly 30/60/120 newly generated scenes per second of playback.
- The selected invisible object boundary, voxel shape, voxel size, color depth, grayscale mode and custom 1/2/4-bit palette are preserved across the clip; voxel positions and colors are regenerated for every frame.
- The current camera orientation, zoom and pan are preserved. Optional Y-axis video rotation remains available as an additional effect, but its default is now 0°.
- Existing saved implicit 360° defaults are migrated to 0°; intentionally selected rotation values are retained with a preference-version marker.
- The exporter streams one freshly generated and rendered frame at a time to FFmpeg. Output duration and frame count remain exact; rendering can take longer than real time for very large voxel budgets.


## V1.8.16 – 3D frame-by-frame video animation (2026-12-05)

- 3D MP4 exports render a new voxel scene frame at every output frame.
- This initial release defaulted 3D video rotation to 360°; V1.8.17 changes the default to 0° because videos now animate through fresh random scenes per frame.
- The 3D rotation value is remembered independently from Random Pixel and Fractal video rotation settings.
- Frame angles use a half-open interval so the final frame does not duplicate the first frame in a seamless full-turn loop.
- The export produces exactly duration × FPS frames and streams them individually to FFmpeg.


## V1.8.15 – 3D voxel MP4 video export (2026-12-05)

- Added the existing MP4 video export action to the 3D Pixel Generation workspace.
- Reuses shared H.264/H.265 codec, duration, frame rate, bitrate, CPU/NVENC encoder selection, progress reporting and cancellation.
- Renders the current 3D scene and saved camera view frame-by-frame, rotating the object around its world Y axis using the existing rotation amount and direction controls.
- Applies the selected 3D screen effect and screen shape to every frame; transparent voxels are composited over black for MP4 compatibility.
- Uses the existing numbered `random 3d pixel-N.mp4` filename sequence. GIF export remains hidden in 3D.


## V1.8.14 – 3D low-bit palette workspace routing (2026-12-05)
- Low-bit palette edits in 3D now recolor the current voxel scene in place.
- Applying or resetting a palette no longer falls through to Random Pixel generation.
- The active 3D workspace and preview remain selected after palette application.
- Palette editor instructions now explicitly include 3D voxel generation.


## V1.8.13 – Fast interactive 3D viewport preview (2026-12-05)

- Rotation and pan now use a lightweight interactive render: a deterministic 40,000-voxel sample at 50% output resolution, using the CPU path to avoid per-frame OpenCL buffer setup and transfers.
- The low-resolution preview is processed at its native preview size and enlarged with nearest-neighbor sampling for display. This keeps screen effects, alpha and the canvas dimensions consistent while reducing the amount of work per mouse event.
- On mouse release, RPG Studio immediately renders the complete voxel scene at the selected output resolution and selected projection backend. Final PNG saving, full scene data, voxel count and geometry are never reduced by the interactive preview.
- Full-quality render and preview use the same zoom calculation, object boundary, pan and orientation. The temporary preview does not modify or discard the original scene arrays.
- Regression coverage verifies deterministic sampling, reduced preview dimensions, transparent pixels, zoom equivalence, final full-size rendering and preservation of the original scene.

## V1.8.12 – Full-frame 3D zoom and adaptive voxel density (2026-12-05)

- The invisible Sphere/Cube/Pyramid boundary remains 150% of the smaller output dimension.
- The rotation-aware zoom ceiling now allows the projected voxel object and its voxel footprint to use up to 100% of the output's limiting dimension, instead of the previous 80% limit. Width and height are clamped independently, so rotated cubes and pyramids remain inside the output frame.
- Existing saved zoom values are scaled once by 1.25 to preserve their relative zoom under the new full-frame ceiling, then clamped to the boundary-safe maximum.
- The voxel-count budget now scales with the square root of output pixel area (linear resolution) and inversely with voxel size. It uses 300,000 voxels as the reference budget for 1920×1080 at 1×1×1, scales up for larger output resolutions without quadrupling CPU work at 4K, scales down for larger voxels, and has a hard absolute ceiling of 1,200,000 voxels.
- The 50% maximum interior-lattice occupancy rule remains in force and is always applied in addition to the adaptive render budget.

## V1.8.11 – 150% 3D object boundary (2026-12-05)

- Increased the invisible Sphere/Cube/Pyramid boundary from 125% to 150% of the smaller output dimension.
- The rotation-aware zoom ceiling now allows the projected object and voxel footprint to use up to 100% of the output's limiting dimension; saved zoom preferences are clamped to the boundary-safe maximum.

## V1.8.10 – Black-background 3D PNG export (2026-12-05)
The 3D workspace's live preview remains transparent over the application's dark canvas, but **Save PNG** now composites the voxel image onto an opaque pure-black background. Semi-transparent voxel edges are correctly blended against black, avoiding white/gray viewer backgrounds and light halos. Pixel and Fractal PNG export behavior is unchanged.


## V1.8.9 – Faster Sphere Voxel Rotation (2026-12-05)
Sphere-shaped voxels now use a Numba-compiled rasterizer for every voxel size. The compiled path draws sub-pixel coverage points, shaded circular bodies, dark rims and upper-left highlights directly into the RGBA framebuffer in painter order. This replaces multiple Pillow ellipse calls per sphere during each drag frame. The existing Pillow implementation remains the automatic fallback when Numba is not installed or fails to initialize.

Warmed development benchmark at 640×480: 80,000 size-1 Sphere voxels rendered in a 9.06 ms median (previous Pillow path: 191.24 ms); 20,000 size-4 Sphere voxels rendered in 2.98 ms (previous: 93.42 ms); 5,000 size-16 Sphere voxels rendered in 1.79 ms (previous: 23.17 ms). With the compiled paths enabled, Sphere and Cube render times are now in a similar range in these test scenes. These are development-environment CPU measurements, not RTX 3070 Ti results.


## Sphere voxel rendering and size-1 visibility

At the smallest voxel size, perspective projection reduces a sphere voxel to less than one output pixel. The compiled renderer preserves the one-pixel coverage rule for these sub-pixel spheres. All larger Sphere voxels use the same compiled rasterizer for the shaded circular body, dark outline and upper-left highlight, with painter ordering and a transparent RGBA background. The original Pillow renderer remains the fallback when Numba is unavailable or fails to compile.

# RPG Studio — Professional Dark Studio (V1.8.7)

## V1.8.7 — 3D Appearance menu

The 3D Pixel Generation workspace now exposes the shared **Appearance** card in its scrollable settings inspector. Screen effects and screen shapes have independent 3D workspace selections, are saved separately from Pixel and Fractal preferences, and update the existing voxel preview without regenerating voxel positions. RGB effects leave the voxel alpha channel intact; screen-shape masks multiply into that alpha so transparent PNG backgrounds remain transparent. The inspector scrolls vertically when its content exceeds the available monitor height.

## V1.8.6 — 3D Appearance controls

The 3D Pixel Generation workspace now includes the Appearance card with its own saved Screen effect and Screen shape selections. Effects are applied to voxel RGB while retaining the renderer alpha channel; screen silhouettes multiply into existing alpha so transparent PNG output remains transparent. 3D appearance choices are independent of Pixel and Fractal appearance selections and are persisted in the 3D workspace preferences.


## V1.8.6 — Larger 3D boundary, stable world-axis rotation, faster Cube voxels

The invisible Sphere/Cube/Pyramid boundary now occupies **150% of the smaller output dimension**. The rotation-aware zoom ceiling allows the projected object and voxel footprint to use up to 100% of the limiting output dimension.

3D right-drag rotation now waits for a 20-pixel direction sample and locks the selected axis until release. Horizontal movement rotates around fixed world Y, vertical movement around fixed world X, and diagonal movement around fixed world Z. Rotation deltas are pre-multiplied as world-space matrices, so an earlier X/Y/Z rotation cannot change the meaning of the next axis. The 3×3 orientation is retained across workspace switches and application restarts; Euler values remain as compatibility metadata.

Cube voxels now use two Numba-compiled rasterizers: a solid-square sprite renderer for small voxels and a three-face scanline renderer for larger voxels. Both compile on the background worker. In a warmed 1920×1080 benchmark, 20,000 size-4 cube voxels rendered in a 3.19 ms median (previous Pillow path: 53.26 ms); 80,000 size-1 cube voxels rendered in 12.93 ms (previous Pillow path: 203.51 ms). These are development-environment measurements, not a benchmark of the user's RTX 3070 Ti. Sphere voxels now use a Numba-compiled shaded-disc rasterizer. It retains sub-pixel point coverage, depth ordering, a dark outline and an upper-left highlight while removing per-voxel Pillow ellipse calls from the interactive rotation hot path.

Interactive pan and rotation no longer write the JSON preferences file on every motion event; each gesture is persisted once when the mouse is released. OpenCL point projection remains available when a compatible device is detected, while voxel rasterization uses the Numba CPU paths with Pillow fallback.

## V1.8.2 — 3D Pixel Generation workspace

RPG Studio now includes a third workspace, **3D Pixel Generation**, alongside Random Pixel and Fractal. It creates a transparent RGBA image containing randomly colored voxels inside an invisible Sphere, Cube, or Pyramid boundary. The boundary occupies 150% of the smaller output dimension. Voxels can be Cube- or Sphere-shaped and use equal X/Y/Z dimensions from 1×1×1 through 32×32×32. Occupancy is limited to at most 50% of the available interior lattice cells; a size-scaled voxel-count cap bounds memory and rendering time.

The 3D workspace has independent 24-bit default color depth and Grayscale preference. Color-depth and grayscale changes recolor the existing voxel positions instead of regenerating the geometry. Changing the invisible boundary or voxel size after a scene exists rebuilds the 3D preview immediately; changing Cube/Sphere voxel shape immediately rerenders the same voxel positions with the selected primitive. Left-drag pans only; right-drag rotates (horizontal motion for Y, vertical for X, diagonal for Z; minor hand jitter is filtered), and the mouse wheel zooms with a rotation-aware ceiling that keeps the projected object within 100% of both output dimensions. The 3D preview and scene/view settings are retained independently when switching to Pixel or Fractal. Transparent PNG export is supported; the existing video and GIF controls are intentionally hidden in this workspace.

OpenCL is used for parallel 3D point projection when a compatible device is available. All cube-shaped voxels use Numba-compiled CPU rasterizers (a sprite rasterizer for small voxels and a scanline face rasterizer for larger voxels); sphere-shaped voxels use a Numba-compiled shaded-disc rasterizer with a Pillow fallback when Numba is unavailable. Automatic mode falls back to NumPy CPU projection if OpenCL is unavailable or fails; CPU-only mode remains supported. The OpenCL execution path was not hardware-tested in this build environment because no compatible OpenCL device was available.

## V1.7.12 — Consistent preview size between workspaces

- Pixel and Fractal now reserve the same one-line interaction-help footer space. Switching modes no longer hides the footer, changes the central canvas height, or triggers a different aspect-aware window width.
- The footer text changes to match the selected workspace: Pixel explains pixel doubling and image interactions; Fractal explains zoom, pan, and rotation.
- The shared preview canvas and main window retain the same geometry when switching between Pixel and Fractal. Both workspaces continue to restore their own cached render.
- Added GUI regression checks for equal root-window size, canvas size, and displayed preview bounds across repeated switches using same-aspect cached images.


### Independent grayscale and pixel-doubling preferences (2026-12-04)

Random Pixel Generator and Fractal Generator now retain separate **Grayscale** and **Pixel doubling** selections. A change made in one workspace does not affect the other. Each mode restores its own last-used grayscale toggle and 1×1–32×32 pixel-doubling value when switching generators, and both sets of values persist across application restarts in the per-user `workspace_visual_preferences.json` file. Fractal bookmark restoration activates Fractal’s saved visual preferences before restoring the bookmark’s pixel-doubling value.


### Independent color depth preferences by workspace (2026-12-04)

Random Pixel Generator and Fractal Generator now maintain separate color-depth selections. A fresh profile starts Random Pixel at 1-bit and Fractal at 24-bit. Each workspace remembers its most recently selected depth independently, including across application restarts. Switching workspaces changes the selector before rendering, so the chosen mode always receives its own saved depth. Fractal bookmarks restore their saved depth and update the Fractal workspace preference.

The main window has been redesigned around a professional dark-studio workspace: a compact left navigation rail, a large central live canvas, and a right-hand generation inspector. Pixel, fractal, palette, gallery, and animation entry points are grouped into the new navigation. Resolution, color depth, pixel doubling, independent random width/height, probability distributions, fractal family, screen effects, and screen shapes remain connected to their existing application handlers. The longer renderer, codec, duration, GIF, and rotation controls are preserved in an expandable advanced export drawer.

The rendering and export engines are unchanged by this interface pass. CPU/Numba, OpenCL, PCG64DXSM, PNG/GIF/MP4 output, existing file naming, and saved preferences are retained. All 30 ttkbootstrap themes remain available; Nord Dark remains the default theme for a new profile.

Startup fix (2026-11-28): Removed unsupported `bootstyle` options from standard `ttk.Button` widgets in the visual-hierarchy layout and replaced them with compatible ttk style names (`primary.TButton`, `success.TButton`, `secondary.TButton`, and `info.TButton`). This fixes the `unknown option "-bootstyle"` startup exception.

### Windows-aware workspace sizing and palette dialog layout (2026-12-04)

The RPG Studio main window now starts at a width calculated from the monitor's usable horizontal work area. It uses a 95% workspace target while keeping a 1450-pixel preferred minimum when the display allows, and clamps to safe desktop margins on smaller screens. The startup width remains stable when output resolutions change. The low-bit palette editor measures its swatch grid before setting its width, stays centered over the main window, and remains resizable. The fractal gradient palette editor uses a wider layout with two rows of action buttons so Add, Edit, Remove, Save, Apply, Delete, and Close remain visible at higher display scaling. Regression coverage includes monitor-width geometry and GUI widget-bound checks.

### Fractal palette double-click editing (2026-12-04)

Double-clicking a gradient color value in the right-hand **Gradient color stops** list now opens the same color chooser as **Edit Selected**. The clicked row is selected explicitly before the chooser opens, so the intended color is edited even if another stop was previously selected.

### Control placement refinement (2026-11-28)
- Main settings now read from left to right as Resolution, Color depth, then Pixel doubling.
- Save PNG, Export Video, Export GIF, Fractal Type, Reset View, and Renderer are arranged immediately to the right of Generate Random Fractal in the main action row.
- Screen Effects and Randomness remain grouped below the action row; generation and export behavior is unchanged.

### Grayscale mode (2026-12-02)

The Image Generation & Appearance row includes an independent **Grayscale** switch. When enabled, the final image is converted to neutral Rec. 709 luminance after the selected screen effect, so the result remains grayscale even when a color effect such as Sepia or Vintage is selected. It applies to Random Pixel, Fractal Generator, and Fractal Animation Studio previews and PNG/GIF/MP4 export pipelines. Grayscale retains the selected color-depth level count: 1-bit gives 2 shades, 2-bit gives 4, 4-bit gives 16, 8-bit gives 256, and 16-/24-bit output uses the full 8-bit-per-channel grayscale range. When disabled, the original color output is unchanged.

### OpenCL pixel-doubling and grayscale acceleration (2026-12-02)

The live preview now prefers dedicated OpenCL 1.2 image-processing kernels for nearest-neighbour pixel doubling and random horizontal/vertical run expansion. Random 1–4 width and height choices continue to use the application's PCG64DXSM generator; OpenCL expands those runs and applies pixel doubling on the GPU. The shared final grayscale conversion also prefers OpenCL, including after screen effects, and retains the selected color-depth shade count. If OpenCL is unavailable or a kernel fails, the existing CPU implementation remains the fallback. The preview status line reports the active pixel-processing and grayscale backends. Bilinear filtering continues to use the established Pillow CPU path. Regression coverage: `test_opencl_image_processing.py`.

### OpenCL random-video pixel expansion (2026-12-02)

Random-video MP4 export now keeps nearest-neighbour pixel doubling and random 1–4 horizontal-width and/or vertical-height expansion on the OpenCL GPU when the Automatic/GPU renderer is available and bilinear filtering is off. PCG64DXSM still generates the source colour grid on the CPU to preserve the application's selected random generator and reproducibility; OpenCL expands the low-resolution grids into full-size frames in batches. Grayscale and supported GPU effects continue through their GPU post-processing paths, while NVENC remains an independent FFmpeg encoder choice. Bilinear filtering retains its existing CPU/Pillow path. The export completion dialog explicitly distinguishes CPU PCG64DXSM source generation from OpenCL GPU post-processing. Regression coverage: `test_opencl_video_export.py`.

### Independent random pixel width and height (2026-12-03)

The main processing row includes independent **Pixel width 1–4** and **Pixel height 1–4** switches. Each enabled option assigns a random run size of 1, 2, 3, or 4 sampled pixels along its respective axis. Either option can be enabled alone, or both can be enabled together. The settings are applied to the Random Pixel preview and PNG, animated GIF, and MP4 exports. Fractal generation is unaffected.

### Independent pixel-width and pixel-height probability distributions (2026-12-03)

The **Probabilities...** button opens a dialog with four percentage sliders for Pixel width and four separate sliders for Pixel height, representing 1-, 2-, 3-, and 4-pixel runs. Each distribution always totals exactly 100%. Moving one slider keeps the selected value and proportionally redistributes the other three, with integer rounding that preserves the exact total. Width and height distributions are independent, default to 25% each, can be restored with **Reset to 25% each**, and are saved between launches. Weighted selection is shared by CPU/Numba and OpenCL preview and Random Pixel PNG, GIF, and MP4 processing. Fractal generation is unaffected. Regression coverage: `test_pixel_length_probabilities.py`, `test_random_pixel_width.py`, `test_random_pixel_height.py`, and `test_opencl_image_processing.py`.

### OpenCL cursor rotation performance fix (2026-12-02)

Interactive right-button cursor-centred rotation now has a dedicated OpenCL RGB transform. The already-generated pixel-width/effect image is uploaded once and retained in the GPU input buffer while the cursor is dragged; subsequent mouse movements update only the affine transform parameters and read back the rendered preview. If OpenCL initialization or kernel compilation fails, the existing Numba CPU transform remains the fallback. The screen-shape mask is still applied after image rotation so it remains stationary. The preview status line identifies the active cursor-rotation backend. A cache-hit bug that raised an exception after the first GPU rotation update has been fixed; repeated drag updates now allocate the readback array from the cached image dimensions without rebuilding or re-uploading the source. Regression coverage: `test_opencl_cursor_rotation_cache.py`.

### Screen effects

The main window includes a visible **Screen effects** dropdown beside the Renderer and Video codec controls. Ordinary image effects remain available. The only CRT-style choices currently shown are **True Scanlines**, **True Scanlines 2x**, **True Scanlines 1+2**, and **True Scanlines 2+3**. Select an effect and press **Apply Effect** to use it in the preview and supported exports. All four scanline effects use OpenCL when available and fall back to matching CPU processing when it is not.

### Screen shape

The main window includes a **Screen shape** dropdown with **Default**, **Circle**, **Ellipse**, **Star**, **Kite**, **Triangle**, **Square**, **Hexagon**, **Pentagon**, **Octagon**, **Rhombus**, **Trapezium**, **Rectangle**, **Parallelogram**, **Semi-circle**, **Heart**, and **Crescent**. The selected shape updates the preview immediately and is applied to Random Pixel and Fractal Generator output, including PNG saves, Random Pixel GIF/MP4 exports, and Fractal Animation Studio GIF/MP4 exports. Non-default shapes mask the area outside the silhouette to black with antialiased edges; all silhouettes preserve their natural proportions. **Default** keeps the full rectangular image. During rotating MP4 and GIF exports, the selected silhouette rotates synchronously with the image content. For non-circular shapes, rotation-aware masking centers the silhouette's alpha centroid on the rotation pivot and fits the shape inside the frame's inscribed circle, preventing vertical drift and edge clipping at all supported angles.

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

## Current scanline effects
The Screen effects dropdown retains the ordinary image effects plus only **True Scanlines**, **True Scanlines 2x**, **True Scanlines 1+2**, and **True Scanlines 2+3** from the former CRT/retro group. The other CRT/retro choices have been removed from the menu. All four scanline patterns use dedicated OpenCL 1.2 kernel branches when a compatible GPU is available and matching CPU fallbacks otherwise. They remain available in the shared preview and supported export paths.


## Screen effects menu cleanup and True Scanlines 2x (2026-11-30)
- Removed the other CRT/retro shader choices from the Screen effects dropdown; ordinary image effects remain available.
- Kept **True Scanlines**: rows 2, 4, 6, ... are black and alternating rows retain the image.
- Added **True Scanlines 2x**: repeating four-row pattern of image, image, black, black.
- Both scanline effects use dedicated OpenCL 1.2 kernel branches when a compatible GPU is available and matching CPU fallbacks otherwise.
- Both effects continue to work through the shared preview and supported export pipelines.


## True Scanlines 2x (2026-11-30)
- Removed the other CRT/retro effects from the Screen effects dropdown; standard image effects remain available.
- Kept **True Scanlines**, where every even-numbered row is black and alternate rows retain the image.
- Added **True Scanlines 2x**, repeating two original image rows followed by two pure-black rows.
- Both patterns have OpenCL 1.2 implementations and matching CPU fallbacks for preview and supported exports.


## True Scanlines 1+2 (2026-11-30)
- Added **True Scanlines 1+2** to the Screen effects dropdown.
- Pattern repeats every three rows: preserve row 1 at its original brightness, set rows 2 and 3 to pure black, then repeat.
- Uses an OpenCL 1.2 kernel when available and a matching CPU fallback for previews and supported exports.


## True Scanlines 1+2 (2026-11-30)
- Added **True Scanlines 1+2** to the Screen effects dropdown.
- Repeating three-row pattern: preserve row 1 at its original brightness, set rows 2 and 3 to pure black, then repeat.
- Uses an OpenCL 1.2 kernel when available and a matching CPU fallback for previews and supported exports.


## True Scanlines 2+3 (2026-11-30)
- Added **True Scanlines 2+3** to the existing Screen effects dropdown.
- Repeating five-row pattern: preserve rows 1 and 2 at their original brightness, then set rows 3, 4, and 5 to pure black.
- Uses OpenCL 1.2 when available and a matching CPU fallback for previews and supported exports.

### Sequential export filenames

Every accepted PNG, GIF, and MP4 export receives the next number in one shared sequence, across Random Pixel and Fractal Generator/Fractal Animation Studio exports. The counter is saved in the per-user application settings folder and continues after restarting the application. Cancelling a Save dialog does not consume a number. Examples: `random pixel-1.mp4`, `random fractal-2.gif`, `random pixel-3.png`.

### Random Pixel mouse controls (2026-11-30)
In Render Pixel mode, the mouse wheel changes pixel doubling (wheel up increases block size, wheel down decreases it). Left-click and drag pans the image; newly exposed areas are filled with fresh random pixels using the current palette or color depth. Panning follows whole pixel-doubling blocks. A compact hint for these controls appears at the bottom of the Pixel Generator preview and is hidden in Fractal mode.

### Cursor-centered image rotation (2026-12-01)
Hold the right mouse button over a generated image and move horizontally. Each 10 screen pixels applies a 10-degree rotation around the cursor position captured when the drag started: right rotates clockwise, left rotates counterclockwise. The transform is recalculated from the original image to avoid repeated resampling. The image rotates first and the selected screen-shape mask is applied afterward, so the mask remains fixed. This manual transform appears in the preview and PNG save; GIF/MP4 animation exports retain their separate rotation controls. Regression coverage: `test_cursor_image_rotation.py`.


### GIF rotation fix (2026-11-30)
- The main Random Pixel animated GIF export now honors the main Image Rotation angle and Clockwise/Counterclockwise direction controls.
- Rotation is progressive across the GIF frames, matching the MP4 export behavior, and is applied before the selected screen effect so scanline rows remain horizontal in the final image.

### Selectable GIF frame rates (2026-11-30)
- Replaced the former fixed 30-FPS GIF timing with a visible two-position toggle switch (**25 FPS / 50 FPS**), defaulting to 25 FPS.
- A visible pill-shaped toggle switch appears immediately after the GIF resolution menu in the main window and Fractal Animation Studio; both controls share the same selected rate.
- Random Pixel GIF and Fractal Animation Studio GIF exports use the selected frame rate. MP4 frame-rate controls are unchanged.
- 25 FPS uses exact 40 ms frame delays; 50 FPS uses exact 20 ms frame delays, matching GIF's 10 ms timing units and preserving exact selected whole-second durations.

### Animation & Export Settings

The expandable **Show Animation & Export Settings** panel contains the Renderer and Video codec selectors, along with video/GIF duration, frame rate, GIF resolution, GIF frame-rate switch, and image rotation controls.


## Screen-shape video rotation and performance refinement (2026-11-30)
- Fixed masked MP4 exports so the selected screen silhouette is applied to the source image before rotation. The mask and image now rotate together in Random Pixel and Fractal Animation Studio video exports.
- The OpenCL video rotation kernel now samples the cached screen alpha mask alongside the image, applying mask and rotation in one GPU pass instead of transferring a separately masked frame through the CPU.
- CPU fallback masking now uses a parallel Numba integer kernel with cached antialiased masks, replacing full-frame float32 conversion, multiplication, clipping and multiple temporary arrays.
- The selected shape is cached by resolution and shape; unchanged cached masks are not regenerated for each video frame.
- Added regression coverage for CPU and OpenCL-dispatch paths, mask/image rotation synchronization, and pixel-exact integer alpha blending.

## Rotation-safe screen-shape masks (2026-11-30)
- Fixed non-circular screen masks drifting away from the rotation pivot and clipping at the top or other frame edges during rotating exports.
- When rotation is enabled, the mask's alpha centroid is moved to the image center and the silhouette is uniformly fitted inside the frame's inscribed circle with a resampling safety margin.
- The image and mask continue to rotate together in MP4 and GIF exports. This keeps asymmetric shapes such as Star, Triangle, Kite, Heart, and Crescent centered throughout the rotation.
- Circle retains its original size because it is rotationally invariant. With rotation disabled, all shapes retain their previous on-screen size and placement.
- Applied consistently to CPU and OpenCL video paths, Random Pixel GIFs, and Fractal Animation Studio GIF/MP4 exports.
- Added regression coverage across all non-circular shapes, landscape/portrait/square resolutions, and rotation angles up to 720 degrees.

### Fractal Animation Studio zoom

- The Zoom factor selector includes **0**, meaning no zoom: the current fractal viewport stays fixed for the animation. Rotation and all other animation settings continue to work. Existing positive zoom choices keep their prior behavior.


## V1.7.3 — Monitor-aware vertical workspace (superseded by V1.7.7)

The main RPG Studio window opened at 92% of the monitor’s usable vertical work area, accounting for the taskbar, window decorations, and safe margins. Startup height is based on monitor height rather than the selected output image size, and remains stable when changing render/export resolutions. Smaller displays are clamped so the full window remains on screen.


## V1.7.4 — 95% monitor workspace (superseded by V1.7.7)

The main window now opens using 95% of the monitor’s usable work area in both width and height. Taskbar space, window decorations, and safety margins are accounted for before the ratio is applied. The window remains centered and bounded on smaller displays. Startup dimensions remain independent of the selected output resolution, so changing image presets does not resize the application.


## V1.7.5 — Aspect-aware preview workspace

- The main window keeps its 95% monitor-height workspace while its horizontal width is calculated from the live preview height and selected image aspect ratio.
- The width calculation includes the measured left navigation rail, right inspector, shell padding, and panel gaps, so the preview column no longer sits inside unnecessarily wide blank side margins.
- 4:3, 16:9, and 21:9 output formats can request different window widths; the width is clamped to the monitor work area. Resolutions with the same aspect ratio use the same layout width (for example, 1080p and 4K 16:9).
- When the preview aspect ratio changes, the window resizes around its center while preserving the current vertical position. Rendering and export dimensions are unchanged.


## V1.7.6 — Independent workspace color-depth preferences (superseded by V1.7.7)

- Random Pixel Generator starts at 1-bit in a new profile; Fractal Generator starts at 24-bit.
- The two workspaces remember their color-depth choices independently, so changing one does not alter the other.
- Both values are saved in the per-user `color_depth_preferences.json` file and restored on later launches.
- The color-depth selector changes before the selected generator starts rendering. Fractal bookmark restoration also updates the remembered Fractal depth.
- Regression coverage verifies the defaults, switching behavior, input validation, and preference persistence.


## V1.7.7 — Independent workspace grayscale and pixel doubling

- Random Pixel Generator and Fractal Generator remember Grayscale independently.
- Each workspace also remembers its own 1×1–32×32 Pixel doubling value.
- Switching generators restores that workspace's last-used values without changing the other workspace.
- Settings are persisted in `workspace_visual_preferences.json` and restored after restarting RPG Studio.
- Fractal bookmark loading first activates the Fractal workspace settings, then restores the bookmark's pixel-doubling value into the Fractal preference.
- The renderer, image-generation algorithms, and export pipelines remain unchanged; they read the active workspace's selected settings.
- Regression coverage verifies defaults, validation, independent switching, global grayscale activation, and persistence.


## V1.7.8 — Navigation-only generator workspace buttons

- The left-side Pixel Generator and Fractal Generator buttons now only switch the selected workspace; they never start generation.
- Switching workspaces loads that workspace's independent color-depth, grayscale, and pixel-doubling preferences without replacing or refreshing the current preview.
- The selected workspace is highlighted in the navigation rail, and the matching central Generate action receives the primary accent style.
- Random-only pixel width/height probability controls are disabled in Fractal mode; the fractal-family selector is disabled in Random Pixel mode.
- Generate Pixels and Generate Fractal remain explicit content-generation actions in the central workspace.
- Regression coverage verifies that navigation preserves the displayed image and does not invoke the generation worker.


## V1.7.9 — Workspace navigation and layout correction

- Increased the left navigation rail width using the actual Tk font metrics so Pixel Generator, Fractal Generator, and Animation Studio labels remain fully visible at Windows display-scaling settings.
- Left navigation now switches the visible workspace controls and the single primary Generate action. It does not generate or replace preview content.
- Pixel-specific random width/height controls are shown only in the Pixel workspace; fractal-family and Reset Fractal View controls are shown only in the Fractal workspace. Shared output and appearance controls remain available in both.
- Switching workspaces preserves the current preview and each workspace's independent settings.

## V1.7.10 — Workspace switching during active operations

- Pixel Generator and Fractal Generator navigation buttons remain usable while a render or export is in progress. Clicking either button immediately changes the visible workspace instead of silently doing nothing.
- Switching workspaces during an active operation does not interrupt or replace that operation, and it does not trigger a new generation.
- Since image processing uses shared grayscale and color-depth globals, the selected workspace's independent color-depth, grayscale, and pixel-doubling settings are applied as soon as the current render/export completes. The controls remain disabled until then.
- Repeated navigation clicks during a long operation are supported; the most recently selected workspace receives its settings when the application becomes idle.
- Added a Tk GUI regression test that invokes the actual navigation buttons while the startup render is active, verifies immediate view switching, checks that settings are deferred safely, and confirms the existing preview is preserved.


## V1.7.11 — Independent Pixel and Fractal render previews

Random Pixel and Fractal now retain separate in-memory render states. Switching workspaces restores that generator's own last rendered image rather than showing the most recently rendered image from the other generator. Each cached state includes its source image, processed preview, render metadata, and relevant Fractal view/history and cursor-rotation state. A render that finishes after switching away is saved under its originating workspace and does not replace the preview currently being viewed. Switching remains navigation-only and does not trigger another render.

## V1.8.2 — Live voxel controls and mouse interaction

Voxel size selection rebuilds the active scene immediately; voxel-shape selection changes the primitive and rerenders the existing voxel positions immediately. Left mouse drag is reserved for panning only. Right mouse drag exclusively rotates: horizontal motion about Y, vertical motion about X, and diagonal motion about Z. The invisible Sphere/Cube/Pyramid boundary now spans 150% of the smaller output dimension; the zoom ceiling still keeps the projected voxels inside 100% of the output frame.
