# Arrow Parquet Viewer (Qt)

A lightweight Parquet file viewer built with PySide6 (Qt) and PyArrow.

## 1) Setup and Run (venv)

These steps work on macOS, Linux, and Windows (PowerShell variants shown).

### A. Create a virtual environment

macOS/Linux (bash/zsh):

```bash
python3 -m venv env
```

Windows (PowerShell):

```powershell
py -3 -m venv env
```

### B. Activate the environment

macOS/Linux (bash/zsh):

```bash
source env/bin/activate
```

Windows (PowerShell):

```powershell
./env/Scripts/Activate.ps1
```

### C. Install required packages

```bash
pip install -U pip
pip install -r requirements.txt
```

The app depends on:
- PySide6 (Qt for Python)
- pyarrow
- pandas
- numpy

### D. Run the application

```bash
python parquet_viewer_qt.py
```

You can also pass a Parquet file path as the first argument to open it on launch:

```bash
python parquet_viewer_qt.py /path/to/file.parquet
```

## 2) Create a standalone executable with PyInstaller

PyInstaller can bundle the Python interpreter and all dependencies into a single app you can launch by double-clicking. Below are cross-platform notes. You should build on the target OS (build on Ubuntu for Ubuntu, build on macOS for macOS, etc.).

### A. Install PyInstaller

```bash
pip install pyinstaller
```

### B. One-file build (simple)

This produces a single binary in `dist/`:

```bash
pyinstaller --onefile --name pqview parquet_viewer_qt.py
```

Run it:

```bash
./dist/pqview
```

Notes:
- On macOS, `--onefile` works but starting a Qt GUI binary can feel slower on first run due to extraction.
- On Windows, this creates `pqview.exe`.
- On Linux/Ubuntu, this creates `pqview` (ELF binary). Ensure execute permission if needed: `chmod +x dist/pqview`.

### C. GUI build without console window (recommended for GUI apps)

```bash
pyinstaller --onefile --windowed --name pqview parquet_viewer_qt.py
```

- `--windowed` (aka `--noconsole`) hides the console window on Windows/macOS;
  the app opens directly into the GUI.

### D. App bundle on macOS (double-clickable .app)

```bash
pyinstaller --windowed --name PQView parquet_viewer_qt.py
```

This creates `dist/PQView.app` which you can double-click in Finder. If the app is blocked by Gatekeeper, you may need to right-click > Open the first time or sign/notarize if distributing.

### E. Ubuntu desktop launcher (optional)

On Ubuntu, after `--onefile --windowed` build, you can create a desktop entry for double-click launching:

1. Build:
   ```bash
   pyinstaller --onefile --windowed --name pqview parquet_viewer_qt.py
   ```
2. Create a desktop entry at `~/.local/share/applications/pqview.desktop`:
   ```ini
   [Desktop Entry]
   Type=Application
   Name=Parquet Viewer
   Exec=/full/path/to/repo/dist/pqview
   Icon=
   Terminal=false
   Categories=Utility;
   ```
3. Make it executable:
   ```bash
   chmod +x ~/.local/share/applications/pqview.desktop
   ```
4. The app should appear in the system launcher menu.

### F. Tips and troubleshooting

- Always build on the target OS; cross-compiling is not supported by PyInstaller.
- If Qt plugins (like `platforms/libqcocoa.dylib` on macOS or `libqxcb.so` on Linux) are missing, PyInstaller usually finds them through PySide6 hooks. If not, try:
  ```bash
  pyinstaller --onefile --windowed --name pqview \
    --add-data "$(python -c 'import PySide6,os; p=os.path.join(os.path.dirname(PySide6.__file__),"Qt","plugins"); print(p)+":"+"PySide6/Qt/plugins"')" \
    parquet_viewer_qt.py
  ```
- For very large Parquet files, the app loads lazily by row groups; memory usage scales well.
- If you see missing shared libraries on Linux, make sure you have system packages for the X11/Wayland stack and OpenGL (e.g., `libxcb`, `libxkbcommon`, `mesa` packages).

## 3) Alternative: Build with Nuitka

Nuitka compiles your Python code to C and links against CPython, often producing smaller/faster startup binaries than some freezer tools. Like PyInstaller, build on the target OS.

### A. Install Nuitka and a C compiler

macOS (Clang is available by default):

```bash
pip install nuitka ordered-set zstandard
```

Ubuntu/Debian:

```bash
sudo apt-get update && sudo apt-get install -y build-essential
pip install nuitka ordered-set zstandard
```

Windows (MSVC Build Tools or MinGW):

- Install "Build Tools for Visual Studio" (C++) or MinGW-w64.
- Then:
  ```powershell
  pip install nuitka ordered-set zstandard
  ```

### B. Build a standalone GUI executable

Basic standalone build (no console):

```bash
python -m nuitka \
  --onefile \
  --standalone \
  --enable-plugin=pyside6 \
  --windows-disable-console \
  --output-filename=pqview \
  parquet_viewer_qt.py
```

Notes:
- `--enable-plugin=pyside6` ensures Qt plugins (platforms, imageformats, etc.) are included.
- `--onefile` creates a single-file executable (extracts to a temp dir at runtime). Omit it if you prefer a pure `--standalone` folder with no extraction overhead.
- On macOS you can create an .app bundle:
  ```bash
  python -m nuitka \
    --standalone \
    --enable-plugin=pyside6 \
    --macos-create-app-bundle \
    --output-dir=build-nuitka \
    parquet_viewer_qt.py
  # Result under build-nuitka/parquet_viewer_qt.app (rename as desired)
  ```
- On Windows, omit `--windows-disable-console` to keep a console for debugging, or add it for a clean GUI app.

### C. Run the built app

- Onefile: `./parquet_viewer_qt.bin` or `./pqview` (Linux/macOS) or `pqview.exe` (Windows), depending on your `--output-filename` and platform.
- Standalone folder: run the executable inside the output directory.

### D. Troubleshooting Nuitka builds

- If Qt platform plugins aren’t found at runtime, verify the `pyside6` plugin is enabled and your PySide6 version matches your system.
- For smaller binaries, consider `--onefile --lto=yes --clang` (platform-dependent); startup time may change slightly.
- If you use other scientific libs, Nuitka may need plugin flags (e.g., `--enable-plugin=numpy`, `--enable-plugin=pandas`) but PySide6 is the critical one here.

## Development notes

- Sorting is lazy and uses Pandas to compute an order index for the selected column.
- Column widths are proportional to the first row’s content and header.
- View menu offers Zoom In/Out for table font size.
- Day boundary shading uses the first date/timestamp column it detects.
