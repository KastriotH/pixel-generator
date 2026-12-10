RPG Studio V1.8.49 – Black Pixel Distribution Label Cleanup

Changes:
- Removed the red 0% and 50% endpoint captions beneath Black Pixel Distribution in both Random Pixel and 3D Pixel workspaces.
- Kept both sliders, their tick marks, and the live selected-percentage readouts unchanged.

RPG Studio V1.8.48 – Live Pixel Rate Control and Extended Rates

Changes:
- Pixel rate remains interactive during playback.
- Changing the rate immediately adjusts the active audio cursor on the next callback without restarting playback or losing the current source-pixel location.
- Added selectable 55 Hz and 28,160 Hz pixel rates.
- The audio-position slider and elapsed/total display adapt to the new timeline duration.
- WAV/FLAC export duration calculations support both additional rates.

Previous version V1.8.47 – Live Audio Source Refresh and Pixel Doubling Separation

Changes:
- Hear Pixels now updates the active sound when Black Pixel Distribution changes.
- Random pixel width/height toggles and their probability sliders also change the sound live.
- Pixel Doubling is visual-only and is excluded from Hear Pixels; audio uses native-resolution pixels plus optional random width/height geometry.
- Audio sample changes are swapped safely at the next callback block without resetting playback position.
- Added an interactive audio-position slider immediately after Export Audio.
- Dragging the slider seeks the active 48 kHz stereo stream in real time without stopping playback.
- The selected position also determines where the next Hear Pixels playback starts.
- The elapsed/total time display follows playback unless the user is actively dragging.
- Changing pixel scan rate preserves the same source-pixel location.
- Audio callback and seek operations share a cursor lock to keep playback position changes thread-safe.
- Preserved the V1.8.44 sphere brightness correction and all earlier Random Pixel / 3D Pixel features.

Previous releases: see README.md and RPG_STUDIO_REDESIGN_NOTES.md.


V1.8.47 notes:
- Pixel Doubling is visual-only and is excluded from Hear Pixels audio.
- Black Pixel Distribution refreshes the running PCM source before preview redraw.
- Live audio replacement preserves the playhead and is verified through the active audio callback.
