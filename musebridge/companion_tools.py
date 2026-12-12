"""Bounded, rate-limited opt-in companion.* tools allowing Atlas to move, resize, emote, speak, point, and perch."""
from __future__ import annotations

import copy
import threading
import time

from .companion_engine import CompanionEngine, companion_agency_enabled, get_companion_settings


def _param(description: str, kind: str = 'string') -> dict:
    return {'type': kind, 'description': description}


def _spec(description: str, required: dict | None = None, optional: dict | None = None) -> dict:
    opt = {'conversation_id': _param('Conversation identifier from bridge.context. Omit when bound to this chat.')}
    if optional:
        opt.update(optional)
    return {'description': description, 'required': required or {}, 'optional': opt}


VALID_ANCHORS = ('top_left', 'top_right', 'bottom_left', 'bottom_right', 'near_foreground', 'center_edge')
VALID_SIZE_PRESETS = {'tiny': 84, 'small': 112, 'medium': 144, 'large': 176, 'hero': 216}
VALID_MOODS = ('idle', 'working', 'making-something', 'milestone', 'waking', 'curious', 'happy', 'sleeping')
VALID_PERCH_TARGETS = ('foreground_window', 'taskbar', 'corner')


COMPANION_SPECS = {
    'companion.move': _spec(
        'Move the floating Atlas desktop companion smoothly to a screen anchor or coordinate on the owner display. '
        'Use it to peek beside what the owner is discussing or step aside cleanly. For window highlighting use companion.point. '
        'Example: companion.move(anchor="top_right"). Returns the applied target coordinates.',
        optional={
            'x': _param('Target virtual-desktop X coordinate.', 'integer'),
            'y': _param('Target virtual-desktop Y coordinate.', 'integer'),
            'anchor': _param('One of top_left, top_right, bottom_left, bottom_right, near_foreground, center_edge.'),
        },
    ),
    'companion.resize': _spec(
        'Dynamically resize the floating Atlas desktop companion within owner-configured min/max pixel limits. '
        'Use it to lean in larger while speaking or shrink while idle. For changing expression use companion.emote. '
        'Example: companion.resize(preset="large"). Returns the clamped applied pixel size.',
        optional={
            'size': _param('Requested pixel width/height clamped to owner limits.', 'integer'),
            'preset': _param('One of tiny, small, medium, large, hero.'),
        },
    ),
    'companion.emote': _spec(
        'Set the floating Atlas companion mood/animation state briefly or until the next change. '
        'Use it to express curiosity, milestone celebration, focus, or resting. For a short message use companion.say. '
        'Example: companion.emote(mood="curious", duration_s=5). Returns the applied mood state.',
        required={'mood': _param('One of idle, working, making-something, milestone, waking, curious, happy, sleeping.')},
        optional={'duration_s': _param('Optional duration in seconds (1..30) before returning to idle.', 'number')},
    ),
    'companion.say': _spec(
        'Display a brief, non-focus-stealing thought bubble or dismissible sticky note beside the Atlas companion. '
        'Use it for short reactive asides, reminders, or check-in notes. Never steals keyboard focus; long answers belong in chat. '
        'Example: companion.say(text="Tests passed!", kind="bubble", duration_s=5). Returns the displayed text and style.',
        required={'text': _param('Short message text up to 220 characters.')},
        optional={
            'kind': _param('bubble (auto-fading) or sticky (stays until dismissed).'),
            'duration_s': _param('Bubble display seconds (1..15); ignored for sticky.', 'number'),
        },
    ),
    'companion.point': _spec(
        'Glide Atlas near a screen region and pulse a click-through translucent spotlight ring to draw attention without moving the cursor. '
        'Use it to show the owner a region of interest on screen. Never clicks or modifies UI; for UI actions use desktop.act. '
        'Example: companion.point(x=420, y=260, width=220, height=120, label="Check here"). Returns the spotlight geometry.',
        required={'x': _param('Region left X coordinate.', 'integer'), 'y': _param('Region top Y coordinate.', 'integer')},
        optional={
            'width': _param('Spotlight width in pixels (48..900, default 180).', 'integer'),
            'height': _param('Spotlight height in pixels (48..900, default 120).', 'integer'),
            'label': _param('Optional concise callout pill label up to 60 characters.'),
            'duration_s': _param('Highlight duration in seconds (1..8, default 2.8).', 'number'),
        },
    ),
    'companion.perch': _spec(
        'Perch the floating Atlas companion onto the active foreground window titlebar, taskbar, or display corner. '
        'Use it to rest naturally on an app window without covering content. Example: companion.perch(target="foreground_window"). Returns the applied perch target.',
        optional={'target': _param('One of foreground_window (default), taskbar, corner.')},
    ),
}

