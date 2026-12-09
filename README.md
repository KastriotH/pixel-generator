# RPG Studio V1.8.39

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
