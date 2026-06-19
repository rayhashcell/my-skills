#!/usr/bin/env python3
"""Convert one GIF into a Codex-compatible pet package.

The script handles GIF-specific extraction and cleanup, then delegates atlas
composition and validation to the installed hatch-pet deterministic scripts.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image, ImageSequence
except ImportError as exc:  # pragma: no cover - intentionally explicit runtime guidance
    raise SystemExit("Pillow is required. Run with a Python environment that has PIL installed.") from exc


CELL_WIDTH = 192
CELL_HEIGHT = 208
DEFAULT_SPRITE_MAX_WIDTH = 178
DEFAULT_SPRITE_MAX_HEIGHT = 196
ROW_SPECS = [
    ("idle", 6),
    ("running-right", 8),
    ("running-left", 8),
    ("waving", 4),
    ("jumping", 5),
    ("failed", 8),
    ("waiting", 6),
    ("running", 6),
    ("review", 6),
]
MAX_ROW_FRAME_COUNT = max(frame_count for _state, frame_count in ROW_SPECS)


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "gif-pet"


def clear_transparent_rgb(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    data = bytearray(rgba.tobytes())
    for index in range(0, len(data), 4):
        if data[index + 3] == 0:
            data[index] = 0
            data[index + 1] = 0
            data[index + 2] = 0
    return Image.frombytes("RGBA", rgba.size, bytes(data))


def is_whiteish(pixel: tuple[int, int, int, int], threshold: int) -> bool:
    red, green, blue, alpha = pixel
    return alpha > 0 and red >= threshold and green >= threshold and blue >= threshold


def remove_connected_white_background(image: Image.Image, threshold: int) -> Image.Image:
    rgba = image.convert("RGBA")
    width, height = rgba.size
    pix = rgba.load()
    visited: set[tuple[int, int]] = set()
    queue: deque[tuple[int, int]] = deque()

    for x in range(width):
        for y in (0, height - 1):
            if (x, y) not in visited and is_whiteish(pix[x, y], threshold):
                visited.add((x, y))
                queue.append((x, y))
    for y in range(height):
        for x in (0, width - 1):
            if (x, y) not in visited and is_whiteish(pix[x, y], threshold):
                visited.add((x, y))
                queue.append((x, y))

    while queue:
        x, y = queue.popleft()
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if nx < 0 or ny < 0 or nx >= width or ny >= height or (nx, ny) in visited:
                continue
            if is_whiteish(pix[nx, ny], threshold):
                visited.add((nx, ny))
                queue.append((nx, ny))

    for x, y in visited:
        pix[x, y] = (0, 0, 0, 0)
    return clear_transparent_rgb(rgba)


def edge_band_pixels(image: Image.Image, radius: int) -> set[tuple[int, int]]:
    alpha = image.getchannel("A")
    width, height = alpha.size
    pix = alpha.load()
    transparent = {
        (x, y)
        for y in range(height)
        for x in range(width)
        if pix[x, y] == 0
    }
    frontier = set(transparent)
    band: set[tuple[int, int]] = set()
    seen = set(transparent)
    for _ in range(radius):
        next_frontier: set[tuple[int, int]] = set()
        for x, y in frontier:
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if nx < 0 or ny < 0 or nx >= width or ny >= height or (nx, ny) in seen:
                    continue
                seen.add((nx, ny))
                next_frontier.add((nx, ny))
                if pix[nx, ny] != 0:
                    band.add((nx, ny))
        frontier = next_frontier
    return band


def remove_white_matte_fringe(
    image: Image.Image,
    *,
    radius: int,
    min_luminance: int,
) -> Image.Image:
    """Undo white-background antialiasing around the cutout edge."""
    rgba = image.convert("RGBA")
    pix = rgba.load()
    for x, y in edge_band_pixels(rgba, radius):
        red, green, blue, alpha = pix[x, y]
        if alpha == 0:
            continue
        luminance = round(0.2126 * red + 0.7152 * green + 0.0722 * blue)
        if luminance < min_luminance:
            continue

        estimated_alpha = max(0, min(255, 255 - min(red, green, blue)))
        if estimated_alpha <= 8:
            pix[x, y] = (0, 0, 0, 0)
            continue

        alpha_f = estimated_alpha / 255
        unmatted = []
        for channel in (red, green, blue):
            value = round((channel - 255 * (1 - alpha_f)) / alpha_f)
            unmatted.append(max(0, min(255, value)))
        pix[x, y] = (unmatted[0], unmatted[1], unmatted[2], estimated_alpha)
    return clear_transparent_rgb(rgba)


def expanded_bbox(frames: list[Image.Image], padding: int) -> tuple[int, int, int, int]:
    boxes = [frame.getbbox() for frame in frames]
    boxes = [box for box in boxes if box is not None]
    if not boxes:
        return (0, 0, frames[0].width, frames[0].height)
    left = max(0, min(box[0] for box in boxes) - padding)
    top = max(0, min(box[1] for box in boxes) - padding)
    right = min(frames[0].width, max(box[2] for box in boxes) + padding)
    bottom = min(frames[0].height, max(box[3] for box in boxes) + padding)
    return (left, top, right, bottom)


def fit_to_cell(
    frame: Image.Image,
    crop_box: tuple[int, int, int, int],
    *,
    sprite_max_width: int,
    sprite_max_height: int,
) -> Image.Image:
    cropped = frame.crop(crop_box)
    scale = min(sprite_max_width / cropped.width, sprite_max_height / cropped.height)
    target = (max(1, round(cropped.width * scale)), max(1, round(cropped.height * scale)))
    sprite = cropped.resize(target, Image.Resampling.LANCZOS)
    cell = Image.new("RGBA", (CELL_WIDTH, CELL_HEIGHT), (0, 0, 0, 0))
    left = (CELL_WIDTH - sprite.width) // 2
    top = (CELL_HEIGHT - sprite.height) // 2
    cell.alpha_composite(sprite, (left, top))
    return clear_transparent_rgb(cell)


def alpha_bbox_center(image: Image.Image) -> tuple[float, float]:
    bbox = image.getbbox()
    if bbox is None:
        return (image.width / 2, image.height / 2)
    return ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2)


def translate_frame(image: Image.Image, dx: float, dy: float) -> Image.Image:
    rgba = image.convert("RGBA")
    translated = rgba.transform(
        rgba.size,
        Image.Transform.AFFINE,
        (1, 0, -dx, 0, 1, -dy),
        resample=Image.Resampling.BICUBIC,
        fillcolor=(0, 0, 0, 0),
    )
    return clear_transparent_rgb(translated)


def load_opencv() -> tuple[object, object] | None:
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return None
    return cv2, np


def opencv_flow_frame(current: Image.Image, following: Image.Image, ratio: float) -> Image.Image:
    loaded = load_opencv()
    if loaded is None:
        raise RuntimeError("OpenCV is not available")
    cv2, np = loaded
    current_arr = np.array(current.convert("RGBA"), dtype=np.uint8)
    following_arr = np.array(following.convert("RGBA"), dtype=np.uint8)
    current_gray = cv2.cvtColor(current_arr, cv2.COLOR_RGBA2GRAY)
    following_gray = cv2.cvtColor(following_arr, cv2.COLOR_RGBA2GRAY)
    forward = cv2.calcOpticalFlowFarneback(
        current_gray,
        following_gray,
        None,
        0.5,
        3,
        15,
        3,
        5,
        1.2,
        0,
    )
    backward = cv2.calcOpticalFlowFarneback(
        following_gray,
        current_gray,
        None,
        0.5,
        3,
        15,
        3,
        5,
        1.2,
        0,
    )
    height, width = current_gray.shape
    grid_x, grid_y = np.meshgrid(np.arange(width), np.arange(height))
    current_map_x = (grid_x - forward[..., 0] * ratio).astype(np.float32)
    current_map_y = (grid_y - forward[..., 1] * ratio).astype(np.float32)
    following_map_x = (grid_x - backward[..., 0] * (1 - ratio)).astype(np.float32)
    following_map_y = (grid_y - backward[..., 1] * (1 - ratio)).astype(np.float32)
    warped_current = cv2.remap(
        current_arr,
        current_map_x,
        current_map_y,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )
    warped_following = cv2.remap(
        following_arr,
        following_map_x,
        following_map_y,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )
    blended = (
        warped_current.astype(np.float32) * (1 - ratio)
        + warped_following.astype(np.float32) * ratio
    )
    return clear_transparent_rgb(Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), "RGBA"))


def automatic_interpolate_factor(frame_count: int) -> int:
    if frame_count >= MAX_ROW_FRAME_COUNT or frame_count < 2:
        return 1
    return max(1, (MAX_ROW_FRAME_COUNT - 2) // (frame_count - 1) + 1)


def resolve_interpolation_method(method: str, factor: int) -> str:
    if factor <= 1:
        return "none"
    if method == "auto":
        return "opencv" if load_opencv() is not None else "shift"
    return method


def interpolate_frames(
    frames: list[Image.Image],
    factor: int,
    method: str,
) -> list[Image.Image]:
    if factor <= 1 or len(frames) < 2:
        return frames

    interpolated: list[Image.Image] = []
    for index in range(len(frames) - 1):
        current = frames[index].convert("RGBA")
        following = frames[index + 1].convert("RGBA")
        interpolated.append(current)
        current_center = alpha_bbox_center(current)
        following_center = alpha_bbox_center(following)
        for step in range(1, factor):
            ratio = step / factor
            if method == "opencv":
                tween = opencv_flow_frame(current, following, ratio)
            elif method == "blend":
                tween = Image.blend(current, following, ratio)
            else:
                dx = (following_center[0] - current_center[0]) * ratio
                dy = (following_center[1] - current_center[1]) * ratio
                tween = translate_frame(current, dx, dy)
            interpolated.append(clear_transparent_rgb(tween))
    interpolated.append(frames[-1].convert("RGBA"))
    return interpolated


def sample_indices(total: int, count: int) -> list[int]:
    if total <= 0:
        raise ValueError("GIF contains no frames")
    if count == 1:
        return [0]
    return [round(index * (total - 1) / (count - 1)) for index in range(count)]


def can_read(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            handle.read(1)
    except OSError:
        return False
    return True


def copy_with_finder(source: Path, destination_dir: Path) -> Path:
    destination_dir.mkdir(parents=True, exist_ok=True)
    script = (
        f'set src to POSIX file "{source}" as alias\n'
        f'set dstFolder to POSIX file "{destination_dir}" as alias\n'
        'tell application "Finder" to duplicate src to dstFolder replacing yes\n'
    )
    subprocess.run(["osascript", "-e", script], check=True)
    copied = destination_dir / source.name
    if not copied.is_file():
        raise RuntimeError(f"Finder copy did not produce {copied}")
    return copied


def accessible_source(source: Path, run_dir: Path, allow_finder_copy: bool) -> Path:
    source = source.expanduser().resolve()
    if can_read(source):
        return source
    if not allow_finder_copy:
        raise SystemExit(f"Cannot read source GIF: {source}")
    try:
        copied = copy_with_finder(source, run_dir / "source")
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(
            f"Cannot read source GIF directly and Finder copy failed: {source}\n{exc}"
        ) from exc
    if not can_read(copied):
        raise SystemExit(f"Copied source is still unreadable: {copied}")
    return copied


def write_frames(
    source: Path,
    frames_root: Path,
    *,
    background_threshold: int,
    fringe_radius: int,
    fringe_min_luminance: int,
    sprite_max_width: int,
    sprite_max_height: int,
    interpolate_factor: int,
    interpolate_method: str,
) -> dict[str, object]:
    frames_root.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as opened:
        source_frames = [frame.copy().convert("RGBA") for frame in ImageSequence.Iterator(opened)]
        durations = [
            frame.info.get("duration", opened.info.get("duration", 80))
            for frame in ImageSequence.Iterator(opened)
        ]

    if not source_frames:
        raise SystemExit(f"GIF contains no frames: {source}")

    keyed_frames = [
        remove_white_matte_fringe(
            remove_connected_white_background(frame, background_threshold),
            radius=fringe_radius,
            min_luminance=fringe_min_luminance,
        )
        for frame in source_frames
    ]
    crop_box = expanded_bbox(keyed_frames, padding=3)
    fitted_frames = [
        fit_to_cell(
            frame,
            crop_box,
            sprite_max_width=sprite_max_width,
            sprite_max_height=sprite_max_height,
        )
        for frame in keyed_frames
    ]
    requested_interpolate_factor = interpolate_factor
    actual_interpolate_factor = (
        automatic_interpolate_factor(len(fitted_frames))
        if interpolate_factor == 0
        else max(1, interpolate_factor)
    )
    actual_interpolate_method = resolve_interpolation_method(
        interpolate_method,
        actual_interpolate_factor,
    )
    sampled_source_frames = interpolate_frames(
        fitted_frames,
        actual_interpolate_factor,
        actual_interpolate_method,
    )

    rows = []
    for state, frame_count in ROW_SPECS:
        state_dir = frames_root / state
        state_dir.mkdir(parents=True, exist_ok=True)
        indices = sample_indices(len(sampled_source_frames), frame_count)
        files = []
        for output_index, source_index in enumerate(indices):
            output = state_dir / f"{output_index:02d}.png"
            sampled_source_frames[source_index].save(output)
            files.append(str(output))
        rows.append(
            {
                "state": state,
                "frame_count": frame_count,
                "method": "components",
                "source_indices": indices,
                "files": files,
            }
        )

    manifest: dict[str, object] = {
        "source": str(source),
        "source_frame_count": len(source_frames),
        "interpolated_frame_count": len(sampled_source_frames),
        "source_size": list(source_frames[0].size),
        "source_durations_ms": durations,
        "interpolation": {
            "requested_factor": requested_interpolate_factor,
            "actual_factor": actual_interpolate_factor,
            "requested_method": interpolate_method,
            "actual_method": actual_interpolate_method,
            "auto_trigger_frame_threshold": MAX_ROW_FRAME_COUNT,
        },
        "downsampling": {
            "method": "uniform-per-row-sampling",
            "reason": "Codex pet rows have fixed frame counts; extra source frames are sampled into each row's required frame count.",
        },
        "background_removal": {
            "method": "border-connected-white-plus-white-matte-fringe-removal",
            "threshold": background_threshold,
            "fringe_radius": fringe_radius,
            "fringe_min_luminance": fringe_min_luminance,
        },
        "cell_size": [CELL_WIDTH, CELL_HEIGHT],
        "sprite_max_size": [sprite_max_width, sprite_max_height],
        "crop_box": list(crop_box),
        "rows": rows,
    }
    (frames_root / "frames-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def hatch_pet_dir(arg: str | None) -> Path:
    if arg:
        path = Path(arg).expanduser().resolve()
    else:
        home = Path.home()
        # Keep CODEX_HOME support without importing os into global setup.
        import os

        codex_home = Path(os.environ.get("CODEX_HOME", str(home / ".codex")))
        path = codex_home / "skills" / "hatch-pet"
    if not (path / "SKILL.md").is_file():
        raise SystemExit(f"hatch-pet skill not found: {path}")
    return path


def run_command(command: list[str]) -> None:
    subprocess.run(command, check=True)


def run_hatch_pet_pipeline(run_dir: Path, hatch_dir: Path) -> None:
    scripts = hatch_dir / "scripts"
    frames_root = run_dir / "frames"
    final_dir = run_dir / "final"
    qa_dir = run_dir / "qa"
    previews_dir = qa_dir / "previews"
    final_dir.mkdir(parents=True, exist_ok=True)
    qa_dir.mkdir(parents=True, exist_ok=True)

    py = sys.executable
    run_command(
        [
            py,
            str(scripts / "inspect_frames.py"),
            "--frames-root",
            str(frames_root),
            "--json-out",
            str(qa_dir / "review.json"),
            "--require-components",
        ]
    )
    run_command(
        [
            py,
            str(scripts / "compose_atlas.py"),
            "--frames-root",
            str(frames_root),
            "--output",
            str(final_dir / "spritesheet.png"),
            "--webp-output",
            str(final_dir / "spritesheet.webp"),
        ]
    )
    run_command(
        [
            py,
            str(scripts / "validate_atlas.py"),
            str(final_dir / "spritesheet.webp"),
            "--json-out",
            str(final_dir / "validation.json"),
        ]
    )
    run_command(
        [
            py,
            str(scripts / "make_contact_sheet.py"),
            str(final_dir / "spritesheet.webp"),
            "--output",
            str(qa_dir / "contact-sheet.png"),
        ]
    )
    run_command(
        [
            py,
            str(scripts / "render_animation_previews.py"),
            "--frames-root",
            str(frames_root),
            "--output-dir",
            str(previews_dir),
        ]
    )


def package_pet(
    run_dir: Path,
    *,
    pet_id: str,
    display_name: str,
    description: str,
    pets_root: Path,
    force: bool,
) -> Path:
    pet_dir = pets_root.expanduser().resolve() / pet_id
    if pet_dir.exists() and not force:
        raise SystemExit(f"Pet package already exists, rerun with --force to overwrite: {pet_dir}")
    pet_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(run_dir / "final" / "spritesheet.webp", pet_dir / "spritesheet.webp")
    pet_json = {
        "id": pet_id,
        "displayName": display_name,
        "description": description,
        "spritesheetPath": "spritesheet.webp",
    }
    (pet_dir / "pet.json").write_text(
        json.dumps(pet_json, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return pet_dir


def default_run_dir(pet_id: str) -> Path:
    today = datetime.now().strftime("%Y%m%d")
    return Path(tempfile.gettempdir()) / f"codex-{today}-gif-to-pet-{pet_id}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Absolute or relative path to the source GIF.")
    parser.add_argument("--pet-id", help="Package id. Defaults to a slug from the GIF filename.")
    parser.add_argument("--display-name", help="Human-facing pet name. Defaults to the pet id.")
    parser.add_argument(
        "--description",
        default="Single-GIF converted pet; the same source animation is reused across all Codex pet states.",
    )
    parser.add_argument("--run-dir", help="Working directory. Defaults under the system temporary directory.")
    parser.add_argument("--pets-root", help="Output pets root. Defaults to ${CODEX_HOME:-$HOME/.codex}/pets.")
    parser.add_argument("--hatch-pet-dir", help="Path to installed hatch-pet skill directory.")
    parser.add_argument("--background-threshold", type=int, default=232)
    parser.add_argument("--fringe-radius", type=int, default=3)
    parser.add_argument("--fringe-min-luminance", type=int, default=72)
    parser.add_argument("--sprite-max-width", type=int, default=DEFAULT_SPRITE_MAX_WIDTH)
    parser.add_argument("--sprite-max-height", type=int, default=DEFAULT_SPRITE_MAX_HEIGHT)
    parser.add_argument(
        "--interpolate-factor",
        type=int,
        default=0,
        help=(
            "Insert in-between frames before state sampling. "
            "0 means auto: interpolate only when source frame count is below the max Codex row frame count."
        ),
    )
    parser.add_argument(
        "--interpolate-method",
        choices=("auto", "opencv", "shift", "blend"),
        default="auto",
        help="Interpolation method. auto uses OpenCV if available, otherwise shift.",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite an existing pet package.")
    parser.add_argument(
        "--no-finder-copy",
        action="store_true",
        help="Disable macOS Finder fallback for protected source locations.",
    )
    args = parser.parse_args()

    import os

    source_arg = Path(args.source)
    pet_id = slugify(args.pet_id or source_arg.stem)
    display_name = args.display_name or pet_id
    run_dir = Path(args.run_dir).expanduser().resolve() if args.run_dir else default_run_dir(pet_id)
    pets_root = (
        Path(args.pets_root).expanduser().resolve()
        if args.pets_root
        else Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "pets"
    )

    if run_dir.exists() and args.force:
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    source = accessible_source(source_arg, run_dir, allow_finder_copy=not args.no_finder_copy)
    hatch_dir = hatch_pet_dir(args.hatch_pet_dir)
    manifest = write_frames(
        source,
        run_dir / "frames",
        background_threshold=args.background_threshold,
        fringe_radius=args.fringe_radius,
        fringe_min_luminance=args.fringe_min_luminance,
        sprite_max_width=args.sprite_max_width,
        sprite_max_height=args.sprite_max_height,
        interpolate_factor=max(0, args.interpolate_factor),
        interpolate_method=args.interpolate_method,
    )
    run_hatch_pet_pipeline(run_dir, hatch_dir)
    pet_dir = package_pet(
        run_dir,
        pet_id=pet_id,
        display_name=display_name,
        description=args.description,
        pets_root=pets_root,
        force=args.force,
    )

    summary = {
        "ok": True,
        "pet_id": pet_id,
        "display_name": display_name,
        "source_gif": str(source),
        "source_frame_count": manifest["source_frame_count"],
        "interpolated_frame_count": manifest["interpolated_frame_count"],
        "run_dir": str(run_dir),
        "package": str(pet_dir),
        "pet_json": str(pet_dir / "pet.json"),
        "spritesheet": str(pet_dir / "spritesheet.webp"),
        "validation": str(run_dir / "final" / "validation.json"),
        "contact_sheet": str(run_dir / "qa" / "contact-sheet.png"),
        "preview_dir": str(run_dir / "qa" / "previews"),
        "note": "single GIF frames reused across all pet states; no image generation used",
    }
    (run_dir / "qa" / "run-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