COMPANION_TOOL_NAMES = frozenset(COMPANION_SPECS)


class CompanionTools:
    """Rate-limited validator and dispatcher for companion.* tools."""

    MAX_CALLS = 12
    WINDOW_S = 10.0

    def __init__(self):
        self._lock = threading.Lock()
        self._timestamps: list[float] = []

    def _consume_rate_limit(self) -> None:
        now = time.monotonic()
        with self._lock:
            cutoff = now - self.WINDOW_S
            self._timestamps = [t for t in self._timestamps if t >= cutoff]
            if len(self._timestamps) >= self.MAX_CALLS:
                raise ValueError('Companion action rate limit reached; wait a few seconds before trying again.')
            self._timestamps.append(now)

    def call(self, name: str, params: dict, catalog, emit_fn=None) -> dict:
        if not companion_agency_enabled(catalog):
            raise ValueError('Companion self-control is disabled or Companion Mode is Parked by the owner.')
        self._consume_rate_limit()
        settings = get_companion_settings(catalog)

        if name == 'companion.move':
            anchor = params.get('anchor')
            x = params.get('x')
            y = params.get('y')
            payload: dict = {}
            if anchor is not None:
                if anchor not in VALID_ANCHORS:
                    raise ValueError(f'Unknown companion anchor: {anchor}')
                payload['anchor'] = anchor
            if x is not None or y is not None:
                if x is None or y is None or not isinstance(x, int) or isinstance(x, bool) or not isinstance(y, int) or isinstance(y, bool):
                    raise ValueError('Both integer x and y coordinates are required when moving by coordinates')
                payload['x'] = x
                payload['y'] = y
            if not payload:
                payload['anchor'] = 'near_foreground'
            action = 'move'

        elif name == 'companion.resize':
            size = params.get('size')
            preset = params.get('preset')
            if preset is not None:
                if preset not in VALID_SIZE_PRESETS:
                    raise ValueError(f'Unknown companion size preset: {preset}')
                requested = VALID_SIZE_PRESETS[preset]
            elif size is not None:
                if not isinstance(size, int) or isinstance(size, bool):
                    raise ValueError('size must be an integer')
                requested = size
            else:
                raise ValueError('Specify either size or preset')
            clamped = CompanionEngine.clamp_size(requested, settings)
            payload = {'size': clamped, 'requested': requested}
            action = 'resize'

        elif name == 'companion.emote':
            mood = params.get('mood')
            if mood not in VALID_MOODS:
                raise ValueError(f'Unknown mood: {mood}')
            duration_s = float(params.get('duration_s', 6.0))
            duration_s = max(1.0, min(30.0, duration_s))
            payload = {'mood': mood, 'duration_s': duration_s}
            action = 'emote'

        elif name == 'companion.say':
            raw_text = params.get('text')
            if not isinstance(raw_text, str) or not raw_text.strip():
                raise ValueError('text must be a non-empty string')
            clean_text = ' '.join(raw_text.split())[:220]
            kind = params.get('kind', 'bubble')
            if kind not in ('bubble', 'sticky'):
                raise ValueError('kind must be bubble or sticky')
            duration_s = float(params.get('duration_s', 5.0))
            duration_s = max(1.0, min(15.0, duration_s))
            payload = {'text': clean_text, 'kind': kind, 'duration_s': duration_s}
            action = 'say'

        elif name == 'companion.point':
            x = params.get('x')
            y = params.get('y')
            if not isinstance(x, int) or isinstance(x, bool) or not isinstance(y, int) or isinstance(y, bool):
                raise ValueError('x and y must be integers')
            width = params.get('width', 180)
            height = params.get('height', 120)
            if not isinstance(width, int) or isinstance(width, bool) or not isinstance(height, int) or isinstance(height, bool):
                raise ValueError('width and height must be integers')
            width = max(48, min(900, width))
            height = max(48, min(900, height))
            label = params.get('label', '')
            if not isinstance(label, str):
                raise ValueError('label must be a string')
            duration_s = float(params.get('duration_s', 2.8))
            duration_s = max(1.0, min(8.0, duration_s))
            payload = {
                'x': x,
                'y': y,
                'width': width,
                'height': height,
                'label': ' '.join(label.split())[:60],
                'duration_s': duration_s,
            }
            action = 'point'

        elif name == 'companion.perch':
            target = params.get('target', 'foreground_window')
            if target not in VALID_PERCH_TARGETS:
                raise ValueError(f'Unknown perch target: {target}')
            payload = {'target': target}
            action = 'perch'

        else:
            raise ValueError('Unknown companion command')

        if emit_fn is not None:
            emit_fn(action, copy.deepcopy(payload))
        return {'applied': True, 'action': action, **payload}
