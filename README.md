# twelve-clock-color-reveal (十二格时钟复色)

In-app Agent skill: 16:9 three-phase clock collage & geometric color-reveal video — 12 grayscale thumbnails turning vivid color to exact beats alongside an italic handwritten letter, cubic ease gather inside a double-stroked rounded frame, and 7 fullscreen grayscale-to-color geometric mask reveals (`live`, 1280×720 @ 30fps, 14.67s H.264 MP4).

- **Effect ID**: `b5-live`
- **Output**: MP4 1280×720 @ 30fps, 440 frames (14.67s)
- **In-App Compliant**: 100% offline deterministic rendering (Python stdlib + Pillow + NumPy + ffmpeg), bundled OFL fonts, clean silent MP4 when no BGM is supplied, zero external APIs or runtime downloads.

## Quick Usage

See [SKILL.md](SKILL.md) for the full in-app execution contract and [references/params.md](references/params.md) for all JSON parameters.

```bash
python3 scripts/render.py --out work_clock_reveal --config-json '{"photos":["inputs/p1.jpg","inputs/p2.jpg"],"letter":"Twelve quiet frames\nreturning to color."}'
```

## License

MIT (see [LICENSE](LICENSE); bundled fonts licensed under SIL OFL 1.1 in `assets/fonts/OFL.txt`).
