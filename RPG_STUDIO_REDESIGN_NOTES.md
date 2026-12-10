## V1.8.47 – Live audio source refresh and Pixel Doubling separation (2026-12-10)

- Pixel Doubling is visual-only for Hear Pixels. Its slider no longer rebuilds or changes the audio source.
- Hear Pixels still responds to random pixel width/height toggles and their probability sliders.
- Black Pixel Distribution now replaces the active PCM source immediately after the image data changes and before the visual preview redraw.
- The audio callback reads the replacement buffer atomically while preserving the current playback position.
- Status feedback distinguishes a successful in-playback audio refresh from a failed refresh.

## V1.8.45 – Live Hear Pixels audio seeking (2026-12-10)
- Added an audio-position slider immediately after Export Audio, with elapsed/total time display.
- Dragging the slider seeks the active 48 kHz stereo stream continuously without stopping playback.
- The selected position is retained as the next playback start point.
- Playback progress updates the slider when the user is not actively dragging it.
- Scan-rate changes preserve the same source-pixel location, and the playback cursor is protected by a lock shared with the audio callback.

## V1.8.44 – Consistent sphere-voxel brightness across sizes (2026-12-09)

The darker appearance when changing sphere voxels from size 3 to size 4 was caused by a renderer threshold, not a change in the stored palette. Small projected spheres were drawn flat, while larger spheres activated a heavy dark rim (38% brightness) and strong highlight (128%), making the same palette appear much darker. The sphere rim and highlight are now subtle (98% and 110%), preserving the rounded appearance while keeping the perceived colour brightness consistent across voxel-size changes. The Numba and Pillow rasterizers use the same shading constants.

## V1.8.43 – Spatially stable 3D voxel colors across voxel sizes (2026-12-09)
- Replaced size-dependent per-voxel color-list assignment with a deterministic, seed-based spatial color field.
- Voxel centers map into fixed 12-pixel world-space color cells; corresponding regions retain the same color when voxel size changes and the random geometry list/count changes.
- The same spatial identity rule applies to 1/2/4/8-bit indexed palettes and 16/24-bit true-color modes, including grayscale.
- Palette selection uses well-mixed high hash bits to avoid a low-bit black/white imbalance.
- Black-pixel distribution scores remain independently random per voxel so requested black percentages remain accurate.
- A new Generate 3D Pixels operation or explicit color-depth/grayscale recolor still creates a fresh scene color seed.

# RPG Studio V1.8.18 – Independent 3D video rotation axes

The 3D MP4 export drawer now has separate X, Y and Z rotation sliders (0°–720°, all default 0°). The existing Y slider is shared with the legacy 2D image-rotation setting in Pixel and Fractal modes, while X and Z are visible only in 3D. X/Z settings persist independently in the 3D preferences. The shared Clockwise/Counterclockwise selector controls the sign of all axes. During export, each frame still generates a fresh random voxel scene, then applies progressive world-axis rotations in a fixed X → Y → Z order. The encoder samples the combined path to preserve a safe zoom across all poses.

# RPG Studio V1.8.17

## V1.8.16 – 3D frame-by-frame video animation (2026-12-05)

- 3D MP4 exports render a new voxel scene frame at every output frame.
- V1.8.16 initially defaulted 3D video rotation to 360°; V1.8.17 changes the default to 0° because each frame now contains a new random scene.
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

Mouse-driven pan and rotation no longer rerender every voxel at full output resolution. During a drag, the viewport uses a deterministic, evenly sampled subset of up to 40,000 voxels at 50% output resolution, rendered through the CPU Numba rasterizers to avoid OpenCL buffer allocation/upload/readback overhead on every event. The preview is processed at native preview resolution and enlarged with nearest-neighbor sampling for display. On mouse release, the complete scene is rendered at full output resolution with the chosen projection backend. The saved scene, voxel positions, final PNG and geometry are never downsampled or discarded. Both preview and final passes use the same zoom, pan, orientation and rotation-aware geometry limits. Regression coverage checks sample determinism, alpha, zoom equivalence, no scene mutation, and full-size final renders.

## V1.8.12 – Full-frame 3D zoom and adaptive voxel density

