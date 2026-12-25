"""Layout of the core. geom: layers and vias. devices: PDK device cells made by Magic.
switch: transmission gates and the shared row frame. logic: CMOS rows with a small
channel router. dut: test device placement. core: the whole array.

klayout.db assembles and routes. Magic and Netgen check the result
(scripts/check_layout.py)."""


class LayoutError(ValueError):
    """The configuration asks for something this layout generator does not draw."""
