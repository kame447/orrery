from reader_approval import parse_screen
from test_reader_choice_wrapping import A1_UNSPACED
from test_reader_approval import CHOICE3
import pytest

@pytest.mark.parametrize('prefix', ['1. Earlier task\n2. Earlier result\n', '  1. A previous numbered item\n\n'])
def test_history_cannot_hide_current_permission_heading(prefix):
    result = parse_screen(prefix + A1_UNSPACED, '2.1.332', 'claude')
    assert result is None or result['kind'] == 'cancel'

def test_history_heading_cannot_hide_current_plain_question():
    prefix = 'Bash command\n 1. Old output\n' + 'older output\n' * 15
    result = parse_screen(prefix + CHOICE3, '2.1.332', 'claude')
    assert result and result['kind'] == 'question'

def test_current_permission_without_space_after_focus():
    result = parse_screen(A1_UNSPACED.replace(' ❯ 1.', ' ❯1.'), '2.1.332', 'claude')
    assert result is None or result['kind'] == 'cancel'
