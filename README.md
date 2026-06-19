# Skills Collection

This directory stores Codex skills, one folder per skill.

## AI Install Metadata

AI tools and installers can treat this repository as a Codex skills repository.

```yaml
codex_skills:
  version: 1
  repository_layout: multi_skill
  installable: true
  skills:
    - name: gif-to-pet
      path: gif-to-pet
      entrypoint: gif-to-pet/SKILL.md
      description: Convert one animated GIF into a Codex-compatible pet package without generating new images.
      dependencies:
        required_python_packages:
          - Pillow
        optional_python_packages:
          - opencv-python
          - numpy
      install_to: ${CODEX_HOME:-$HOME/.codex}/skills/gif-to-pet
```

Generic AI installer behavior:

1. Find each directory listed under `codex_skills.skills[].path`.
2. Verify that `<path>/SKILL.md` exists and has YAML frontmatter with `name` and `description`.
3. Copy the entire skill directory to `${CODEX_HOME:-$HOME/.codex}/skills/<name>`.
4. Do not copy repository-level files unless the installer explicitly wants documentation.
5. Restart Codex after installation so the new skill is loaded.

## Codex Skill Installer

This repository is compatible with Codex `skill-installer` GitHub installs.

Use the repo/path form:

```bash
scripts/install-skill-from-github.py \
  --repo <owner>/<repo> \
  --path gif-to-pet
```

Or use a GitHub tree URL:

```bash
scripts/install-skill-from-github.py \
  --url https://github.com/<owner>/<repo>/tree/main/gif-to-pet
```

If the repository uses a branch other than `main`, pass `--ref <branch-or-tag>` with the repo/path form.

## Skills

- `gif-to-pet`: Convert a single animated GIF into a Codex-compatible pet package without generating new images. It automatically interpolates low-frame GIFs, uniformly downsamples high-frame GIFs into Codex pet's fixed atlas frame counts, reuses the same GIF motion across all pet states, and delegates validation, contact sheets, previews, and package shape to the installed `hatch-pet` skill scripts.

## Layout

Each skill should live in its own folder:

```text
<skills-root>/
  <skill-name>/
    SKILL.md
    agents/openai.yaml
    scripts/
```

Keep normal user documentation in this root `README.md`. Avoid adding `README.md` inside individual skill folders unless there is a strong reason, because Codex skills are primarily driven by `SKILL.md`.
