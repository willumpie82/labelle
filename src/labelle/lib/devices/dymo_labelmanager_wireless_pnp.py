from __future__ import annotations

import math

from labelle.lib.devices.dymo_labeler import DymoLabeler, DymoLabelerFunctions


class DymoLabelManagerWirelessPnPFunctions(DymoLabelerFunctions):
    """Protocol quirks specific to the LabelManager Wireless PnP.

    This model's actual print resolution is meaningfully higher than the
    shared 180 DPI (~7.09 px/mm) assumption the base protocol class uses,
    which was calibrated against other, already-confirmed models. Using it
    here produces an undersized canvas -- text renders correctly centered
    within it, but that canvas only covers part of the physical tape, so
    the print lands flush against one edge instead of centered on the tape.

    ~10.5 px/mm was measured three independent, agreeing ways on real
    hardware: a printed calibration bar's physical width for a known pixel
    count, the tape distance covered by a fixed 200-line print batch, and
    the canvas height that visually filled a 24mm tape edge-to-edge. See
    <PR link> for the full writeup, including a decoded USB capture of
    DYMO's own Windows software confirming the same resolution.
    """

    PIXELS_PER_MM = 10.5

    @classmethod
    def _max_bytes_per_line(cls, tape_size_mm: int) -> int:
        return math.ceil(tape_size_mm * cls.PIXELS_PER_MM / 8)


class DymoLabelManagerWirelessPnP(DymoLabeler):
    """DYMO LabelManager Wireless PnP (product IDs 0x1007 / 0x1008).

    A handheld D1-tape label maker whose USB descriptors, and therefore
    which interface labelle talks over, differ depending on device state:
    0x1007 exposes only a HID interface; 0x1008 (seen after certain power
    cycles/battery states) additionally exposes a real USB Printer-class
    interface, which labelle's device setup already prefers when present.
    Both were confirmed working with the fixes in this class.
    """

    PRODUCT_IDS = (0x1007, 0x1008)

    # The datasheet lists 24mm as a supported D1 cassette width for this
    # model; the base class's list tops out at 19mm.
    SUPPORTED_TAPE_SIZES_MM = (24, 19, 12, 9, 6)

    _FUNCTIONS_CLASS = DymoLabelManagerWirelessPnPFunctions

    @property
    def labeler_margin_px(self) -> tuple[float, float]:
        # The base class's horizontal margin uses the shared, uncalibrated
        # PIXELS_PER_MM (see DymoLabelManagerWirelessPnPFunctions' docstring
        # for why that's wrong for this model): converted at that scale, the
        # real 8.1mm print-head-to-cutter gap becomes too few pixels, and
        # part of the printed content is left un-cut, still on the spool
        # side. Convert at this model's own calibrated resolution instead.
        #
        # LABELER_PRINT_HEAD_HEIGHT_MM separately models a print head
        # narrower than the loaded tape, with the preview's extra vertical
        # margin representing the blank tape on either side of that
        # fixed-width head. This model's head instead addresses the tape's
        # full width once DymoLabelManagerWirelessPnPFunctions.height_px is
        # used to size the canvas -- there's no separate margin to
        # visualize here.
        horizontal_margin_px = (
            self.minimum_horizontal_margin_mm
            * DymoLabelManagerWirelessPnPFunctions.PIXELS_PER_MM
        )
        return (horizontal_margin_px, 0.0)
