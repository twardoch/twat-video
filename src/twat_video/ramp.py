"""Speed ramps and fade in/out, built from ffmpeg `setpts` and `fade`."""
# this_file: src/twat_video/ramp.py

import math
from dataclasses import dataclass
from pathlib import Path

from twat_video.ffmpeg import EVEN_SIZE, CommandResult, count_frames, media_info, render
from twat_video.rates import keep_frames
from twat_video.transform import color_hex, default_output


@dataclass(frozen=True)
class Ramp:
    """Linear speed profile in source frames; speeds are factors (1.0 = normal)."""

    total: int
    start: float
    start_frames: int
    mid: float
    end: float
    end_frames: int

    def __post_init__(self) -> None:
        if min(self.start, self.mid, self.end) <= 0:
            msg = "speeds must be positive"
            raise ValueError(msg)
        if min(self.start_frames, self.end_frames) < 0 or (self.start_frames + self.end_frames > self.total):
            msg = f"ramp frames must fit within the {self.total} source frames"
            raise ValueError(msg)

    @staticmethod
    def _span(speed_from: float, speed_to: float, length: int, x: float) -> float:
        """Output time (in frames) of source offset `x` inside one ramp."""
        if length == 0 or x <= 0:
            return 0.0
        if math.isclose(speed_from, speed_to):
            return x / speed_from
        speed = speed_from + (speed_to - speed_from) * x / length
        return length / (speed_to - speed_from) * math.log(speed / speed_from)

    def time(self, n: float) -> float:
        """Output time, in frames, at which source frame `n` is shown."""
        head = min(n, self.start_frames)
        tail_at = self.total - self.end_frames
        body = max(0.0, min(n, tail_at) - self.start_frames)
        tail = max(0.0, n - tail_at)
        return (
            self._span(self.start, self.mid, self.start_frames, head)
            + body / self.mid
            + self._span(self.mid, self.end, self.end_frames, tail)
        )

    def expression(self) -> str:
        """The same function of `N`, written for ffmpeg's expression language."""

        def span(speed_from: float, speed_to: float, length: int, x: str) -> str:
            if length == 0:
                return "0"
            if math.isclose(speed_from, speed_to):
                return f"{x}/{speed_from:.8g}"
            delta = speed_to - speed_from
            speed = f"{speed_from:.8g}+{delta:.8g}*{x}/{length}"
            return f"{length / delta:.8g}*log(({speed})/{speed_from:.8g})"

        tail_at = self.total - self.end_frames
        head = f"min(N,{self.start_frames})"
        body = f"max(0,min(N,{tail_at})-{self.start_frames})"
        tail = f"max(0,N-{tail_at})"
        return "+".join(
            (
                span(self.start, self.mid, self.start_frames, head),
                f"{body}/{self.mid:.8g}",
                span(self.mid, self.end, self.end_frames, tail),
            )
        )


def fade_filters(frames: int, fadein: int, fadeout: int, in_color: str, out_color: str) -> list[str]:
    """`fade` filters over the first and last frames of a `frames`-long stream."""
    filters = []
    if fadein > 0:
        filters.append(f"fade=t=in:s=0:n={fadein}:color=0x{in_color}")
    if fadeout > 0:
        start = max(0, frames - fadeout)
        filters.append(f"fade=t=out:s={start}:n={fadeout}:color=0x{out_color}")
    return filters


def in_out(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    fadein: int = 0,
    fadeout: int = 0,
    fadein_color: str = "000000",
    fadeout_color: str | None = None,
    start_speed: float = 100,
    start_frames: int = 30,
    mid_speed: float = 100,
    end_speed: float = 100,
    end_frames: int = 30,
    fps: float | None = None,
    mute: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
) -> CommandResult:
    """Fade in/out (lengths in frames) and ramp the speed (percent) at either end.

    Unless muted, the first audio track plays at its original speed and length,
    so it can finish before or after a retimed video. Fade-out uses the fade-in
    colour unless specified separately.
    """
    changes_speed = bool(
        mid_speed != 100  # noqa: PLR2004
        or (start_frames and start_speed != mid_speed)
        or (end_frames and end_speed != mid_speed)
    )
    filters = []
    retimes = changes_speed or fps is not None
    if retimes:
        info = media_info(input_path, exact=True)
        rate, total = fps or info.fps, info.frames
        # On short clips the ending transition takes precedence, as in the source.
        end_frames = min(total, end_frames) if end_speed != mid_speed else 0
        start_frames = min(total - end_frames, start_frames) if start_speed != mid_speed else 0
        ramp = Ramp(
            total, start_speed / 100 if start_frames else 1.0, start_frames, mid_speed / 100,
            end_speed / 100 if end_frames else 1.0, end_frames,
        )  # fmt: skip
        frames = round(ramp.time(total) * rate / info.fps)
        filters += [f"setpts='({ramp.expression()})/{info.fps:.8g}/TB'", f"fps={rate:.8g}"]
    else:
        frames = count_frames(input_path) if fadeout else 0
    in_color = color_hex(fadein_color)
    out_color = in_color if fadeout_color is None else color_hex(fadeout_color)
    filters += fade_filters(frames, fadein, fadeout, in_color, out_color)
    if not filters:
        msg = "nothing to do: give --fadein, --fadeout or a speed ramp"
        raise ValueError(msg)
    args = ["-i", str(input_path), "-map", "0:v:0", "-vf", ",".join([*filters, EVEN_SIZE])]
    output = output_path or default_output(input_path, "_inout")
    codec = "libopus" if Path(output).suffix.lower() == ".webm" else "aac"
    args += ["-an"] if mute else ["-map", "0:a:0?", "-c:a", codec]
    if not retimes:  # the fps filter spaces the frames of a ramp evenly
        args = keep_frames(args, input_path, output)
    return render(args, output, inputs=[input_path], overwrite=overwrite, dry_run=dry_run)
