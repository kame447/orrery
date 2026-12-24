"""Owner-only inherited transport for the recorded PDF speech broker."""
import asyncio
import json
import os
import re
import secrets
import socket
import struct
from dataclasses import dataclass

from conversation_preview import PreviewUnavailable

_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
_MAX = 16 * 1024 * 1024
_TIMEOUT = 8.0


@dataclass
class _Mounted:
    peer: object
    ticket: str
    source: object
    navigated: bool = False


class PaperPrivateControl:
    # The opt-in startup recognizes this contract only after the paired fd is
    # verified; register enforces the observed frame and fresh recorded owner.
    reader_frame_proof = 'owned-recorded-frame-v1'

    def __init__(self):
        self._wire = None
        self._lock = asyncio.Lock()
        self._mount = None
        self._turn = None
        self._lease = None

    @property
    def enabled(self):
        return self._wire is not None

    async def attach(self):
        if os.environ.pop('ORRERY_PAPER_PRIVATE_STDIN', '') != '1':
            return
        sock = None
        try:
            sock = socket.socket(fileno=os.dup(0))
            if sock.family != socket.AF_UNIX or sock.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM:
                raise OSError('not a paired private socket')
            sock.getpeername()
            os.set_inheritable(sock.fileno(), False)
            with open(os.devnull, 'rb') as null:
                os.dup2(null.fileno(), 0)
            sock.setblocking(False)
            self._wire = await asyncio.open_connection(sock=sock)
        except OSError:
            if sock is not None:
                sock.close()

    def drop(self):
        wire, self._wire = self._wire, None
        self._mount = self._turn = self._lease = None
        if wire is not None:
            wire[1].close()

    async def _call(self, request, pdf=b''):
        async with self._lock:
            if self._wire is None:
                raise PreviewUnavailable('reference_expired')
            head = json.dumps(request, separators=(',', ':'), ensure_ascii=True).encode('ascii')
            reader, writer = self._wire

            async def exchange():
                writer.write(struct.pack('!I', len(head)) + head)
                if pdf:
                    writer.write(pdf)
                await writer.drain()
                count = struct.unpack('!I', await reader.readexactly(4))[0]
                if not 1 <= count <= 2048:
                    raise ValueError('invalid private frame')
                reply = json.loads((await reader.readexactly(count)).decode('utf-8'))
                if type(reply) is not dict:
                    raise ValueError('invalid private reply')
                return reply

            try:
                return await asyncio.wait_for(exchange(), _TIMEOUT)
            except asyncio.CancelledError:
                self.drop()
                raise
            except (OSError, ValueError, UnicodeError, EOFError, TimeoutError):
                self.drop()
                raise PreviewUnavailable('reference_expired') from None

    def publish(self, peer, source):
        if not self.enabled or self._mount is not None or source.current() is not True:
            raise PreviewUnavailable('reference_expired')
        ticket = secrets.token_urlsafe(24)
        self._mount = _Mounted(peer, ticket, source)
        return ticket

    def current(self, mounted):
        return self.enabled and self._mount is mounted and mounted.source.current() is True

    def media_witness(self, token, grant):
        mounted = self._mount
        if (mounted is None or not self.current(mounted)
                or not mounted.source.matches_preview_media(token, grant)):
            return None

        def observed():
            # A successful full response/range cannot revive an earlier scope.
            if self.current(mounted) and mounted.source.matches_preview_media(token, grant):
                mounted.navigated = True
        return observed

    async def close(self, peer, ticket=None):
        mounted = self._mount
        if mounted is None or mounted.peer is not peer or (ticket is not None and ticket != mounted.ticket):
            return
        self._mount = self._turn = self._lease = None
        if self.enabled:
            try:
                await self._call({'kind': 'close', 'ticket': mounted.ticket})
            except PreviewUnavailable:
                pass

    async def revoke(self, peer, lease):
        mounted = self._mount
        if mounted is None or mounted.peer is not peer or self._lease != lease:
            return
        self._lease = None
        await self._call({'kind': 'revoke', 'leaseId': lease})

    async def register(self, peer, ticket):
        mounted = self._mount
        if (mounted is None or mounted.peer is not peer or mounted.ticket != ticket
                or not self.current(mounted) or not mounted.navigated
                or self._turn is not None or self._lease is not None):
            raise PreviewUnavailable('reference_expired')
        turn = self._turn = object()
        pinned = None
        try:
            # A GET's owner observation is not permission to start later.
            await asyncio.wait_for(mounted.source.verify_owner(), _TIMEOUT)
            if not self.current(mounted) or self._turn is not turn:
                raise PreviewUnavailable('reference_expired')
            begun = await self._call({'kind': 'begin', 'ticket': ticket})
            epoch = begun.get('turn')
            if (set(begun) != {'kind', 'turn'} or begun['kind'] != 'begun'
                    or not isinstance(epoch, str) or not _ID.fullmatch(epoch) or not self.current(mounted)):
                raise PreviewUnavailable('reference_expired')
            data = await asyncio.wait_for(mounted.source.read_saved_pdf(), _TIMEOUT)
            if (not self.current(mounted) or self._turn is not turn
                    or not isinstance(data, bytes) or not 5 <= len(data) <= _MAX
                    or not data.startswith(b'%PDF-')):
                raise PreviewUnavailable('reference_expired')
            reply = await self._call({'kind': 'pin', 'ticket': ticket, 'turn': epoch, 'size': len(data)}, data)
            candidate = reply.get('leaseId')
            if set(reply) == {'kind', 'leaseId'} and reply['kind'] == 'pinned' and isinstance(candidate, str) and _ID.fullmatch(candidate):
                pinned = candidate
            if pinned is None or not self.current(mounted) or self._turn is not turn:
                raise PreviewUnavailable('reference_expired')
            self._lease = pinned
            return pinned
        except (OSError, ValueError, TimeoutError):
            raise PreviewUnavailable('reference_expired') from None
        finally:
            if self._turn is turn:
                self._turn = None
            if pinned is not None and self._lease != pinned and self.enabled:
                try:
                    await self._call({'kind': 'revoke', 'leaseId': pinned})
                except PreviewUnavailable:
                    pass
