import sys, time, json, wave, datetime
import numpy as np
import soundcard as sc

duration = float(sys.argv[1]) if len(sys.argv) > 1 else 90.0
out_wav = sys.argv[2] if len(sys.argv) > 2 else 'pc-audio.wav'
samplerate = 48000
speaker = sc.default_speaker()
print('speaker:', speaker, flush=True)
mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
print('loopback:', mic, flush=True)
started = datetime.datetime.now().astimezone()
chunks = []
with mic.recorder(samplerate=samplerate, channels=2) as rec:
    t0 = time.time()
    while time.time() - t0 < duration:
        data = rec.record(numframes=samplerate // 4)  # 0.25s chunks
        chunks.append(data.copy())
ended = datetime.datetime.now().astimezone()
audio = np.concatenate(chunks, axis=0) if chunks else np.zeros((0, 2), dtype=np.float32)
mono = audio.mean(axis=1) if audio.shape[1] else audio[:, 0]
peak = float(np.max(np.abs(mono))) if mono.size else 0.0
rms = float(np.sqrt(np.mean(mono ** 2))) if mono.size else 0.0
per_sec = []
for i in range(0, len(mono), samplerate):
    seg = mono[i:i + samplerate]
    if seg.size:
        per_sec.append(round(float(np.sqrt(np.mean(seg ** 2))), 6))
silence_secs = sum(1 for v in per_sec if v < 0.0032)  # ~ -50 dBFS RMS
pcm = np.clip(audio, -1.0, 1.0)
pcm16 = (pcm * 32767).astype(np.int16)
with wave.open(out_wav, 'wb') as wf:
    wf.setnchannels(2)
    wf.setsampwidth(2)
    wf.setframerate(samplerate)
    wf.writeframes(pcm16.tobytes())
stats = {
    'speaker': str(speaker.name),
    'started_local': started.isoformat(),
    'ended_local': ended.isoformat(),
    'duration_s': round(len(mono) / samplerate, 2),
    'samplerate': samplerate,
    'channels': 2,
    'peak': round(peak, 6),
    'rms': round(rms, 6),
    'per_second_rms': per_sec,
    'approx_silent_seconds_under_-50dbfs': silence_secs,
    'wav': out_wav,
}
with open(out_wav + '.json', 'w') as f:
    json.dump(stats, f, indent=2)
print(json.dumps(stats), flush=True)