The invisible Sphere/Cube/Pyramid boundary remains 150% of the smaller output dimension. Rotation-aware zoom now allows the projected object and its voxel footprint to fill up to 100% of the limiting output dimension, with width and height independently constrained so rotated objects remain in-frame. Existing saved zoom values are scaled once by 1.25 to preserve their relative zoom under the new ceiling, then clamped to the new boundary-safe maximum.

Voxel generation now uses a dynamic render budget based on the square root of output pixel area (linear resolution) and voxel size: 300,000 voxels at the 1920×1080/1×1×1 reference setting, scaling with output linear resolution and inversely with voxel size. This avoids quadrupling CPU work when moving from Full HD to 4K. An absolute 1,200,000-voxel cap protects memory and interactive responsiveness. The 50% maximum interior-volume occupancy rule remains the hard geometric ceiling.

## V1.8.11 – 150% 3D object boundary (2026-12-05)

- Increased the invisible Sphere/Cube/Pyramid boundary from 125% to 150% of the smaller output dimension.
- The rotation-aware zoom ceiling still keeps the projected object and voxel footprint within 80% of the output frame.
- Persisted zoom values from older versions are normalized against the new maximum zoom, preventing the enlarged 3D boundary from clipping the viewport.
- Updated regression tests for scene extent, saved zoom normalization, GUI generation and About version.

## V1.8.10 – Black-background 3D PNG export (2026-12-05)

- The 3D workspace's Save PNG action now composites RGBA voxel output onto an opaque pure-black background. Transparent pixels become black; partial alpha is composited against black to prevent light halos.
- The live preview remains transparent over the dark application canvas. Pixel and Fractal PNG export behavior is unchanged.
- Regression coverage verifies opaque black output, correct semi-transparent edge blending, and unchanged non-3D alpha export.

## V1.8.9 – Faster Sphere Voxel Rotation (2026-12-05)
Sphere voxel rendering now uses a Numba-compiled RGBA rasterizer for all sizes. The compiled kernel keeps painter ordering, one-pixel coverage for sub-pixel voxels, the shaded circular body, dark rim and upper-left highlight while avoiding per-voxel Pillow ellipse/highlight draw calls during rotation. Pillow remains the fallback when Numba is unavailable or cannot compile. A warmed 640×480 development benchmark measured 9.06 ms for 80,000 size-1 Sphere voxels, 2.98 ms for 20,000 size-4 voxels, and 1.79 ms for 5,000 size-16 voxels, compared with the previous Pillow path at 191.24 ms, 93.42 ms, and 23.17 ms respectively. These measurements were made in the development environment, not on the user’s RTX 3070 Ti.

# RPG Studio – Redesign Notes

## V1.8.49 – Black Pixel Distribution Label Cleanup (2026-12-10)

- Removed the red 0% and 50% endpoint captions below both Black Pixel Distribution sliders. Sliders, tick marks and live percentage readouts are unchanged.
- Added regression coverage confirming the captions are absent in both workspace layouts.

## V1.8.48 – Live Pixel Rate Control and Extended Rates (2026-12-10)

- The Pixel rate selector remains interactive while Hear Pixels is playing.
- A rate change is synchronized with the audio callback and takes effect on the next callback block without stopping or reopening the output stream.
- The cursor converts its output-frame position to a fractional source-pixel location and back to the new rate, preserving the same content location.
- Added 55 Hz and 28,160 Hz choices; the existing rates remain available.
- The audio-position slider, total duration and export duration limits reflect the newly selected rate.
- Regression tests cover the real playback callback, active rate changes, source-position preservation and enabled UI state.

## V1.8.17 – Fresh random 3D scene per video frame

3D MP4 export now creates a new voxel scene for every output frame. Each frame gets fresh random voxel positions and colors inside the same selected invisible boundary. Object shape, voxel primitive/size, color depth, grayscale mode and custom low-bit palette remain constant. The existing camera orientation, zoom and pan are retained; optional Y rotation remains an extra effect but defaults to 0°. Old implicit 360° defaults migrate to 0°, while explicitly saved angles under the new preference version remain intact. Frames are streamed individually to FFmpeg; the requested FPS describes playback rate and does not guarantee real-time rendering throughput at large resolutions or voxel budgets.


