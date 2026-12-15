"""Generate a small terminal GIF for the README.

The demo uses the synthetic sample generator and never includes real data.
Pillow is only needed for maintainers regenerating the GIF:

    pip install pillow
    python examples/make_terminal_gif.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_GIF = ROOT / "docs" / "demo-terminal.gif"

WIDTH = 960
HEIGHT = 320
PADDING = 28
HEADER_HEIGHT = 44
LINE_HEIGHT = 28

BG = (13, 17, 23)
HEADER_BG = (22, 27, 34)
TEXT = (201, 209, 217)
MUTED = (139, 148, 158)
GREEN = (63, 185, 80)
BLUE = (88, 166, 255)
RED = (255, 95, 86)
YELLOW = (255, 189, 46)


def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "C:/Windows/Fonts/consola.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def run_demo() -> list[str]:
    """Run the real CLI and normalize only temporary absolute paths."""
    sample = ROOT / "examples" / "sample-sensitive.pdf"
    subprocess.run(
        [sys.executable, str(ROOT / "examples" / "create_sample.py")],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    with tempfile.TemporaryDirectory(prefix="pdf-redact-gif-") as temp_name:
        temp_dir = Path(temp_name)
        output = temp_dir / "sample-redacted.pdf"
        report = temp_dir / "report.json"
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "local_pdf_redaction",
                str(sample),
                "-o",
                str(output),
                "--report",
                str(report),
                "--lang",
                "en",
                "--force",
            ],
            cwd=ROOT,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

        lines = result.stdout.splitlines()
        replacements = {
            str(sample): "sample-sensitive.pdf",
            str(output): "sample-redacted.pdf",
            str(report): "report.json",
        }
        normalized: list[str] = []
        for line in lines:
            for old, new in replacements.items():
                line = line.replace(old, new)
            normalized.append(line)

    # Generated PDFs and reports are ignored by Git; remove the sample too.
    sample.unlink(missing_ok=True)
    return normalized


def render_frame(
    font: ImageFont.ImageFont,
    command_font: ImageFont.ImageFont,
    typed_command: str,
    output_lines: list[str],
    show_cursor: bool = True,
) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(image)

    draw.rectangle((0, 0, WIDTH, HEADER_HEIGHT), fill=HEADER_BG)
    for index, color in enumerate((RED, YELLOW, GREEN)):
        x = PADDING + index * 22
        draw.ellipse((x, 16, x + 12, 28), fill=color)

    title = "pdf-redact — local-first true redaction"
    title_bbox = draw.textbbox((0, 0), title, font=font)
    title_width = title_bbox[2] - title_bbox[0]
    draw.text(
        ((WIDTH - title_width) // 2, 14),
        title,
        font=font,
        fill=MUTED,
    )

    y = HEADER_HEIGHT + 24
    draw.text((PADDING, y), "$", font=command_font, fill=GREEN)
    command_x = PADDING + 24
    draw.text(
        (command_x, y),
        typed_command,
        font=command_font,
        fill=TEXT,
    )

    if show_cursor:
        command_width = draw.textlength(typed_command, font=command_font)
        cursor_x = command_x + command_width + 2
        draw.rectangle(
            (cursor_x, y + 3, cursor_x + 10, y + 23),
            fill=BLUE,
        )

    y += LINE_HEIGHT + 8
    for line in output_lines:
        color = TEXT
        if line.startswith("[i]"):
            color = BLUE
        elif line.startswith("[!]"):
            color = YELLOW
        elif "saved" in line.lower():
            color = GREEN
        draw.text((PADDING, y), line, font=font, fill=color)
        y += LINE_HEIGHT

    return image


def build_gif(output_lines: list[str]) -> None:
    font = load_font(18)
    command_font = load_font(18, bold=True)
    command = (
        "pdf-redact sample-sensitive.pdf "
        "-o sample-redacted.pdf --report report.json"
    )

    frames: list[Image.Image] = []
    durations: list[int] = []

    def add(frame: Image.Image, duration_ms: int) -> None:
        frames.append(frame)
        durations.append(duration_ms)

    # Typing animation.
    for length in range(0, len(command) + 1):
        add(
            render_frame(font, command_font, command[:length], []),
            28 if length < len(command) else 650,
        )

    # Output appears line by line.
    visible: list[str] = []
    for line in output_lines:
        visible.append(line)
        add(render_frame(font, command_font, command, visible), 520)

    # Hold the completed terminal state without the input cursor.
    add(
        render_frame(
            font,
            command_font,
            command,
            visible,
            show_cursor=False,
        ),
        3200,
    )

    OUTPUT_GIF.parent.mkdir(parents=True, exist_ok=True)
    first, rest = frames[0], frames[1:]
    first.save(
        OUTPUT_GIF,
        save_all=True,
        append_images=rest,
        duration=durations,
        loop=0,
        optimize=True,
        disposal=2,
    )
    print(OUTPUT_GIF)


def main() -> None:
    output_lines = run_demo()
    build_gif(output_lines)


if __name__ == "__main__":
    main()
