import unittest

import support  # noqa: F401
from hermes_skill_manager.guidance_plugin import PREFIX, Guidance, assess_capacity


class GuidanceTests(unittest.TestCase):
    def test_boundaries(self):
        bands = [(80000, 'normal', 'approaching'), (90000, 'approaching', 'urgent'),
                 (95000, 'urgent', 'imminent'), (100000, 'imminent', 'at_or_over')]
        for threshold, below, at in bands:
            for delta in (-1, 0, 1):
                with self.subTest(threshold=threshold, delta=delta):
                    size = threshold + delta
                    report = assess_capacity('😀' * size, mode='candidate')
                    self.assertEqual((report.status, report.consumed, report.remaining),
                                     (below if delta < 0 else at, size, max(0, 100000 - size)))

    def test_measurement_modes(self):
        text = '\ufeff---\r\nname: a\r\n---\r\ne\u0301😀\r'
        self.assertEqual(assess_capacity(text, mode='candidate').consumed, len(text))
        self.assertEqual(assess_capacity(text.encode(), mode='patch_baseline').consumed,
                         len('---\nname: a\n---\ne\u0301😀\n'))
        for data, mode in [(b'\xff', 'patch_baseline'), (None, 'candidate'),
                           (text, 'body'), (b'body', 'candidate'), ('\ud800', 'candidate')]:
            self.assertEqual(assess_capacity(data, mode=mode).status, 'unknown')

    def test_one_request_scope(self):
        scope = dict(task_id='t', turn_id='n', session_id='s', platform='cli')
        wire = dict(api_mode='chat_completions', api_call_count=1, **scope)
        message = PREFIX + '\nRevise the existing procedure.'
        skill = {'type': 'function', 'function': {'name': 'skill_manage', 'description': 'native'}}
        request = {'messages': [{'role': 'user', 'content': message}], 'tools': [skill]}
        guide = Guidance()
        self.assertIsNone(guide.apply(request, **wire))
        self.assertIsNone(guide.arm(user_message=message, parent_session_id='', **scope))
        self.assertIsNone(guide.apply(request, **{**wire, 'turn_id': 'fork'}))
        self.assertIsNone(guide.apply(request, **{**wire, 'api_call_count': 2}))
        output = guide.apply(request, **wire)['request']
        self.assertEqual(output['messages'], request['messages'])
        self.assertIn('native', output['tools'][0]['function']['description'])
        self.assertEqual(skill['function']['description'], 'native')
        self.assertIsNone(guide.apply(request, **wire))

    def test_ambiguous_and_unsupported_paths_are_inert(self):
        scope = dict(task_id='t', turn_id='n', session_id='s', platform='cli')
        wire = dict(api_mode='chat_completions', api_call_count=1, **scope)
        message = PREFIX + '\nRevise the existing procedure.'
        tool = {'type': 'function', 'function': {'name': 'skill_manage', 'description': 'native'}}
        request = {'messages': [{'role': 'user', 'content': message}], 'tools': [tool]}
        guide = Guidance()
        guide.arm(user_message=message, parent_session_id='parent', **scope)
        self.assertIsNone(guide.apply(request, **wire))
        for candidate, context in (
            ({**request, 'tools': [tool, tool]}, wire),
            ({**request, 'messages': [*request['messages'], {'role': 'user', 'content': 'unrelated'}]}, wire),
            (request, {**wire, 'api_mode': 'codex_responses'}),
            (request, {**wire, 'platform': 'gateway'}),
            (request, {**wire, 'task_id': None}),
        ):
            guide.arm(user_message=message, parent_session_id='', **scope)
            self.assertIsNone(guide.apply(candidate, **context))
