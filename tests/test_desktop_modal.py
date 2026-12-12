"""Modal descendants must bind to their own native foreground window."""
import pytest

from musebridge import desktop
from test_desktop import Control, guarded_desktop


@pytest.fixture
def modal(guarded_desktop, monkeypatch):
    tool, root, edit, button, state = guarded_desktop
    edit.handle, button.handle = 201, 202
    dialog = Control('Save as', 'Window', children=[edit, button], handle=200)
    root._children = [dialog]
    owners = {200: 100}
    roots = {201: 200, 202: 200, 200: 200}
    monkeypatch.setattr(desktop, '_root_hwnd', lambda handle: roots.get(handle, handle))
    monkeypatch.setattr(desktop, '_owner_hwnd', lambda handle: owners.get(handle, 0))
    state['foreground'] = 200
    edit.set_focus = lambda: state.update(foreground=200)
    button.set_focus = lambda: state.update(foreground=200)
    tool.ocr_enabled = False
    return tool, root, edit, button, state, owners, roots


@pytest.mark.parametrize('refs', [False, True])
def test_owned_modal_edit_and_focus_use_dialog_foreground(modal, refs):
    tool, root, edit, button, state, owners, roots = modal
    params = {'conversation_id': 'c', 'window_handle': 100}
    if refs:
        snapshot = tool.call('desktop.snapshot', params)
        params['ref'] = next(n['ref'] for n in snapshot['controls'] if n['control_type'] == 'Edit')
    else:
        params['automation_id'] = 'messageInput'
    tool.call('desktop.act', {**params, 'action': 'focus'})
    tool.call('desktop.act', {**params, 'action': 'set_text', 'text': 'notepad-acceptance.txt'})
    assert edit.text == 'notepad-acceptance.txt'
    assert state['foreground'] == 200


def test_modal_save_invoke_works_but_underlying_owner_still_refused(modal):
    tool, root, edit, button, state, owners, roots = modal
    params = {'conversation_id': 'c', 'window_handle': 100}
    snap = tool.call('desktop.snapshot', params)
    ref = next(n['ref'] for n in snap['controls'] if n['control_type'] == 'Button')
    tool.call('desktop.act', {**params, 'ref': ref, 'action': 'click'})
    assert button.invoked == 1
    with pytest.raises(desktop.DesktopActionRefused, match='not foreground'):
        tool.call('desktop.act', {**params, 'selector': '0', 'action': 'invoke'})
    assert root.invoked == 0
    # A root-window coordinate cannot be reinterpreted as a dialog coordinate.
    with pytest.raises(desktop.DesktopActionRefused, match='not foreground'):
        tool.call('desktop.act', {**params, 'action': 'click', 'x': 10, 'y': 10})


@pytest.mark.parametrize('owners', [{}, {200: 777}, {200: 300, 300: 200}])
def test_same_process_unrelated_or_cyclic_owner_chain_is_refused(modal, owners):
    tool, root, edit, button, state, actual, roots = modal
    actual.clear()
    actual.update(owners)
    with pytest.raises(desktop.DesktopActionRefused, match='outside this window'):
        tool.call('desktop.act', {'conversation_id': 'c', 'window_handle': 100,
                                 'automation_id': 'saveButton', 'action': 'invoke'})
    assert button.invoked == 0


def test_nested_owned_dialog_and_virtual_control_ancestor(modal):
    tool, root, edit, button, state, owners, roots = modal
    edit.handle = 0
    ancestor = Control('Nested', 'Window', handle=300)
    edit.parent = lambda: ancestor
    owners[300] = 200
    state['foreground'] = 300
    tool.call('desktop.act', {'conversation_id': 'c', 'window_handle': 100,
                             'automation_id': 'messageInput', 'action': 'set_text', 'text': 'nested'})
    assert edit.text == 'nested'


def test_foreign_process_dialog_is_refused(modal, monkeypatch):
    tool, root, edit, button, state, owners, roots = modal
    monkeypatch.setattr(desktop, '_window_pid', lambda handle: 999 if handle == 200 else 200)
    with pytest.raises(desktop.DesktopActionRefused, match='outside this window'):
        tool.call('desktop.act', {'conversation_id': 'c', 'window_handle': 100,
                                 'automation_id': 'saveButton', 'action': 'invoke'})
    assert button.invoked == 0


@pytest.mark.parametrize('field,value,message', [
    ('idle', 0, 'activity'), ('session', (1, False), 'locked'),
    ('target_integrity', 0x3000, 'higher integrity'),
    ('foreground', 777, 'not foreground'),
])
def test_modal_actions_keep_existing_guards(modal, field, value, message):
    tool, root, edit, button, state, owners, roots = modal
    state[field] = value
    with pytest.raises(ValueError, match=message):
        tool.call('desktop.act', {'conversation_id': 'c', 'window_handle': 100,
                                 'automation_id': 'saveButton', 'action': 'click'})
    assert button.invoked == 0


def test_mouse_fallback_rechecks_dialog_ownership(modal):
    tool, root, edit, button, state, owners, roots = modal
    class NoPatternInterfaceError(Exception):
        pass
    def unavailable():
        owners.clear()
        raise NoPatternInterfaceError()
    clicks = []
    button.invoke = unavailable
    button.click_input = lambda: clicks.append(True)
    with pytest.raises(desktop.DesktopActionRefused, match='outside this window'):
        tool.call('desktop.act', {'conversation_id': 'c', 'window_handle': 100,
                                 'automation_id': 'saveButton', 'action': 'click'})
    assert clicks == []


@pytest.mark.parametrize('activates', [True, False])
def test_focus_waits_for_activation_once_with_a_bounded_deadline(modal, monkeypatch, activates):
    tool, root, edit, button, state, owners, roots = modal
    state['foreground'] = 777
    clock = [0.0]
    requests = []
    edit.set_focus = lambda: requests.append(True)
    def advance(seconds):
        clock[0] += seconds
        if activates and clock[0] >= .075:
            state['foreground'] = 200
    monkeypatch.setattr(desktop.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(desktop.time, 'sleep', advance)
    params = {'conversation_id':'c','window_handle':100,'automation_id':'messageInput','action':'focus'}
    if activates:
        assert tool.call('desktop.act', params)['verified']
        assert .075 <= clock[0] < 1
    else:
        with pytest.raises(OSError, match='did not activate'):
            tool.call('desktop.act', params)
        assert 1 <= clock[0] < 1.1
    assert requests == [True]


@pytest.mark.parametrize('change', ['ownership', 'foreground', 'process'])
def test_dialog_binding_rechecked_after_action_preparation(modal, monkeypatch, change):
    tool, root, edit, button, state, owners, roots = modal
    def prepare(pid):
        if change == 'ownership': owners.clear()
        elif change == 'foreground': state['foreground'] = 777
        else: monkeypatch.setattr(desktop, '_window_pid', lambda handle: 999 if handle == 200 else 200)
        return []
    monkeypatch.setattr(tool, '_process_windows', prepare)
    with pytest.raises(desktop.DesktopActionRefused):
        tool.call('desktop.act', {'conversation_id': 'c', 'window_handle': 100,
                                 'automation_id': 'saveButton', 'action': 'click'})
    assert button.invoked == 0
