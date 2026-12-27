import unittest

from omen_cooling.policy import FanState, Policy, PolicyConfig

A, M = FanState.AUTO, FanState.MAX
CFG = PolicyConfig(on_c=85, off_c=75, hard_c=92, min_on_s=60, min_off_s=30, failsafe_misses=3)


class PolicyTest(unittest.TestCase):
    def test_config_must_be_ordered(self):
        for bad in (dict(on_c=70, off_c=75), dict(on_c=95, hard_c=92), dict(failsafe_misses=0)):
            with self.assertRaises(ValueError):
                PolicyConfig(**bad)

    def test_stays_auto_below_threshold(self):
        p = Policy(CFG, now=0)
        for t in range(0, 600, 5):
            self.assertIs(p.step(84.9, t), A)

    def test_goes_max_at_threshold_after_min_off(self):
        p = Policy(CFG, now=0)
        self.assertIs(p.step(90, 10), A, "min_off_s (30) has not passed yet")
        self.assertIs(p.step(90, 30), M)

    def test_hysteresis_holds_max_between_thresholds(self):
        p = Policy(CFG, now=0)
        p.step(90, 30)
        for t in range(35, 600, 5):
            self.assertIs(p.step(80, t), M, "80 is between off_c and on_c")

    def test_returns_to_auto_only_after_min_on(self):
        p = Policy(CFG, now=0)
        p.step(90, 30)                      # MAX since 30
        self.assertIs(p.step(70, 60), M)    # cool, but only 30 s in MAX
        self.assertIs(p.step(70, 90), A)    # 60 s in MAX

    def test_hard_limit_ignores_dwell(self):
        p = Policy(CFG, now=0)
        self.assertIs(p.step(92, 1), M)

    def test_hard_limit_does_not_leave_max_even_when_dwell_passed(self):
        p = Policy(CFG, now=0)
        p.step(95, 1)
        self.assertIs(p.step(95, 500), M)

    def test_failsafe_goes_max_without_temperature(self):
        p = Policy(CFG, now=0)
        self.assertIs(p.step(None, 100), A)
        self.assertIs(p.step(None, 105), A)
        self.assertIs(p.step(None, 110), M)
        self.assertIn("failsafe", p.reason)

    def test_failsafe_counter_resets_on_valid_sample(self):
        p = Policy(CFG, now=0)
        p.step(None, 100); p.step(None, 105)
        p.step(60, 110)
        self.assertIs(p.step(None, 115), A)

    def test_never_leaves_max_while_temperature_unknown(self):
        p = Policy(CFG, now=0)
        p.step(90, 30)
        for t in range(35, 600, 5):
            self.assertIs(p.step(None, t), M)

    def test_no_chatter_around_threshold(self):
        p = Policy(CFG, now=0)
        changes, last = 0, A
        for i, t in enumerate(range(0, 1200, 5)):
            s = p.step(85.5 if i % 2 else 84.5, t)
            changes += s is not last
            last = s
        self.assertLessEqual(changes, 1, "flipping around on_c must not toggle the fans")


if __name__ == "__main__":
    unittest.main()
