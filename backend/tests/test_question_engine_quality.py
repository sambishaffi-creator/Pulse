import importlib.util
import sys
import types

ROOT = __file__.split('/backend/')[0] + '/backend'
app = types.ModuleType('app')
services = types.ModuleType('app.services')
sys.modules.setdefault('app', app)
sys.modules.setdefault('app.services', services)

for name in ('fuzzy_logic', 'text_similarity', 'question_engine'):
    path = f'{ROOT}/app/services/{name}.py'
    spec = importlib.util.spec_from_file_location(f'app.services.{name}', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f'app.services.{name}'] = module
    spec.loader.exec_module(module)

qe = sys.modules['app.services.question_engine']


def test_source_grounded_question_passes():
    source = 'Normalization is the process of organizing data to reduce redundancy.'
    candidate = {
        'question_text': 'What is normalization?',
        'question_type': 'definition',
        'correct_answer': 'the process of organizing data to reduce redundancy',
        'sentence': source,
    }
    result = qe.judge_candidate(candidate, source)
    assert result['passed'] is True
    assert result['source_support'] >= 0.5


def test_unsupported_answer_is_rejected():
    source = 'Normalization reduces redundancy in relational databases.'
    candidate = {
        'question_text': 'What is normalization?',
        'question_type': 'definition',
        'correct_answer': 'a network protocol used for secure browsing',
        'sentence': source,
    }
    result = qe.judge_candidate(candidate, source)
    assert result['passed'] is False
    assert result['source_support'] < 0.5


def test_mcq_requires_unique_options_and_correct_answer():
    source = 'HTTP stands for Hypertext Transfer Protocol.'
    good = {
        'question_text': 'What does HTTP stand for?',
        'question_type': 'multiple_choice',
        'correct_answer': 'Hypertext Transfer Protocol',
        'options': ['Hypertext Transfer Protocol', 'Transmission Control Protocol', 'Hyperlink Text Transfer Process', 'High Transfer Text Protocol'],
        'sentence': source,
    }
    assert qe.judge_candidate(good, source)['passed'] is True

    bad = dict(good)
    bad['options'] = ['Hypertext Transfer Protocol'] * 4
    assert qe.judge_candidate(bad, source)['passed'] is False
