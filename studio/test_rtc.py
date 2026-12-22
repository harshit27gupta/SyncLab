"""Local WebRTC transport test, using synthetic frames rather than Android."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import av
    from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
    from rtc import Preview
except ImportError:
    av = None

from session_queue import SessionQueue


@unittest.skipIf(av is None, "Install requirements-hosted.txt")
class WebRtcTests(unittest.IsolatedAsyncioTestCase):
    async def test_offer_answer_and_video(self):
        # The test deliberately uses only loopback, not host network enumeration.
        with (
            patch("aioice.ice.get_host_addresses", return_value=["127.0.0.1"]),
            tempfile.TemporaryDirectory() as directory,
        ):
            path = Path(directory)
            # Encode a known 64x48 frame; no real APK/device needed for transport checks.
            png = path / "frame.png"
            with av.open(str(png), "w", format="image2") as container:
                stream = container.add_stream("png", rate=1)
                stream.width, stream.height, stream.pix_fmt = 64, 48, "rgb24"
                frame = av.VideoFrame(64, 48, "rgb24")
                for plane in frame.planes:
                    plane.update(bytes(plane.buffer_size))
                for packet in stream.encode(frame):
                    container.mux(packet)
                for packet in stream.encode():
                    container.mux(packet)

            class Device:
                def owns(self):
                    return True

                def screen(self):
                    return png.read_bytes()

            queue = SessionQueue(path / "queue.sqlite")
            ident = queue.enqueue("sample")
            queue.claim()
            queue.transition(ident, "starting", "ready")
            preview = Preview(Device(), queue)
            peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
            received = asyncio.Future()

            @peer.on("track")
            def on_track(track):
                if not received.done():
                    received.set_result(track)

            try:
                peer.addTransceiver("video", direction="recvonly")
                await peer.setLocalDescription(await peer.createOffer())
                offer = {"type": peer.localDescription.type, "sdp": peer.localDescription.sdp}
                answer = await asyncio.to_thread(preview.answer, offer)
                await peer.setRemoteDescription(RTCSessionDescription(**answer))
                track = await asyncio.wait_for(received, 10)
                actual = await asyncio.wait_for(track.recv(), 15)
                self.assertEqual((actual.width, actual.height), (64, 48))
            finally:
                await peer.close()
                preview.close()
