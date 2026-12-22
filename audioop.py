"""Minimal audioop stub so discord.py can import on Python 3.13+ (audioop removed)."""


def _notimpl(*args, **kwargs):
    raise NotImplementedError("audioop stub")


rms = _notimpl
tomono = _notimpl
tostereo = _notimpl
ratecv = _notimpl
maxpp = _notimpl
minmax = _notimpl
avg = _notimpl
lin2lin = _notimpl
lin2adpcm = _notimpl
adpcm2lin = _notimpl
lin2alaw = _notimpl
alaw2lin = _notimpl
lin2ulaw = _notimpl
ulaw2lin = _notimpl
findfit = _notimpl
findfactor = _notimpl
findmax = _notimpl
reverse = _notimpl
