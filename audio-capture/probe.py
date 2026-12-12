import soundcard as sc
print('default_speaker:', sc.default_speaker())
print('speakers:')
for s in sc.all_speakers():
    print(' -', s)
print('default_microphone:', sc.default_microphone())
print('microphones (incl loopback):')
for m in sc.all_microphones(include_loopback=True):
    print(' -', m, 'loopback=', m.isloopback)
