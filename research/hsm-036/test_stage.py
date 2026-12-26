import unittest

from replay_moves import H, replay

PANEL = H.load_fixtures()
CRANE = 't03-harbor-crane-signals'
PRESS = 't04-botanical-press'
LEGACY, MOVES = replay(CRANE, PANEL[CRANE])


class Regression(unittest.TestCase):
    def test_retained_moves(self):
        self.assertEqual([i for i, _ in MOVES], ['b0005', 'b0006', 'b0018', 'b0019', 'b0020'])
        self.assertEqual(len(set(dict(MOVES).values())), 4)
        self.assertTrue(LEGACY['grade']['ok'], LEGACY['grade'])
