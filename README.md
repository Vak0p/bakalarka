# SurfaceSurfer

A GUI application for creating large-scale images (maps) of planar surfaces from video.

This project is a bachelor's thesis project. The current prototype covers loading a video, previewing it, trimming its start and end, and stitching the sampled frames into a first version of the map.

## Run

On Windows, create the virtual environment, install dependencies, and launch the application:

```powershell
python -m venv venv
.\venv\Scripts\python -m pip install -r requirements.txt
.\run.bat
```

PyTorch is installed with CUDA support from the PyTorch package index, which is a large download (about 2.5 GB). The LoFTR model weights (about 45 MB) are downloaded once, the first time a map is created; after that, the application works without an internet connection.

The application currently accepts MP4, MOV, AVI, MKV, and WebM videos.

## Thesis

**GUI application for creating huge photos (maps) from video of surface**  
Bachelor's thesis, Brno University of Technology, Faculty of Information Technology, 2026/2027  
Author: Vladimír Červenka · Supervisor: Ing. Pavol Dubovec

The thesis explores image stitching and GUI design, with the goal of designing and evaluating an application for creating large images of planar surfaces from video.

## Technologies

- **Python** is used for the application logic and to connect the user interface with video processing.
- **PySide6 (Qt for Python)** provides the desktop GUI. The window's visual design and layout were created in Qt Designer (`ui/main_window.ui`) and are compiled to Python when the application starts. Video frames are loaded in background threads so the interface remains responsive.
- **PyAV** (Python bindings for FFmpeg) opens video files, reads their metadata and decodes frames using multiple threads. Frames are scaled down during decoding for the preview and trimming.
- **PyTorch** and **Kornia** run the LoFTR model, which finds matching points between video frames for stitching. The model runs on an NVIDIA GPU when one is available and on the CPU otherwise.
- **OpenCV** estimates the motion between frames with RANSAC, warps the frames into the map and saves it, and compresses preview and trimming frames to JPEG so they can be kept in memory and on disk.
- **NumPy** stores and handles video frames as image arrays for conversion and display.
- **pyqtdarktheme-fork** supplies the dark Qt palette used by the application.