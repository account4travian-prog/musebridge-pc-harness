"""Remote Mode policy for owner-enabled requests originating from the Muse mobile/web app."""
from __future__ import annotations

from .execution import PROFILES

PROFILE_RANK = {'read_only': 0, 'project': 1, 'desktop': 2}
PREF_ENABLED = 'remote_mode_enabled'
PREF_PROFILE = 'remote_mode_profile'
PREF_CONVERSATION = 'remote_mode_conversation'


def _valid_conversation(catalog, cid: str | None) -> str:
    if isinstance(cid, str) and cid:
        try:
            row = catalog.conversation(cid)
            if not row.get('archived'):
                return cid
        except ValueError:
            pass
    return 'main'


def get_remote_mode(catalog) -> dict:
    """Return the persisted Remote Mode configuration with safe fallbacks."""
    enabled = bool(catalog.preference(PREF_ENABLED, default=False))
    profile = catalog.preference(PREF_PROFILE, default='project')
    if profile not in PROFILES:
        profile = 'project'
    cid = _valid_conversation(catalog, catalog.preference(PREF_CONVERSATION, default='main'))
    return {'enabled': enabled, 'profile': profile, 'conversation_id': cid}


def set_remote_mode(catalog, *, enabled=None, profile=None, conversation_id=None) -> dict:
    """Validate, persist, and log changes to Remote Mode settings."""
    current = get_remote_mode(catalog)
    next_enabled = current['enabled'] if enabled is None else bool(enabled)
    next_profile = current['profile'] if profile is None else profile
    if next_profile not in PROFILES:
        raise ValueError('Unknown execution profile')
    next_cid = current['conversation_id'] if conversation_id is None else conversation_id
    if not isinstance(next_cid, str) or not next_cid:
        raise ValueError('Select a valid Remote Mode conversation')
    row = catalog.conversation(next_cid)
    if row.get('archived'):
        raise ValueError('Restore this archived conversation before using it for Remote Mode')
    catalog.preference(PREF_ENABLED, next_enabled)
    catalog.preference(PREF_PROFILE, next_profile)
    catalog.preference(PREF_CONVERSATION, next_cid)
    updated = {'enabled': next_enabled, 'profile': next_profile, 'conversation_id': next_cid}
    catalog.event(next_cid, 'remote_mode.changed', updated)
    return updated


def effective_profile(catalog, cid: str, base_profile: str) -> str:
    """Return the higher privilege between base_profile and Remote Mode profile when enabled."""
    config = get_remote_mode(catalog)
    if not config['enabled']:
        return base_profile
    base_rank = PROFILE_RANK.get(base_profile, 0)
    remote_rank = PROFILE_RANK.get(config['profile'], 1)
    return config['profile'] if remote_rank > base_rank else base_profile


def remote_chat_allowed(catalog, cid: str) -> bool:
    """Return True when Remote Mode is enabled and cid is active (not archived)."""
    if catalog is None or not isinstance(cid, str) or not cid:
        return False
    config = get_remote_mode(catalog)
    if not config['enabled']:
        return False
    try:
        return not bool(catalog.conversation(cid).get('archived'))
    except ValueError:
        return False
