import { useEffect, useRef, useState } from 'react';
import { Button } from './ui.jsx';
import { imageCoordinates } from '../lib/workflow.js';

function gatherIce(peer) {
  if (peer.iceGatheringState === 'complete') return Promise.resolve();
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      peer.removeEventListener('icegatheringstatechange', changed);
      reject(new Error('ICE gathering timed out'));
    }, 10000);
    function changed() {
      if (peer.iceGatheringState === 'complete') {
        clearTimeout(timeout);
        peer.removeEventListener('icegatheringstatechange', changed);
        resolve();
      }
    }
    peer.addEventListener('icegatheringstatechange', changed);
    changed();
  });
}

export default function WebRtcPreview({ studio }) {
  const { status, act, disabled, setError } = studio;
  const video = useRef(null);
  const peerRef = useRef(null);
  const [state, setState] = useState('idle');

  useEffect(() => () => peerRef.current?.close(), []);

  function stop() {
    peerRef.current?.close();
    peerRef.current = null;
    if (video.current) video.current.srcObject = null;
    setState('idle');
  }

  async function connect() {
    stop();
    setState('connecting');
    const peer = new RTCPeerConnection({ iceServers: [] });
    peerRef.current = peer;
    try {
      peer.addTransceiver('video', { direction: 'recvonly' });
      peer.ontrack = ({ track }) => {
        if (peerRef.current === peer && video.current) {
          video.current.srcObject = new MediaStream([track]);
        }
      };
      peer.onconnectionstatechange = () => {
        if (peerRef.current === peer) setState(peer.connectionState);
      };
      await peer.setLocalDescription(await peer.createOffer());
      await gatherIce(peer);
      const answer = await act('/api/rtc/offer', peer.localDescription.toJSON());
      if (!answer) throw new Error('WebRTC negotiation failed');
      if (peerRef.current !== peer) return;
      await peer.setRemoteDescription(answer);
    } catch (cause) {
      if (peerRef.current === peer) {
        stop();
        setError(cause.message);
      }
    }
  }

  return (
    <>
      <div className="device-frame">
        <video
          ref={video}
          autoPlay
          playsInline
          muted
          aria-label="WebRTC Android emulator preview"
          onClick={(event) => {
            if (!disabled && state === 'connected' && event.currentTarget.videoWidth) {
              act('/api/tap', imageCoordinates(event.currentTarget, event));
            }
          }}
        />
      </div>
      <div className="row">
        <Button disabled={disabled || !status?.device || state === 'connecting'} onClick={connect}>
          Connect WebRTC
        </Button>
        <Button disabled={state === 'idle'} onClick={stop}>
          Disconnect
        </Button>
        <span className="muted" role="status">
          WebRTC: {state}
        </span>
      </div>
    </>
  );
}
