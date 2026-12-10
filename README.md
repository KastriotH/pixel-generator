# RPG Studio V1.8.49

## V1.8.49 – Black Pixel Distribution Label Cleanup (2026-12-10)

- Removed the red 0% and 50% endpoint captions beneath the Black Pixel Distribution sliders in both Random Pixel and 3D Pixel workspaces. The sliders, tick marks and live percentage values remain unchanged.

## V1.8.48 – Live Pixel Rate Control and Extended Rates (2026-12-10)

- The Pixel rate selector remains available during Hear Pixels playback.
- Changing the rate immediately changes the active stream at the next audio callback boundary without restarting playback or losing the current source-pixel position.
- Added 55 Hz and 28,160 Hz choices, extending the selectable range while retaining the existing intermediate rates.
- The audio-position slider and elapsed/total display update to the new time scale after a rate change.
- WAV/FLAC export duration limits use the same expanded rate list.

## V1.8.47 – Live Hear Pixels image-control updates (2026-12-10)

- Hear Pixels updates its active audio source when Black Pixel Distribution, random pixel width/height toggles, or their probability sliders change.
- The audio update is applied before the visual preview redraw, with success/failure reflected in the status message.
- The replacement is atomic at an audio callback boundary and preserves the current playback position.
- Pixel Doubling is excluded from audio generation and no longer triggers a real-time audio-source update. Audio scans the native-resolution image, with optional random width/height geometry applied independently.

## V1.8.45 – Live Hear Pixels audio seeking (2026-12-10)

- Added an interactive audio-position slider immediately after Export Audio.
- Dragging the slider seeks the active 48 kHz stereo stream in real time, without stopping playback.
- The slider also selects the starting position before playback begins; its time display follows playback progress.
- Changing pixel scan rate preserves the selected source-pixel location.
- Audio cursor seeking is synchronized with the audio callback to avoid races while dragging.

## V1.8.44 – Consistent sphere-voxel brightness across sizes (2026-12-09)

The darker appearance when changing sphere voxels from size 3 to size 4 was caused by a renderer threshold, not a change in the stored palette. Small projected spheres were drawn flat, while larger spheres activated a heavy dark rim (38% brightness) and strong highlight (128%), making the same palette appear much darker. The sphere rim and highlight are now subtle (98% and 110%), preserving the rounded appearance while keeping the perceived colour brightness consistent across voxel-size changes. The Numba and Pillow rasterizers use the same shading constants.

## V1.8.43 – Spatially stable 3D voxel colors across voxel sizes (2026-12-09)

Voxel colors are now assigned from a deterministic spatial color field rather than the order of a size-dependent random voxel list. A fixed 12-pixel world-space color cell keeps corresponding regions on the same palette entries when voxel size changes. Palette hashing uses well-mixed high bits to preserve balanced low-bit colors. Black-distribution scores remain independent per voxel so the requested percentage stays statistically accurate. New generations still receive a fresh color seed.


## V1.8.43 – Spatially stable 3D voxel colors across voxel sizes (2026-12-09)
- Colors now come from a deterministic spatial color field, not the size-dependent random order of the voxel list.
- A fixed 12-pixel world-space color cell keeps corresponding regions on the same palette entries when voxel size changes.
- Applies to 1/2/4/8-bit indexed palettes and 16/24-bit true-color modes, including grayscale.
- Black-pixel distribution remains independently randomized per voxel so selected percentages stay accurate.
- A new 3D generation or explicit color-depth/grayscale recolor still creates a fresh scene color seed.


## V1.8.41 – Sphere voxel occupancy appearance correction (2026-12-09)
- Corrected the visible fill density of Sphere-shaped voxels at sizes 4×4×4 and larger.
- The renderer now expands only the projected sphere footprint by √2 to cover the diagonal extent of each square grid cell, reducing the empty gaps between neighboring sphere sprites.
- Small sphere voxels (sizes 1–3) retain their previous rasterization behavior.
- Voxel positions, generated voxel count, random color assignments, black-pixel distribution and the invisible object boundary are unchanged.
- CPU, Numba and OpenCL projection paths share the same footprint adjustment; maximum zoom calculations account for the larger rendered spheres to prevent clipping.

## V1.8.40 – Black Pixel Distribution in 3D Pixel Generation (2026-12-09)
- Added the shared 0–50% Black Pixel Distribution slider to the 3D Pixel Structure controls.
- Applying the slider updates the current 3D voxel preview live while preserving voxel positions and the underlying generated color pattern.
- At 1-bit depth, the setting adds black among naturally nonblack voxels, retaining the expected approximately 50% → 75% black range. Higher depths use the selected percentage as the target black share.
- The selected distribution is applied to newly generated voxel scenes, recoloring operations and regenerated 3D video frames.

## V1.8.39 – Hear Pixels WAV/FLAC audio export (2026-12-09)
- Added an Export Audio button beside Hear Pixels Stop.
- Added a duration selector from 1 minute to the whole-minute single-pass maximum, recalculated from the current generated image dimensions and selected pixel scan rate.
- Duration values and maximum feedback are displayed in minutes only. The export never loops; it stops at the selected duration or the image's final pixel, whichever comes first.
- Added uncompressed WAV and lossless FLAC export, both stereo, 16-bit PCM at 48 kHz.
- FLAC encoding is provided by the bundled SoundFile/libsndfile runtime, collected into the Windows one-file executable. Third-party license notices are included.
- Exports stream in bounded blocks, show progress, support cancellation and remove incomplete temporary files. Large WAV files use RF64 when the classic RIFF size limit would be exceeded.

## V1.8.38 – Live Black Pixel Distribution Preview (2026-12-09)
- The Black Pixel Distribution slider updates the currently displayed Random Pixel image immediately while dragging.
- The original generated random pixel source is preserved, so changing the percentage does not regenerate or scramble the image.
- Slider changes deterministically rebuild the black mask from the same source; returning to 0% restores the unmodified image.
- The pristine source is retained with the Random Pixel workspace and remains consistent when panning the image.
- Existing generation, PNG/GIF/MP4 export behavior and 1-bit additive black bias are preserved.

## V1.8.37 – Additive black bias for 1-bit mode (2026-12-09)
- Corrected Black Pixel Distribution in 1-bit mode: the native random 50:50 black/white distribution is preserved, and the selected percentage adds further black pixels instead of replacing the base distribution.
- Expected black shares are approximately 50%, 55%, 60%, 65%, 70% and 75% for settings 0%, 10%, 20%, 30%, 40% and 50%, respectively.
- Applied consistently to still-image generation and random video/GIF frame generation.
- Higher color depths retain their existing behavior, where the selected percentage is the target black share.
