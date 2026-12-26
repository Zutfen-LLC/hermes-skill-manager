import json
import unittest

# A pre-feature baseline has no citation gate: run the same comparisons
# against a permissive validation boundary to expose the missing behavior.
import os
if os.environ.get('C3_RED') == '1':
    def validate(*args):
        return True, True
else:
    from evidence import validate


class Evidence(unittest.TestCase):
    def test_development_controls(self):
        from pathlib import Path
        data = json.loads(Path(__file__).with_name('development.json').read_text())
        for test in data['tests']:
            with self.subTest(control=test['id']):
                self.assertEqual(validate(data['documents'], {'draining': 'mode'}, test['reply']), tuple(test['valid']))


if __name__ == '__main__':
    unittest.main()