## V1.8.8 – 3D Sphere Voxel Size-1 Visibility Fix (2026-12-05)
- Fixed zero-area Pillow ellipses causing all 1×1×1 sphere-shaped voxels to disappear after projection.
- Sub-pixel sphere voxels now render as a single coverage pixel; larger sphere voxels retain the existing shaded ellipse rendering.
- Added regression coverage at 320×240, 1920×1080, and 3840×2160, plus a direct sub-pixel raster test.

## V1.8.5 — 125% 3D boundary, fixed world-axis rotation, and faster cube voxels

- The invisible Sphere/Cube/Pyramid boundary is now 125% of the smaller output dimension. The rotation-aware zoom cap still keeps the projected object and voxel footprint within 80% of the output frame.
- Right-drag direction is classified only after a 20-pixel initial movement vector is established; a 0.65 diagonal ratio distinguishes diagonal Z gestures from horizontal Y and vertical X gestures. The chosen axis is locked until release.
- Rotation deltas are now pre-multiplied around fixed world-space X/Y/Z axes using a 3×3 orientation matrix. The matrix is preserved with the workspace and preferences; Euler values remain as compatible metadata. This avoids changing local Euler axes after earlier rotations.
- All Cube voxels use Numba when available: small voxels use a compiled square-sprite rasterizer; large voxels use the compiled three-face scanline rasterizer. Both are warmed on the background worker. Pillow remains the fallback when Numba cannot run.
- Interactive pan and rotation no longer rewrite the JSON preferences file on every motion event; the view is committed once on mouse release.

## V1.8.4 — Faster cube-voxel rotation

- Profiled large cube-shaped voxel rendering: repeated per-voxel NumPy shading, face-geometry construction and three Pillow polygon draws caused avoidable CPU overhead.
- Added a Numba-compiled scanline rasterizer for large cube-shaped voxels. The three projected face polygons and brightness order are computed once per frame and reused for every voxel.
- Preserved three-face cube shading, depth ordering, transparent RGBA output and the existing Pillow path for sphere-shaped voxels and small cube sprites.
- Warm up the Numba cube rasterizer on the background 3D generation worker so the first interactive shape switch does not compile on the Tk UI thread.
- OpenCL remains responsible for optional parallel point projection; the final cube raster pass is compiled CPU work.

# RPG Studio interface redesign

## Visual structure

- Branded top bar: RPG Studio identity, theme selector, palettes, fractal tools, and About menu.
- Left rail: Pixel Generator, Fractal Generator, 3D Pixel Generation, Animation Studio, Color Palettes, and Fractal Gallery shortcuts.
- Center: large live preview canvas with a concise interaction hint and primary generation/export actions. Pixel, Fractal, and 3D each retain their own last-rendered preview.
- Right inspector: output resolution and color depth, pixel doubling, independent random pixel width/height, probability editor, fractal family, screen effects, screen shape, and a dedicated 3D voxel inspector.
- Expandable advanced drawer: renderer, video codec, video duration/FPS, GIF duration/resolution/FPS, and rotation controls.

## Compatibility and preservation

The interface widgets continue to call the application handlers. Existing Pixel and Fractal generation, PCG64DXSM, Numba CPU, OpenCL, preview transforms, PNG/GIF/MP4 exports, encoder selection, filename sequencing, fractal bookmarks/gallery, and persisted preferences are retained. The application reports RPG Studio V1.8.4 in its About menu and dialog; the existing RandomPixelGenerator executable name is retained for compatibility.

## Validation

- Python syntax compilation passed.
- The expanded GUI smoke test passed under Xvfb with a test style-engine stub, including an actual CPU voxel render, transparent preview, recoloring, panning, rotation, rotation-aware zoom limiting, and 3D workspace render retention.
- After the final zoom refinement, the focused voxel, workspace-settings, navigation-layout, and export tests passed (**35 passed**). A separate broad regression batch passed (**163 passed, 2 skipped, 32 subtests passed**). The remaining legacy batch exceeded the execution time limit, so a complete post-refinement suite pass is not claimed.
- The packaged source requires the pinned `ttkbootstrap==2.2.7` dependency listed in `requirements.txt` and installed by `build_windows.bat`. OpenCL voxel projection is included, but was not exercised against GPU hardware in this environment; voxel sampling, depth sorting, and final Pillow rasterization remain CPU-side.

