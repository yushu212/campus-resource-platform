"""Public interface between the room screen and the QR encoder."""

from campus_app.modules.m1_seat.qr import MAX_QR_UTF8_BYTES, render_qr_svg

__all__ = ["MAX_QR_UTF8_BYTES", "render_qr_svg"]
