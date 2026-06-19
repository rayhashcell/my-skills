---
name: gif-to-pet
description: Convert a single animated GIF into a Codex-compatible pet package without generating new images. Use when the user provides a .gif and wants a pet.json plus spritesheet.webp, accepts reusing the same GIF motion across all Codex pet states, needs low-frame GIFs automatically interpolated, needs high-frame GIFs downsampled into the fixed Codex pet atlas, or asks to repair GIF-derived pet transparency/fringing while still relying on hatch-pet validation and packaging constraints.
---

# GIF To Pet

## Overview

Convert one source GIF into a Codex pet by reusing sampled GIF frames across every required pet state. Do not call image generation for this workflow.

This skill depends on the installed `hatch-pet` skill for the Codex pet contract and deterministic QA. Before executing a conversion, read:

```text
${CODEX_HOME:-$HOME/.codex}/skills/hatch-pet/SKILL.md
```

Use this skill only when the user accepts the core limitation: one GIF means all state rows reuse the same source motion, so `idle`, `running`, `waving`, `jumping`, `review`, and other states will not have semantically distinct actions.

## Workflow

1. Confirm the input GIF path and pet id/display name. If omitted, infer a lowercase hyphenated pet id from the GIF filename.
2. Create or allow the script to create a run directory under the system temporary directory.
3. From this skill directory, run `scripts/gif_to_pet.py` with the GIF path, pet id, display name, and `--force` only when overwriting an existing pet is intended.
4. Inspect the generated contact sheet and, when needed, the preview GIFs.
5. Report the installed package path plus the QA paths.

Preferred command:

```bash
python scripts/gif_to_pet.py \
  --source /path/to/input.gif \
  --pet-id my-pet \
  --display-name "My Pet" \
  --force
```

The script writes by default to:

```text
${CODEX_HOME:-$HOME/.codex}/pets/<pet-id>/
  pet.json
  spritesheet.webp
```

It also writes QA artifacts under the run directory:

```text
run/
  frames/
  final/spritesheet.webp
  final/validation.json
  qa/contact-sheet.png
  qa/previews/*.gif
  qa/review.json
  qa/run-summary.json
```

## Implementation Rules

- Do not generate or redraw new character art.
- Use the bundled `scripts/gif_to_pet.py` for GIF frame extraction, white-background removal, white-matte fringe cleanup, frame fitting, state sampling, and packaging.
- Use installed `hatch-pet/scripts` for `inspect_frames.py`, `compose_atlas.py`, `validate_atlas.py`, `make_contact_sheet.py`, and `render_animation_previews.py`.
- Preserve the `hatch-pet` atlas contract: `1536x1872` WebP/PNG, `192x208` cells, 9 rows, transparent unused cells, no transparent RGB residue.
- Preserve Codex pet's fixed row frame counts: `idle=6`, `running-right=8`, `running-left=8`, `waving=4`, `jumping=5`, `failed=8`, `waiting=6`, `running=6`, `review=6`. Total used cells: 57.
- If the source GIF has fewer than 8 frames, interpolate before state sampling. The script's default `--interpolate-factor 0 --interpolate-method auto` does this automatically.
- In `auto` interpolation mode, use OpenCV optical-flow interpolation when `cv2` and `numpy` are available. Otherwise fall back to `shift` interpolation, which moves the sprite between alpha-bbox centers and avoids crossfade ghosting.
- If the source GIF has 8 or more frames, do not keep every source frame. The final atlas cannot expand, so uniformly downsample per row into that row's fixed frame count.
- Treat validation errors as blockers. Treat visible white halos, edge residue, broken transparency, or clipped sprites as blockers even if structural validation passes.
- If macOS blocks reading a file under `Downloads`, let the script use Finder-copy fallback or ask the user to copy the GIF into the run directory.

## Frame Count Rules

Default behavior is automatic:

```bash
python scripts/gif_to_pet.py \
  --source /path/to/input.gif \
  --pet-id my-pet \
  --display-name "My Pet" \
  --force
```

For low-frame GIFs, the script expands the source frame sequence first, then samples the fixed 4/5/6/8-frame pet rows from the smoother sequence. This does not change the final Codex atlas row/frame counts.

For high-frame GIFs, the script samples uniformly into each required row length. This is the correct behavior because Codex App will not play more than the fixed per-row frame count from the atlas.

Override only when QA shows a problem:

```bash
--interpolate-factor 2 --interpolate-method shift
```

Use `--interpolate-method opencv` to require optical-flow interpolation; if OpenCV is unavailable, the script falls back to `shift` in `auto` mode. Avoid `--interpolate-method blend` unless visible crossfade ghosting is acceptable.

## Common Repairs

For white jagged edges or halos after background removal, rerun with stricter options:

```bash
python scripts/gif_to_pet.py \
  --source /path/to/input.gif \
  --pet-id my-pet \
  --display-name "My Pet" \
  --background-threshold 225 \
  --fringe-radius 4 \
  --force
```

Use a lower `--background-threshold` to remove more near-white connected background. Use a higher `--fringe-radius` to decontaminate a wider antialiasing band.

If the sprite loses pale internal details, raise `--background-threshold` or lower `--fringe-radius`; the background remover only removes edge-connected white pixels, but aggressive fringe cleanup can still affect pale art near the silhouette edge.