## Window and palette sizing update (2026-12-04)

- Main-window startup width now adapts to 95% of the detected monitor work area, with a 1450-pixel preferred minimum where the display allows. It stays stable when users change output resolution.
- Low-bit swatch editor dynamically measures palette content, respects the work area, remains resizable, and opens centered over the application.
- Fractal gradient palette actions use two rows and the window measures the resulting content so all seven action buttons remain visible.
- Added regression checks for monitor-dependent sizing and palette button/widget bounds.


## Fractal palette double-click editing (2026-12-04)

- Double-clicking a color value in the right-hand Gradient color stops list opens the existing Edit gradient color chooser.
- The row beneath the pointer is selected before calling the shared edit handler, so it edits the intended stop regardless of the previously selected row.
- The Edit Selected button continues to use the same `edit_stop()` handler.
- GUI regression coverage verifies the chooser receives the clicked stop's current color and that the returned color is written back to the same row.
- Validation: 318 passed, 2 skipped, 83 subtests passed.

- V1.7.3 (superseded): Startup window height filled 92% of the monitor’s usable vertical work area, independently of output resolution, with taskbar/decorations and screen margins accounted for.

- V1.7.4: Startup window width and height now target 95% of the detected usable monitor work area, after taskbar/window-decoration allowances and safe margins. Window geometry remains stable across output-resolution changes.


## V1.7.6 independent workspace color-depth preferences (2026-12-04)

- The main window retains its 95% monitor-height workspace. Horizontal width is now calculated from the actual preview canvas height and the selected output aspect ratio.
- The width includes both fixed side panels (left navigation and right inspector), shell padding, and gaps measured from the realized Tk layout.
- The preview therefore occupies an aspect-matched center column instead of being surrounded by broad empty horizontal gutters on wide monitors.
- 4:3, 16:9, and 21:9 formats request widths appropriate to their preview aspect ratio; the result is clamped to the usable monitor width. Same-aspect resolutions such as 1920×1080 and 3840×2160 retain the same horizontal layout.
- On aspect-ratio changes, the window resizes around its center and keeps the existing vertical position. Rendering and export resolution are unchanged.


## V1.7.7 independent workspace visual preferences

- Random Pixel Generator and Fractal Generator now each retain their own Grayscale setting.
- Each workspace also retains its independent Pixel doubling value from 1×1 through 32×32.
- The active mode loads its settings before generation, while changes are saved immediately and on application close.
- Preferences use a separate per-user `workspace_visual_preferences.json` file and do not overwrite color-depth or other settings.
- Fractal bookmark restoration activates Fractal preferences before applying the bookmark's stored pixel size.
- Added switching, validation, and persistence regression coverage.


## V1.7.8 navigation-only generator buttons

- The left Pixel Generator and Fractal Generator shortcuts call dedicated workspace-selection handlers instead of generation handlers.
- Workspace selection saves the outgoing and loads the incoming mode's saved depth, grayscale, and pixel-doubling settings, then updates the selected navigation state and mode-specific control availability.
- The current image and its source type remain unchanged while navigating; no render, preview regeneration, or worker submission is started.
- Central Generate Pixels and Generate Fractal buttons remain the explicit actions that start content generation.
- Added navigation-only tests for both directions, image preservation, and busy-state protection.


## V1.7.9 workspace navigation and layout correction

The left navigation rail is sized from Tk font measurements to keep all three workspace labels visible under display scaling. Workspace selection now applies a real view switch: Random Pixel shows pixel dimension/probability controls and its Generate Pixels action; Fractal shows fractal-family/reset controls and its Generate Fractal action. Common output, screen-effect and screen-shape controls remain shared. Switching only changes the active workspace and preserves the image currently shown on the canvas.

## V1.7.10 workspace switching while busy

