"""Compatibility route export pointing to the physically isolated agent_gateway module."""

from campus_app.modules.agent_gateway.router import router

__all__ = ["router"]
