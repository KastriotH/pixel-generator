# Pixel Generator V1.7
### Creative Procedural Graphics Application

**Generate. Explore. Experiment. Create.**

Pixel Generator is a Windows desktop application for procedural graphics creation, random pixel artwork, mathematical fractals, geometric screen masks, retro scanline effects, and animation.

Originally developed as an experimental random graphics generator, the application has evolved into a comprehensive creative graphics playground combining CPU and GPU acceleration, interactive image manipulation, customizable visual effects, and multimedia export.

Whether you're interested in mathematical fractals, abstract digital art, retro graphics, or procedural image generation, Pixel Generator offers a wide range of creative possibilities.

---

## ✨ Features

### 🎨 Random Pixel Generator

Generate unique abstract pixel artwork using the PCG64DXSM random number generator.

- Random pixel image generation.
- Pixel doubling from 1×1 to 32×32.
- Six color depths: 1, 2, 4, 8, 16 and 24 bits.
- Custom low-bit color palettes.
- Multiple resolution presets and aspect ratios.
- Mouse-wheel pixel-size adjustment.
- Interactive image panning.
- Newly exposed areas automatically filled with freshly generated random pixels.
- Mouse-controlled image rotation around the cursor.
- Image rotation up to 720 degrees.

### 🌀 Fractal Generator

Explore seven different mathematical fractal families:

1. Mandelbrot
2. Julia Set
3. Burning Ship
4. Tricorn (Mandelbar)
5. Multibrot (Power 3)
6. Celtic Mandelbrot
7. Phoenix

Additional features:

- Random fractal generation.
- 30 visual themes.
- Custom color palettes.
- Interactive zooming and navigation.
- Mouse-wheel zoom.
- Click-and-drag panning.
- Fractal Gallery and Bookmarks.
- Undo and Redo navigation.
- Adjustable resolution and color depth.
- Interactive cursor-centered image rotation.

### 🎬 Fractal Animation Studio

Create animated fractal journeys with customizable animation parameters.

- Animated fractal zooming.
- Zero Zoom option for animations without zooming.
- Adjustable X/Y animation targets.
- Image rotation up to 720 degrees.
- Clockwise and counterclockwise rotation.
- Custom animation duration.
- Multiple video frame rates.
- Animated GIF export.
- Geometric screen masks.
- Screen effects and True Scanlines.

### ⚡ CPU and GPU Acceleration

Pixel Generator combines optimized CPU processing with OpenCL GPU acceleration.

**CPU Rendering**
- Numba-accelerated calculations.
- Automatic multithreaded CPU optimization.
- Parallel processing.
- CPU fallback for supported GPU operations.

**GPU Rendering**
- OpenCL GPU acceleration.
- Dedicated OpenCL rendering kernels.
- GPU-accelerated fractal calculations.
- GPU-accelerated image rotation.
- OpenCL screen-mask processing.
- GPU-accelerated scanline effects.
- GPU-accelerated interactive cursor rotation.

**Automatic Rendering**
- Automatic CPU/GPU renderer selection.
- Hardware-aware rendering configuration.
- CPU fallback when compatible OpenCL acceleration is unavailable.

### 🖱️ Interactive Cursor-Centered Rotation

Rotate generated images directly using the right mouse button.

- Hold the right mouse button over the image.
- Move the mouse horizontally to rotate.
- Every 10 horizontal pixels correspond to 10 degrees.
- Move right for clockwise rotation.
- Move left for counterclockwise rotation.
- Rotation uses the initial cursor position as its pivot.
- The entire canvas remains filled during rotation through mirrored edge extension.
- Original screen masks remain stationary during this interactive rotation.

The interactive rotation uses OpenCL GPU acceleration when available, with CPU fallback.

### 🔷 Geometric Screen Shapes

Apply geometric masks to generated images and fractals.

Available shapes:

- Default
- Circle
- Ellipse
- Star
- Kite
- Triangle
- Square
- Hexagon
- Pentagon
- Octagon
- Rhombus
- Trapezium
- Rectangle
- Parallelogram
- Semi-circle
- Heart
- Crescent

Features:

