# `twelve-clock-color-reveal` 参数与配置说明

本文件规定 `scripts/render.py` 接受的完整 JSON 参数、输入张数策略、三段时序节拍、错误码与随包字体授权。

## 1. 媒体类型与张数规则

- **仅支持静态图片**（JPEG / PNG / WebP），不适用于视频片段。
- **推荐上传 13 张照片**：`photos[0]` 为中心双描边主图，其余 12 张围成钟面逐格点亮复色。
- **兼容 1～N 任意张数**：少于 13 张时自动变换构图焦点与轻缩放填充钟面与后半段 7 种彩色几何遮罩；多于 13 张时保留 `photos[0]` 为中心主图并均匀分配其余照片覆盖钟面与尾段。

## 2. JSON 字段规范

| 字段 | 类型 | 必填 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `photos` | `string[]` | 是 | — | 1～N 张图片的工作区相对路径（推荐 13 张：`photos[0]` 为中心主照，其余 12 张围成钟面；兼容 1～N 任意张数自动填充）。 |
| `letter` | `string\|string[]` | 否 | 内置柔和英文手写短笺 | 右侧斜体手写信文案（默认纯英文，仅用户明确要求时支持中文兜底，亦兼容 `text`），可用 `\n` 或 `|` 分行，自动换行防越界。 |
| `bg_color` | `string` | 否 | `"#040b04"` | 首段与中段背景底色（默认深邃墨绿 `#040b04`）。 |
| `focus` | `number[][]` | 否 | 自动错位焦点 | 可选每张照片裁切焦点 `[[fx, fy], ...]`（0～1 归一化）。 |
| `audio_mode` | `string` | 否 | `"reference"` | `"reference"` 优先使用 `bgm_path` 或随包参考音轨，无音轨文件时输出干净无声 MP4（`-an`）；`"mute"` 强制静音。 |
| `bgm_path` | `string` | 否 | `null` | 可选本地背景音乐工作区相对路径（支持 `.m4a` / `.mp3` / `.wav`）。 |

## 3. 三段时序与精准节拍表（严格还原 `live` 规格）

- **输出规格**：`1280×720`（16:9），`30 fps`，`440` 帧（`14.667` 秒），H.264 `yuv420p`。
- **首段时钟复色（`0.00s – 6.79s`）**：12 格钟面缩略图依次复色精准节拍（秒）：
  `0.16, 0.42, 0.75, 1.08, 1.42, 1.75, 2.42, 3.33, 4.00, 4.83, 5.67, 6.50`
- **中段收拢（`6.79s – 8.66s`）**：三次平滑曲线（cubic ease-in-out，持续 `1.85s`）将 12 格彩照收拢至双描边圆角中心框并自然切入全屏。
- **尾段 7 段全屏几何复色（`8.66s – 14.67s`）**：切点依次为 `9.52, 10.42, 11.33, 12.16, 13.00, 13.83` 秒，依次执行：
  1. 平移方窗（Sliding Square Window）
  2. 横向展开（Horizontal Split Expand）
  3. 斜带扫过（Diagonal Ribbon Sweep）
  4. 径向圆扩（Radial Circle Expand）
  5. 虹膜收缩（Iris Contract）
  6. 水平带展开（Horizontal Band Reveal）
  7. 满屏绽放（Full Bloom）

## 4. CLI 调用与 stdout 返回

```text
python3 '<包路径>/scripts/render.py' --out 'work_clock_reveal' --config-json '{"photos":["inputs/p1.jpg","inputs/p2.jpg"],"letter":"Twelve quiet frames\nreturning to color."}'
```

成功时 `stdout` 输出单行 JSON：
- 最终唯一视频：`artifact.relative_path`（`outputs/final.mp4`）
- 私下质检图：`qa.keyframes_relative_path`（`work/qa_keyframes.png`，2×3 六帧联系表）

## 5. 错误码与随包字体许可

- `MISSING_PHOTOS` / `FILE_NOT_FOUND` / `INVALID_PHOTO` / `REMOTE_URL_FORBIDDEN`：核对照片投放与工作区相对路径。
- `INVALID_JSON` / `INVALID_CONFIG`：核对 `--config-json` 合法 JSON 语法。
- `FFMPEG_NOT_FOUND` / `FFMPEG_ENCODE_FAILED`：确认沙箱 `ffmpeg` 与可选音频文件格式有效。
- 随包字体 `assets/fonts/LaBelleAurore.ttf`（英文手写主字体）与 `assets/fonts/NotoSansSC-Bold.ttf`（仅在用户明确指定中文文案时的字形兜底）均采用 SIL Open Font License 1.1（完整协议见 `assets/fonts/OFL.txt`）。
