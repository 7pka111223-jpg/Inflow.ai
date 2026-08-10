# Installation and optional dependencies

QDrainage runs on QGIS 3.40+. Most features work without additional Python
packages, but some require optional dependencies.

## matplotlib (optional — for plotting)

The results display can show hydrographs and peak-flow comparisons as charts
if matplotlib is installed. Without matplotlib, QDrainage shows the same data
in a table instead. The plugin degrades gracefully and does not require
matplotlib to load or run.

### Installing matplotlib

If matplotlib is not already installed in your QGIS Python environment:

**Linux (pip in the QGIS Python environment):**
```bash
python3 -m pip install matplotlib
```

**macOS (pip in the QGIS Python environment):**
```bash
python3 -m pip install matplotlib
```

**Windows:** QGIS for Windows bundles matplotlib, so no action is needed on
that platform. If you use a portable or standalone QGIS installation without
matplotlib, install it via the OSGeo4W terminal or your QGIS Python
environment.

**Debian/Ubuntu (system package manager):**
```bash
sudo apt install python3-matplotlib
```

**Homebrew (macOS):**
```bash
brew install matplotlib
```

After installation, restart QGIS to load the updated Python environment.