- Antialiased boundaries.
- Natural shape proportions.
- Black background outside the selected shape.
- Cached screen masks.
- Support for Random Pixel and Fractal Generator.
- Support for image and animation exports.
- Screen masks can rotate together with images in animation exports.

### 📺 Screen Effects and True Scanlines

Experiment with visual processing effects.

**Standard image effects**
- Blur
- Sharpen
- Posterize
- Grayscale
- Sepia
- Invert
- Edge Detection
- Emboss
- High Contrast
- Vignette
- Additional image-processing effects

**True Scanline modes**

Four specialized scanline patterns are available:

| Effect | Pattern |
|---|---|
| True Scanlines | 1 image row + 1 black row |
| True Scanlines 2x | 2 image rows + 2 black rows |
| True Scanlines 1+2 | 1 image row + 2 black rows |
| True Scanlines 2+3 | 2 image rows + 3 black rows |

Scanline processing supports OpenCL GPU acceleration with CPU fallback.

### 🌈 Themes and Customization

- 30 visual themes.
- Light and dark appearance variants.
- Customizable color palettes.
- Multiple color depths.
- Adjustable image resolutions.
- Flexible rendering settings.

---

## 💾 Export Formats

### PNG
- High-quality still-image export.
- Custom resolutions.
- Selected color depth and palette.
- Geometric screen masks.
- Supported screen effects.

### Animated GIF
- Selectable GIF resolutions.
- 25 FPS and 50 FPS.
- Adjustable animation duration.
- Progressive image rotation.
- Geometric screen masks and supported effects.

### MP4 Video
- H.264 / AVC.
- H.265 / HEVC.
- NVIDIA NVENC hardware encoding when available.
- CPU software encoding fallback.
- 30, 60 and 120 FPS.
- Adjustable video duration.
- Progressive image rotation.
- Geometric masks and supported visual effects.

### Sequential Export Filenames

Exports are automatically numbered to avoid overwriting previous creations.

Examples:

```text
random pixel-1.png
random fractal-2.gif
random pixel-3.mp4
random fractal-4.mp4
```

The shared export counter persists between application restarts.

---

## 🖥️ Technologies

Pixel Generator uses several technologies for graphics generation, processing, acceleration and multimedia export.

| Technology | Purpose |
|---|---|
| Python | Main application and graphics logic |
| NumPy | Numerical calculations and image processing |
| Numba | CPU acceleration and parallel processing |
| OpenCL / PyOpenCL | GPU-accelerated rendering and effects |
| Pillow | Image processing and GIF generation |
| Tkinter / ttkbootstrap | Desktop graphical interface |
| FFmpeg | H.264 and H.265 video encoding |
| PCG64DXSM | Random number generation |

---

## 💻 System Requirements

- Windows 10 or Windows 11.
- 64-bit processor.
- Multicore CPU recommended.
- OpenCL-compatible GPU recommended for hardware acceleration.
- NVIDIA GPU recommended for NVENC video encoding.
- Sufficient system memory for high-resolution rendering and video export.

CPU rendering is available without a compatible OpenCL GPU.

---

## 🚀 Building from Source

1. Clone or download this repository.
2. Install the dependencies listed in `requirements.txt`.
3. Make sure the required graphics drivers and FFmpeg components are available.
4. Run `build_windows.bat` to build the Windows executable.

The application can also be launched directly through its Python entry point when the required dependencies are installed.

---

## 📦 Download

**Windows application:**

[Pixel Generator on itch.io](https://kastrioth.itch.io/creative-procedural-graphics-application)

**Source code:**

[GitHub Repository](https://github.com/KastriotH/pixel-generator)

---

## 🔧 Project Information

- **Project:** Pixel Generator
- **Version:** 1.7
- **Platform:** Windows 10 / Windows 11
- **Application type:** Procedural Graphics Generator
- **Developer:** Kastriot Hoxha

---

## ❤️ About This Project

Pixel Generator began as a personal experiment in random pixel generation and gradually evolved into a much larger graphics application.

The project combines programming, mathematics, procedural generation, GPU computing, and visual experimentation.

Its development is driven by curiosity, experimentation, performance improvements, and the exploration of unusual graphical possibilities.

**Generate something unexpected. Explore mathematical beauty. Create something unique.**
