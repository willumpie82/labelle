from typing import NamedTuple


class RenderContext(NamedTuple):
    height_px: int
    preview_show_margins: bool = True
    background_color: str = "white"
    foreground_color: str = "black"
    # px-per-mm for the tape's cross axis (height), if it differs from the
    # shared PIXELS_PER_MM constant used for the along-tape (width) axis --
    # some models have a genuinely different resolution in each direction.
    # None means "use the shared constant for both axes", the previous
    # (and still the common) behavior.
    vertical_px_per_mm: float | None = None