- Fixed a silent no-op in `_switch_generator_workspace`: it previously rejected navigation whenever rendering or exporting was active, even though the navigation controls appeared available.
- Pixel and Fractal navigation now changes the visible workspace immediately, including during the initial automatic render.
- Destination color-depth, grayscale, and pixel-doubling preferences are deferred until all active workers finish because final image processing uses shared grayscale/depth state.
- The most recently selected workspace receives its saved settings when the application returns to idle; navigation never starts or cancels generation.
- GUI regression coverage now invokes the real Tk buttons while the startup render is active and verifies both switching directions and deferred settings application.

## V1.7.11 independent render previews

The shared Tk preview canvas now restores one cached render state per generator. Random Pixel and Fractal each retain their own source/processed image, depth/color metadata, preview cache, and associated interaction state. Fractal view state, render diagnostics, cursor-rotation operations, and undo/redo history are retained with the Fractal render. Results are stored under the generator that produced them even if the user switches workspaces while rendering; the currently selected workspace remains visible. Navigation does not trigger generation.


## V1.7.12 consistent workspace preview geometry

- The interaction-help footer remains packed in both Pixel and Fractal workspaces, with workspace-specific text and a single-line layout.
- Hiding the footer in Fractal mode had increased the central canvas height; aspect-aware window fitting then made the Fractal preview wider than the Pixel preview.
- Keeping the same footer slot prevents the canvas and main window geometry from changing during workspace switches.
- The GUI smoke test verifies equal root-window and canvas dimensions after repeated switches and checks that the same-aspect cached Pixel and Fractal images produce identical preview bounds.


## V1.8.0 3D Pixel Generation workspace

- Added a dedicated left-rail **3D Pixel Generation** workspace with its own inspector, central preview, and explicit Generate 3D Pixels action. Workspace navigation itself does not generate content.
- The initial invisible object boundary can be a Sphere, Cube, or Pyramid. It was approximately 75% of the smaller output dimension in the initial V1.8.0 release; V1.8.1 increased it to 85%; V1.8.2 increases it to 100%. Only randomly selected voxel positions inside the boundary are drawn.
- Voxel sprites can be Cube- or Sphere-shaped with equal X/Y/Z dimensions from 1×1×1 to 32×32×32. Occupancy is at most 50% of interior lattice cells. A safety cap scales inversely with voxel size to keep the number of rendered voxels bounded.
- 3D has independent 24-bit default color depth and Grayscale preferences. Changing either recolors the current scene while preserving voxel positions and boundary.
- Left mouse drag pans X/Y only and is isolated from the right-button rotation state. Right mouse drag initially used horizontal movement for X rotation and vertical movement for Y rotation; V1.8.1 corrects the mapping to horizontal → Y, vertical → X, and diagonal → Z. Mouse-wheel zoom is clamped against the rotated boundary and voxel footprint so the projected object remains within 80% of both output dimensions.
- Each workspace retains its own image. The 3D cache also keeps the generated scene and 3D view state. A 3D result that completes after switching away is saved in the 3D workspace without replacing the currently displayed preview.
- Transparent PNG saving is supported. Video/GIF controls are hidden in 3D until 3D animation/export is implemented.
- OpenCL accelerates parallel point projection when a usable device is available. Voxel sampling, depth sorting, and final Pillow rasterization are currently CPU-side. Automatic mode falls back to NumPy CPU projection if OpenCL is unavailable or fails.
- Added `voxel3d.py`, voxel scene/preferences tests, 3D workspace setting tests, and expanded GUI smoke coverage.


## V1.8.1 — 3D boundary and rotation refinements

The invisible Sphere/Cube/Pyramid boundary now spans 85% of the smaller output dimension. The boundary selector immediately rebuilds the current 3D preview when a scene already exists. Right-mouse drag mapping is horizontal → Y rotation, vertical → X rotation, and diagonal → Z rotation. The preview zoom ceiling remains 80% of the output frame and accounts for the rotated projected shape.


## V1.8.2 — Live voxel controls and mouse interaction

Voxel-size selection now rebuilds the current 3D scene immediately. Voxel-shape selection immediately switches between cube and sphere primitives while preserving the existing voxel positions. Left-button drag is exclusively pan; it cannot fall through into a stale rotation gesture. Right-button drag exclusively rotates around Y for horizontal movement, X for vertical movement, and Z for diagonal movement. The invisible object boundary occupies 100% of the smaller output dimension. The existing rotation-aware 80% zoom ceiling remains in effect.

