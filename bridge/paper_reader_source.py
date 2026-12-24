"""Private bridge adapter for completed desktop PDF grants.

No HTTP or WebSocket registration lives here. The owner of the authenticated
main window constructs a mount scope; the existing view lifecycle invalidates it.
The native broker calls the pinned reader only on an explicit Read action.
"""
from dataclasses import dataclass
import asyncio
import re

from conversation_preview import LinkedDesktopPdfOrigin, RecordedDesktopPdfOrigin, PreviewUnavailable


@dataclass(frozen=True)
class _VerifiedMainPdfView:
    """Internal constructor inputs come from the actual main/Reader broker.

    main_current and view_current are trusted checks for the same registered
    main and mounted view, not values sent in a browser request. owner comes
    from the authoritative Reader row which opened this view.
    """
    media: str
    owner: tuple | None  # None: opened from a note, which has no conversation behind it.
    main_current: object
    view_current: object

    def current(self):
        try:
            return self.main_current() is True and self.view_current() is True
        except Exception:
            return False


class _RecordedPaperSource:
    def __init__(self, store, view, grant, bound_row):
        self._store, self._view, self._grant = store, view, grant
        self._bound_row = bound_row

    def current(self):
        if not self._view.current():
            return False
        try:
            return self._store.media_context(self._view.media) is self._grant
        except PreviewUnavailable:
            return False

    def matches_preview_media(self, token, grant):
        return token == self._view.media and grant is self._grant

    async def verify_owner(self):
        if not self.current():
            raise PreviewUnavailable('reference_expired')
        origin = self._grant.origin
        # The name is obtained from the originating server-held grant, not
        # from any RPC payload. Ask for a read which starts after this point.
        try:
            row = await self._bound_row(origin.owner[0], not_before=asyncio.get_running_loop().time())
            await asyncio.to_thread(origin.verify, row)
        except Exception:
            raise PreviewUnavailable('reference_expired') from None
        if not self.current():
            raise PreviewUnavailable('reference_expired')

    async def read_saved_pdf(self):
        await self.verify_owner()
        data = await asyncio.to_thread(
            self._store.read_saved_pdf_for_speech, self._view.media,
            current=self.current, sealed_desktop_grant=self._grant,
        )
        await self.verify_owner()
        return data


class _LinkedPaperSource(_RecordedPaperSource):
    """A PDF opened from a note: the note, its link and the file stand in for the record."""

    async def verify_owner(self):
        if not self.current():
            raise PreviewUnavailable('reference_expired')
        try:
            await asyncio.to_thread(self._store.verify_linked_pdf, self._grant)
        except Exception:
            raise PreviewUnavailable('reference_expired') from None
        if not self.current():
            raise PreviewUnavailable('reference_expired')


async def publish_recorded_paper_view(*, store, view, bound_row, publish, withdraw):
    """Give the trusted native broker an owned source, never a raw path.

    publish is the same main window's internal broker adapter. Its opaque
    ticket is a view reference, not permission to fetch any other document.
    This function never reads PDF bytes when only mounting the view.
    """
    if (type(view) is not _VerifiedMainPdfView or not view.current()
            or not isinstance(view.media, str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{32}', view.media)):
        raise PreviewUnavailable('reference_expired')
    grant = store.media_context(view.media)
    origin = grant.origin
    if type(origin) is LinkedDesktopPdfOrigin and view.owner is None:
        source = _LinkedPaperSource(store, view, grant, bound_row)
    elif type(origin) is RecordedDesktopPdfOrigin and origin.owner == view.owner:
        source = _RecordedPaperSource(store, view, grant, bound_row)
    else:
        raise PreviewUnavailable('reference_expired')
    await source.verify_owner()
    ticket = publish(source)
    if not isinstance(ticket, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ticket):
        raise PreviewUnavailable('reference_expired')
    if not source.current():
        withdraw(ticket)
        raise PreviewUnavailable('reference_expired')
    return ticket
