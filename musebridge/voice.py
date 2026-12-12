"""Existing SDK voice lifecycle, on a voice-only transport beside control."""
import asyncio
import time
from musegadget import muse_api
from musegadget.link_client import DeviceDescription,LinkSession
from musegadget.voice_call import VoiceCall, pcm_rms
from .pairing import get_identity


class VoicePreflightError(ValueError):
    """Bounded owner-facing admission message, safe to display without private IDs."""


async def resolve_voice_target(core, cid):
    if core.catalog:
        row = core.catalog.conversation(cid)
        if cid == 'main':raise VoicePreflightError('Choose a dedicated conversation for voice; Main remains text-only.')
        if row['archived']:raise VoicePreflightError('Restore the voice conversation before calling.')
    if getattr(core, 'parallel_enabled', False):
        state = await core.live_chats.ensure(cid)
        if not state.exists:raise VoicePreflightError('Send the prepared first text request in this conversation before calling.')
        remote = core.remote_id(cid)
    else:
        if cid != core.conversation_id:raise VoicePreflightError('Reconnect the selected voice conversation before calling.')
        if not core._remote_exists:raise VoicePreflightError('Send a first text request in this conversation before calling.')
        remote = core.remote_id()
    if not remote:raise VoicePreflightError('Voice needs a dedicated conversation with a confirmed first text request.')
    return remote


class MutedAudio:
    def __init__(self,audio,on_level=None):
        self.audio=audio
        self.muted=False
        self.on_level=on_level
        self._user_level=0.0
        self._atlas_level=0.0
        self._last_emit=0.0

    def _emit_levels(self,active=True,force=False):
        if not self.on_level:return
        now=time.monotonic()
        if not force and now-self._last_emit<0.065:return
        self._last_emit=now
        try:self.on_level(float(self._user_level),float(self._atlas_level),bool(active))
        except Exception:pass

    async def frames(self):
        async for frame in self.audio.frames():
            if self.muted:
                self._user_level=0.0
                self._atlas_level*=0.82
                self._emit_levels(True)
                yield b'\0'*len(frame)
            else:
                rms=pcm_rms(frame)
                self._user_level=min(1.0,rms/4500.0)
                self._atlas_level*=0.82
                self._emit_levels(True)
                yield frame

    def write(self,pcm):
        rms=pcm_rms(pcm)
        self._atlas_level=min(1.0,rms/4500.0)
        self._emit_levels(True)
        self.audio.write(pcm)

    def flush(self):self.audio.flush()

    def close(self):
        self._user_level=0.0
        self._atlas_level=0.0
        self._emit_levels(False,force=True)
        self.audio.close()


class VoiceController:
    def __init__(self,core,status,audio_factory=None,*,conversation_id=None,on_level=None):
        self.core,self.status=core,status
        self.audio_factory=audio_factory
        self.conversation_id=conversation_id or core.conversation_id
        self.on_level=on_level
        self.audio=None
        self.call=None
        self.task=None

    async def run(self):
        from .tls_win import configure_windows_tls
        configure_windows_tls()
        core=self.core
        if core.session is None or not core.session.registered.is_set():
            raise ConnectionError('Connect to Muse first')
        cid=self.conversation_id
        thread_id=await resolve_voice_target(core,cid)
        pairing=await core.refresh(core.store.load('pairing'))
        vms,status=await asyncio.to_thread(muse_api.fetch_vms_with_status,pairing['access_token'],
                                         muse_api.api_root(pairing.get('api_url_v2','')))
        matches=[v for v in vms if (v['vm_id'] or v['vm_name']) == core.vm_id]
        if len(matches)!=1:raise ConnectionError('Selected Muse runtime is unavailable')
        ident=get_identity(core.store)
        session=LinkSession(noise_host=pairing.get('noise_host') or 'hatch.metaaivm.com',
            vm_id=core.vm_id,vm_auth_token=matches[0]['vm_auth_token'],
            device=DeviceDescription(ident.node_id,'MuseBridge voice','0.8.0',{}),
            run_command=lambda *args:{'ok':False,'error':'voice-only'},
            register_device=False,app_id='hatch-web')
        stop=asyncio.Event()
        connection=asyncio.create_task(session.run(stop))
        voice_run=None
        try:
            await session.wait_transport_ready(35)
            if self.audio_factory is None:
                from musegadget.voice_audio import LiveAudio
                factory=LiveAudio
            else:factory=self.audio_factory
            # Capture begins only here, after explicit user initiation and readiness.
            self.audio=MutedAudio(factory(),on_level=self.on_level)
            self.call=VoiceCall(session,device_id=ident.node_id,thread_id=thread_id,half_duplex=True)
            if core.router:
                tracker=getattr(core,'run_tracker',None)
                if tracker:tracker.stop(cid,'interrupted')
                voice_run=core.router.execution.begin_run(cid,'voice')
                core.router.execution.state(cid,voice_run,'acknowledged')
            self.status('Voice active · '+str(thread_id))
            return await self.call.run(self.audio.frames(),self.audio,realtime_input=True)
        finally:
            if voice_run:core.router.execution.state(cid,voice_run,'interrupted')
            if self.audio:self.audio.close()
            self.audio=None
            self.call=None
            stop.set()
            try:await asyncio.wait_for(connection,3)
            except (Exception,asyncio.CancelledError):
                connection.cancel();await asyncio.gather(connection,return_exceptions=True)
            self.status('Voice ended')

    def mute(self,muted):
        if self.audio:self.audio.muted=muted

    async def interrupt(self):
        if self.call:await self.call.barge_in()
