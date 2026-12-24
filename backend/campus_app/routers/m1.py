"""Compatibility route export pointing to the physically isolated m1_seat module."""

from campus_app.clock import now_local
from campus_app.modules.m1_seat.router import router

__all__ = ["now_local", "router"]
