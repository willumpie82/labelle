# === LICENSE STATEMENT ===
# Copyright (c) 2011 Sebastian J. Bronner <waschtl@sbronner.com>
#
# Copying and distribution of this file, with or without modification, are
# permitted in any medium without royalty provided the copyright notice and
# this notice are preserved.
# === END LICENSE STATEMENT ===
from __future__ import annotations

import array
import logging
import math

import usb
from PIL import Image
from usb.core import NoBackendError, USBError

from labelle.lib.constants import ESC, SYN
from labelle.lib.devices.usb_device import UsbDevice, UsbDeviceError
from labelle.lib.utils import mm_to_px

LOG = logging.getLogger(__name__)
POSSIBLE_USB_ERRORS = (UsbDeviceError, NoBackendError, USBError)


class DymoLabelerDetectError(Exception):
    def __init__(self, error: str):
        msg = f"Detection error: {error}"
        super().__init__(msg)


class DymoLabelerPrintError(Exception):
    def __init__(self, error: str):
        msg = f"Print error: {error}"
        super().__init__(msg)


class DymoLabelerFunctions:
    """Create and work with a Dymo LabelManager PnP object.

    This class contains both mid-level and high-level functions. In general,
    the high-level functions should be used. However, special purpose usage
    may require the mid-level functions. That is why they are provided.
    However, they should be well understood before use. Look at the
    high-level functions for help. Each function is marked in its docstring
    with 'HLF' or 'MLF' in parentheses.

    A partial reference of the protocol is the Technical Reference for the
    LabelWriter 450:
    <https://download.dymo.com/dymo/technical-data-sheets/LW%20450%20Series%20Technical%20Reference.pdf>
    """

    # Max number of print lines to send before waiting for a response. This helps
    # to avoid timeouts due to differences between data transfer and
    # printer speeds. I added this because I kept getting "IOError: [Errno
    # 110] Connection timed out" with long labels. Using dev.default_timeout
    # (1000) and the transfer speeds available in the descriptors somewhere, a
    # sensible timeout can also be calculated dynamically.
    _synwait: int | None
    _bytesPerLine: int | None
    _devout: usb.core.Endpoint
    _devin: usb.core.Endpoint

    def __init__(
        self,
        devout: usb.core.Endpoint,
        devin: usb.core.Endpoint,
        tape_size_mm: int,
        synwait: int | None = None,
    ):
        """Initialize the LabelManager object (HLF)."""
        self._cmd: list[int] = []
        self._response = False
        self._bytesPerLine = None
        self._dotTab = 0
        self._maxLines = 200
        self._devout = devout
        self._devin = devin
        self._tape_size_mm = tape_size_mm
        self._synwait = synwait

    @classmethod
    def _max_bytes_per_line(cls, tape_size_mm: int) -> int:
        return int(8 * tape_size_mm / 12)

    @classmethod
    def height_px(cls, tape_size_mm: int):
        return cls._max_bytes_per_line(tape_size_mm) * 8

    def _send_command(self):
        """Send the already built command to the LabelManager (MLF)."""
        if len(self._cmd) == 0:
            return None

        while len(self._cmd) > 0:
            if self._synwait is None:
                cmd_to_send = self._cmd
                cmd_rest = []
            else:
                # Send a status request
                cmdBin = array.array("B", [ESC, ord("A")])
                cmdBin.tofile(self._devout)
                rspBin = self._devin.read(512)
                _ = array.array("B", rspBin).tolist()
                # Ok, we got a response. Now we can send a chunk of data

                # Compute a chunk containing exactly synwait complete lines
                # (or, for the final chunk, however many lines remain): scan
                # for the START of the (synwait+1)-th SYN-delimited line, and
                # use that as the exclusive boundary. Scanning for one SYN
                # too few here previously left the chunk boundary sitting AT
                # the synwait-th SYN itself rather than past it -- for
                # synwait=1 that boundary always landed back on the current
                # position, producing an empty chunk and no progress: an
                # infinite loop, not merely a "chunk of synwait lines" that
                # was actually one line short.
                search_from = 0
                synCount = 0  # Number of complete lines found for this chunk
                pos = len(self._cmd)  # default: no more SYNs, chunk runs to the end
                while synCount < self._synwait:
                    try:
                        search_from = self._cmd.index(SYN, search_from) + 1
                    except ValueError:
                        break
                    synCount += 1
                if synCount == self._synwait:
                    try:
                        pos = self._cmd.index(SYN, search_from)
                    except ValueError:
                        pos = len(self._cmd)
                cmd_to_send = self._cmd[:pos]
                cmd_rest = self._cmd[pos:]
                LOG.debug(
                    f"Sending chunk of {len(cmd_to_send)} bytes ({synCount} lines)"
                )

            # Remove the computed chunk from the command to be processed
            self._cmd = cmd_rest

            # Send the chunk
            cmdBin = array.array("B", cmd_to_send)
            cmdBin.tofile(self._devout)

        self._cmd = []  # This looks redundant.
        if not self._response:
            return None
        self._response = False
        responseBin = self._devin.read(512)
        response = array.array("B", responseBin).tolist()
        return response

    def _reset_command(self) -> None:
        """Remove a partially built command (MLF)."""
        self._cmd = []
        self._response = False

    def _build_command(self, cmd):
        """Add the next instruction to the command (MLF)."""
        self._cmd += cmd

    def _status_request(self) -> None:
        """Set instruction to get the device's status (MLF)."""
        cmd = [ESC, ord("A")]
        self._build_command(cmd)
        self._response = True

    def _dot_tab(self, value, tape_size_mm: int) -> None:
        """Set the bias text height, in bytes (MLF)."""
        if value < 0 or value > self._max_bytes_per_line(tape_size_mm):
            raise ValueError
        if value == self._dotTab:
            return
        cmd = [ESC, ord("B"), value]
        self._build_command(cmd)
        self._dotTab = value
        self._bytesPerLine = None

    def _tape_color(self, value):
        """Set the tape color (MLF)."""
        if value < 0:
            raise ValueError
        cmd = [ESC, ord("C"), value]
        self._build_command(cmd)

    def _bytes_per_line(self, value: int):
        """Set the number of bytes sent in the following lines (MLF)."""
        if value == self._bytesPerLine:
            return
        cmd = [ESC, ord("D"), value]
        self._build_command(cmd)
        self._bytesPerLine = value

    def _cut(self) -> None:
        """Set instruction to trigger cutting of the tape (MLF)."""
        cmd = [ESC, ord("E")]
        self._build_command(cmd)

    def _line(self, value) -> None:
        """Set next printed line (MLF)."""
        self._bytes_per_line(len(value))
        cmd = [SYN, *value]
        self._build_command(cmd)

    def _chain_mark(self, tape_size_mm: int) -> None:
        """Set Chain Mark (MLF)."""
        self._dot_tab(0, tape_size_mm)
        self._bytes_per_line(self._max_bytes_per_line(tape_size_mm))
        self._line([0x99] * self._max_bytes_per_line(tape_size_mm))

    def _skip_lines(self, value) -> None:
        """Set number of lines of white to print (MLF)."""
        if value <= 0:
            raise ValueError
        self._bytes_per_line(0)
        cmd = [SYN] * value
        self._build_command(cmd)

    def _init_label(self) -> None:
        """Set the label initialization sequence (MLF).

        This was in the original dymoprint by S. Bronner but was never invoked.
        (There was a self.initLabel without parentheses.)
        I see no mention of it in the technical reference, so this seems to be
        dead code.
        """
        cmd = [0x00] * 8
        self._build_command(cmd)

    def _get_status(self):
        """Ask for and return the device's status (HLF)."""
        self._status_request()
        return self._send_command()

    def print_label(self, lines: list[list[int]], cut: bool = False):
        """Print the label described by lines.

        Automatically split the label if it's larger than maxLines. `cut` is
        only applied after the final batch.
        """
        while len(lines) > self._maxLines + 1:
            self._raw_print_label(lines[0 : self._maxLines], cut=False)
            del lines[0 : self._maxLines]
        self._raw_print_label(lines, cut=cut)

    def _raw_print_label(self, lines: list[list[int]], cut: bool = False):
        """Print the label described by lines (HLF).

        Each line is trimmed to the byte range that actually contains ink
        and positioned with `_dot_tab`; runs of fully blank lines are sent
        as a single `_skip_lines` call instead of full-width zero bytes.
        This produces the exact same printed image as sending every line at
        full width starting from dot_tab 0 (the previous behavior here),
        just as much less data -- real labels are usually mostly blank
        outside a thin vertical band of actual content. Reverse-engineered
        from a USB capture of DYMO's own software, which relies on this
        encoding rather than ever sending a full-height line; see PR #<TODO>.
        """
        # Here used to be a matrix optimization code that caused problems in issue #87
        self._tape_color(0)
        blank_run = 0
        for line in lines:
            first_ink = next((i for i, b in enumerate(line) if b), None)
            if first_ink is None:
                blank_run += 1
                continue
            if blank_run:
                self._skip_lines(blank_run)
                blank_run = 0
            last_ink = (
                len(line) - 1 - next(i for i, b in enumerate(reversed(line)) if b)
            )
            self._dot_tab(first_ink, self._tape_size_mm)
            self._line(line[first_ink : last_ink + 1])
        if blank_run:
            self._skip_lines(blank_run)
        if cut:
            self._cut()
        self._status_request()
        status = self._get_status()
        LOG.debug(f"Post-send response: {status}")


