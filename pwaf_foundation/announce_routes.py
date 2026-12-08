"""Expose recent announcements through a read-only, access-controlled feed.

Applications publish through the server-side Announcer API.
"""

from fastapi import APIRouter, Request

from pwaf_foundation.announce import Announcement
from pwaf_foundation.errors import ERROR_RESPONSES


def announce_router() -> APIRouter:
    """Build the optional router for announcement viewers."""
    router = APIRouter()

    @router.get("/api/announcements", response_model=list[Announcement], responses=ERROR_RESPONSES)
    def recent_announcements(request: Request) -> list[Announcement]:
        """Read the latest 50 messages from the past 24 hours, newest first."""
        return request.app.state.announcer.recent()

    return router
