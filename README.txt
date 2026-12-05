RPG Studio V1.8.17 – Fresh Random 3D Scene Per Video Frame

What changed:
- 3D Pixel Generation now uses the existing MP4 Video Export workflow.
- Supports existing H.264/H.265 codec, duration, 30/60/120 FPS, bitrate, CPU/GPU encoder selection, progress and cancellation.
- Generates a new random 3D voxel arrangement, including fresh positions and colors, for every video frame while retaining the selected object shape, voxel shape/size, color mode and low-bit palette.
- Preserves the current camera view. Optional Y-axis rotation defaults to 0 degrees and can be enabled as an additional effect.
- Applies 3D screen effects and screen shapes; transparent voxels are composited over black for MP4.
- Uses numbered random 3d pixel-N.mp4 filenames. GIF export remains unavailable in 3D.

Build the Windows executable with build_windows.bat.
