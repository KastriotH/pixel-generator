RPG Studio V1.8.44 – Consistent Sphere Voxel Brightness

Changes:
- Reduced size-dependent sphere shading contrast so larger sphere voxels retain the same perceived palette brightness as smaller voxels.
- Numba and Pillow sphere rasterizers now share subtle 98% rim and 110% highlight factors.
- Added the shared 0–50% Black Pixel Distribution slider to 3D Pixel Structure.
- The current 3D preview updates live without changing voxel positions or the base random color pattern.
- 1-bit mode uses additive black bias; higher bit depths use the selected black share.
- The selected distribution is preserved through color-depth changes and 3D video frame generation.

Previous releases: see README.md and RPG_STUDIO_REDESIGN_NOTES.md.
