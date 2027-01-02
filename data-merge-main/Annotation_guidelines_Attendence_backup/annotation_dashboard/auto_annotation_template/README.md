# Auto annotation - {{SHEET}}

This folder draws first-pass boxes on your images with a YOLO model, using **this client's class list** (`classes.txt`).
You still have to **check and correct** every image - the script only saves you the typing.

## 1. One-time set-up (about 5 minutes)
1. Install **Python 3.9 - 3.12** (tick *Add Python to PATH* on Windows) and **VS Code** with the *Python* extension.
2. In VS Code choose **File > Open Folder...** and open this `auto_annotation` folder.
3. Open the terminal in VS Code (**Terminal > New Terminal**) and run:

   ```
   python -m venv .venv
   ```
   Windows: `.venv\Scripts\activate`   |   Mac / Linux: `source .venv/bin/activate`
   ```
   pip install -r requirements.txt
   ```
   (Windows shortcut: double-click `run_windows.bat` - it does all of this for you.)

## 2. Every time you annotate
1. Copy your images into the **`images`** folder.
2. Put the model your lead gave you (for example `best.pt`) into **`models`**.
   No model yet? Skip this - the default `yolov8n.pt` downloads itself (it only knows common objects such as person).
3. Press **F5** in VS Code (choose *Auto annotate*) or run `python auto_annotate.py`.
4. Open **`output/labels`** - one `.txt` file per image in YOLO format. `output/report.csv` counts the boxes.

Useful options (add after the command, or edit `.vscode/launch.json`):

| option | meaning |
|---|---|
| `--conf 0.4` | keep only confident boxes (default 0.25; higher = fewer, safer boxes) |
| `--preview` | also save pictures with the boxes drawn in `output/preview` |
| `--copy-images` | copy the images next to the labels in `output/images` |
| `--recursive` | also read images inside sub-folders |
| `--model path/to/model.pt` | use a specific model |
| `--device cpu` | force CPU (use `0` for the first GPU) |

## 3. Class ids
Ids always come from **`classes.txt`** (this sheet's list in the dashboard). A model class is matched by **name**
(`person`, `Person` and `PERSON` are the same; so are `face uncover` and `face_uncover`).
Boxes whose class is not in `classes.txt` are skipped and listed at the end.

## Problems?
* `python` not found -> reinstall Python with *Add to PATH*, or try `py` instead of `python` on Windows.
* `No images found` -> the images must be directly inside `images` (or use `--recursive`).
* Everything is skipped -> the model's class names differ from `classes.txt`; ask your lead for the right model.
