"""Private WebRTC video from the Studio-owned emulator, without exposing ADB."""

import asyncio
import io
import threading
import time
from fractions import Fraction

import av
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.mediastreams import MediaStreamError


class AndroidTrack(VideoStreamTrack):
    def __init__(self, studio, is_current):
        super().__init__()
        self.studio = studio
        self.is_current = is_current
        self.started = time.monotonic()

    async def recv(self):
        try:
            # PNG capture is deliberately capped for the learning MVP.
            await asyncio.sleep(0.25)
            if not self.is_current():
                raise MediaStreamError
            data = await asyncio.to_thread(self.studio.screen)
            if not self.is_current():
                raise MediaStreamError
            with av.open(io.BytesIO(data), format="png_pipe") as container:
                frame = next(container.decode(video=0))
            frame.pts = int((time.monotonic() - self.started) * 90000)
            frame.time_base = Fraction(1, 90000)
            return frame
        except Exception as exc:
            raise MediaStreamError from exc


class Preview:
    def __init__(self, studio, queue):
        self.studio = studio
        self.queue = queue
        self.loop = asyncio.new_event_loop()
        self.peer = None
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    async def negotiate(self, offer):
        session = self.queue.active()
        if not session or session["state"] != "ready" or not self.studio.owns():
            raise RuntimeError("No ready emulator")
        if self.peer:
            await self.peer.close()
        peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.peer = peer
        try:
            await peer.setRemoteDescription(RTCSessionDescription(offer["sdp"], offer["type"]))

            def is_current():
                active = self.queue.active()
                return bool(active and active["id"] == session["id"] and active["state"] == "ready")

            peer.addTrack(AndroidTrack(self.studio, is_current))
            await peer.setLocalDescription(await peer.createAnswer())
            return {"sdp": peer.localDescription.sdp, "type": peer.localDescription.type}
        except Exception:
            await peer.close()
            raise

    def answer(self, offer):
        if offer.get("type") != "offer" or not isinstance(offer.get("sdp"), str):
            raise ValueError("Expected WebRTC offer")
        future = asyncio.run_coroutine_threadsafe(self.negotiate(offer), self.loop)
        try:
            return future.result(timeout=20)
        except Exception:
            future.cancel()
            raise

    def close(self):
        if self.peer:
            asyncio.run_coroutine_threadsafe(self.peer.close(), self.loop).result(timeout=10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=10)
