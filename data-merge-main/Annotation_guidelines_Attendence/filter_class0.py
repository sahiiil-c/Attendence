"""Collect YOLO images + labels that contain class 0, keeping only class-0 lines.

Usage:  python filter_class0.py SOURCE [DEST] [--dry-run]
DEST defaults to SOURCE/weap_output. Originals are never changed (files are copied).
Subfolder structure is kept, so files with the same name do not overwrite each other.
"""
import argparse
import math
import os
import shutil
import sys
from pathlib import Path

IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
NOT_LABELS = {"classes.txt", "obj.names.txt", "train.txt", "val.txt", "valid.txt",
              "test.txt", "readme.txt", "requirements.txt"}


def parse(path):
    """Return (class-0 lines, removed other-class count, malformed count)."""
    keep, other, bad = [], 0, 0
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        parts = line.split()
        if not parts:
            continue
        try:
            nums = [float(p) for p in parts]
            if len(nums) < 5 or not all(map(math.isfinite, nums)) or nums[0] != int(nums[0]):
                raise ValueError
        except ValueError:
            bad += 1
            continue
        if nums[0] == 0:
            keep.append(" ".join(["0"] + parts[1:]))
        else:
            other += 1
    return keep, other, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("dest", type=Path, nargs="?")
    ap.add_argument("--dry-run", action="store_true", help="only count, write nothing")
    a = ap.parse_args()
    src = a.source.resolve()
    if not src.is_dir():
        sys.exit(f"Source folder not found: {src}")
    dst = (a.dest or src / "weap_output").resolve()
    if dst == src:
        sys.exit("Destination must be different from the source folder")
    if not a.dry_run and dst.exists() and any(dst.iterdir()):
        sys.exit(f"Destination is not empty, use a new or empty folder: {dst}")

    images, labels = {}, []
    for root, dirs, files in os.walk(src):
        root = Path(root)
        dirs[:] = [d for d in dirs if (root / d).resolve() != dst]
        for name in files:
            p = root / name
            if p.suffix.lower() in IMG_EXT:
                images.setdefault((str(root).lower(), p.stem.lower()), []).append(p)
            elif p.suffix.lower() == ".txt" and name.lower() not in NOT_LABELS:
                labels.append(p)

    def find_images(label):
        # Same folder first, then the YOLO layout .../labels/... <-> .../images/...
        folders = [label.parent]
        parts = label.parent.relative_to(src).parts
        for i in reversed(range(len(parts))):
            if parts[i].lower() == "labels":
                folders.append(src.joinpath(*parts[:i], "images", *parts[i + 1:]))
        for f in folders:
            hit = images.get((str(f).lower(), label.stem.lower()))
            if hit:
                return hit
        return []

    n = dict(pairs=0, boxes=0, other=0, no0=0, bad=0)
    missing = []
    for lab in sorted(labels):
        keep, other, bad = parse(lab)
        n["bad"] += bad
        if not keep:
            n["no0"] += 1
            continue
        imgs = find_images(lab)
        if not imgs:
            missing.append(lab)
            continue
        n["pairs"] += 1
        n["boxes"] += len(keep)
        n["other"] += other
        if a.dry_run:
            continue
        for img in imgs:
            out = dst / img.relative_to(src)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(img, out)
        out = dst / lab.relative_to(src)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(keep) + "\n", encoding="utf-8")

    print("DRY RUN - nothing written" if a.dry_run else f"Output: {dst}")
    print(f"Label files checked:              {len(labels)}")
    print(f"Image/label pairs with class 0:   {n['pairs']}")
    print(f"Class-0 boxes kept:               {n['boxes']}")
    print(f"Other-class boxes removed:        {n['other']}")
    print(f"Label files without class 0:      {n['no0']} (skipped)")
    print(f"Malformed lines ignored:          {n['bad']}")
    print(f"Class-0 labels with no image:     {len(missing)} (skipped)")
    for m in missing[:20]:
        print("   ", m)


if __name__ == "__main__":
    main()
