
Startup fix (2026-11-28): Removed unsupported `bootstyle` options from standard `ttk.Button` widgets in the visual-hierarchy layout and replaced them with compatible ttk style names (`primary.TButton`, `success.TButton`, `secondary.TButton`, and `info.TButton`). This fixes the `unknown option "-bootstyle"` startup exception.

### Control placement refinement (2026-11-28)
- Main settings now read from left to right as Resolution, Color depth, then Pixel doubling.
- Save PNG, Export Video, Export GIF, Fractal Type, Reset View, and Renderer are arranged immediately to the right of Generate Random Fractal in the main action row.
- Screen Effects and Randomness remain grouped below the action row; generation and export behavior is unchanged.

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