class DymoLabeler:
    _device: UsbDevice | None
    tape_size_mm: int

    LABELER_DISTANCE_BETWEEN_PRINT_HEAD_AND_CUTTER_MM = 8.1
    LABELER_PRINT_HEAD_HEIGHT_MM = 8.2
    SUPPORTED_TAPE_SIZES_MM = (19, 12, 9, 6)
    DEFAULT_TAPE_SIZE_MM = 12

    # USB product IDs (see constants.SUPPORTED_PRODUCTS) that a subclass
    # handles with device-specific protocol quirks. Looked up by
    # `for_device`; the base class itself declares none, since it's the
    # fallback for any device without a dedicated subclass.
    PRODUCT_IDS: tuple[int, ...] = ()

    # Which DymoLabelerFunctions class implements the wire protocol for this
    # model. A subclass overrides this (not `_functions` directly) so that
    # both `_functions` and `height_px` -- which needs the same protocol
    # class's `_max_bytes_per_line` to compute a model's real canvas size --
    # stay in sync automatically.
    _FUNCTIONS_CLASS: type[DymoLabelerFunctions] = DymoLabelerFunctions

    def __init__(
        self,
        tape_size_mm: int | None = None,
        device: UsbDevice | None = None,
    ):
        if tape_size_mm is None:
            tape_size_mm = self.DEFAULT_TAPE_SIZE_MM
        if tape_size_mm not in self.SUPPORTED_TAPE_SIZES_MM:
            raise ValueError(
                f"Unsupported tape size {tape_size_mm}mm. "
                f"Supported sizes: {self.SUPPORTED_TAPE_SIZES_MM}"
            )
        self.tape_size_mm = tape_size_mm
        self._device = device

    @classmethod
    def for_device(
        cls, device: UsbDevice, tape_size_mm: int | None = None
    ) -> DymoLabeler:
        """Construct the right DymoLabeler subclass for a detected device.

        Falls back to the generic DymoLabeler when no subclass declares this
        device's product ID in PRODUCT_IDS. Assigns `device` through the
        `device` property setter rather than the constructor, so its
        setup()/error-handling still runs here same as any other assignment.
        """
        selected_cls = cls
        for subclass in cls.__subclasses__():
            if device.id_product in subclass.PRODUCT_IDS:
                selected_cls = subclass
                break
        instance = selected_cls(tape_size_mm=tape_size_mm)
        instance.device = device
        return instance

    @property
    def height_px(self):
        return self._FUNCTIONS_CLASS.height_px(self.tape_size_mm)

    @property
    def _functions(self) -> DymoLabelerFunctions:
        assert self._device is not None
        return self._FUNCTIONS_CLASS(
            devout=self._device.devout,
            devin=self._device.devin,
            tape_size_mm=self.tape_size_mm,
            synwait=64,
        )

    @property
    def minimum_horizontal_margin_mm(self):
        return self.LABELER_DISTANCE_BETWEEN_PRINT_HEAD_AND_CUTTER_MM

    @property
    def labeler_margin_px(self) -> tuple[float, float]:
        vertical_margin_mm = max(
            0, (self.tape_size_mm - self.LABELER_PRINT_HEAD_HEIGHT_MM) / 2
        )

        return (
            mm_to_px(self.minimum_horizontal_margin_mm),
            mm_to_px(vertical_margin_mm),
        )

    @property
    def device(self) -> UsbDevice | None:
        return self._device

    @device.setter
    def device(self, device: UsbDevice | None):
        try:
            if device:
                device.setup()
        except UsbDeviceError as e:
            device = None
            LOG.error(e)
        self._device = device

    @property
    def is_ready(self) -> bool:
        return self.device is not None

    def print(
        self,
        bitmap: Image.Image,
        cut: bool = False,
    ) -> None:
        """Print a label bitmap to the detected printer.

        The label bitmap is a PIL image in 1-bit format (mode=1), and pixels with value
        equal to 1 are burned. `cut` sends the tape-cut command after printing;
        defaults to False to preserve existing behavior for callers/devices that
        don't want it (e.g. manual-cut models, or a caller that batches labels).
        """
        # Convert the image to the proper matrix for the dymo labeler object so that
        # rows span the width of the label, and the first row corresponds to the left
        # edge of the label.
        rotated_bitmap = bitmap.transpose(Image.Transpose.ROTATE_270)

        # Convert the image to raw bytes. Pixels along rows are chunked into groups of
        # 8 pixels, and subsequent rows are concatenated.
        stream: bytes = rotated_bitmap.tobytes()

        # Regather the bytes into rows
        stream_row_length = math.ceil(bitmap.height / 8)
        if len(stream) // stream_row_length != bitmap.width:
            raise RuntimeError(
                "An internal problem was encountered while processing the label bitmap!"
            )
        label_rows: list[bytes] = [
            stream[i : i + stream_row_length]
            for i in range(0, len(stream), stream_row_length)
        ]

        # Convert bytes into ints
        label_matrix: list[list[int]] = [
            array.array("B", label_row).tolist() for label_row in label_rows
        ]

        try:
            LOG.debug("Printing label..")
            self._functions.print_label(label_matrix, cut=cut)
            LOG.debug("Done printing.")
            if self._device is not None:
                self._device.dispose()
            LOG.debug("Cleaned up.")
        except POSSIBLE_USB_ERRORS as e:
            raise DymoLabelerPrintError(str(e)) from e
