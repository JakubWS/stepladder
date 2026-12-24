"""The attempt ladder of one step: which attempt comes next, and when the advisor is asked. Pure logic (no I/O), so it is tested alone.

Without the advisor (rounds = 0) it is the old fixed plan: one attempt per entry of the expanded attempt_plan.
With the advisor the ladder is   initial attempts -> [advice -> `per_round` attempts] x rounds -> the optional final attempts (the editing
escalation, `finals` times; with `final_advice` one more advice comes right before the first of them). A blocker no local coder can fix
(the advisor diagnosed SPEC/ENV) jumps straight to them (`skip_to_final`).
A blocker that is recognised early (SPEC SUSPECT) asks for advice NOW instead of at the end of the current phase (`force_advice`).
"""


class Ladder:
    def __init__(self, initial, rounds=0, per_round=1, final=None, cap=None, finals=1, final_advice=False):
        self.todo, self.rounds_left, self.per_round = list(initial), int(rounds), int(per_round)
        self.rounds_total, self.final, self.cap = int(rounds), final, cap
        self.finals_left = max(1, int(finals)) if final else 0
        self.final_advice = bool(final_advice and final)  # one more advice right before the first final attempt (it leads the escalation)
        self.final_advised = False
        self.attempts, self.round_no, self._fresh = 0, 0, False

    def skip_to_final(self):
        """Drop the local attempts and advice rounds still planned: the next attempt is a final one. False when no final attempt is left."""
        if not self.finals_left:
            return False
        self.todo, self.rounds_left, self._fresh = [], 0, False
        self.final_advised = True  # the diagnosis that caused the skip is the advice of the final attempts
        return True

    def planned(self):
        """How many attempts the whole ladder allows (what `spec_suspect_attempts` is capped by)."""
        total = self.attempts + len(self.todo) + self.rounds_left * self.per_round + self.finals_left
        return min(total, self.cap) if self.cap else total

    def left(self, role):
        """How many attempts of `role` the rest of the ladder can still run (queued entries plus the final ones, within the cap)."""
        n = self.todo.count(role) + (self.finals_left if self.final == role else 0)
        return max(0, min(n, self.cap - self.attempts)) if self.cap else n

    def _capped(self):
        return bool(self.cap) and self.attempts >= self.cap

    def next_role(self):
        """The role of the attempt that would follow a failure now (advice markers are looked through), or None when the ladder is over."""
        if self._capped():
            return None
        if self.todo:
            return self.todo[0]
        if self.rounds_left > 0:
            return "worker"
        return self.final if self.finals_left else None

    def next(self, force_advice=False):
        """('attempt', role) | ('advise', round_no) | ('end', '').  After 'advise' the caller consults and calls next() again."""
        if self._capped():
            return "end", ""
        if self.rounds_left > 0 and (force_advice or not self.todo) and not self._advised_pending():
            self.rounds_left -= 1
            self.round_no += 1
            self.todo = ["worker"] * self.per_round
            self._fresh = True
            return "advise", self.round_no
        if self.todo:
            self._fresh = False
            self.attempts += 1
            return "attempt", self.todo.pop(0)
        if self.finals_left and self.final_advice and not self.final_advised:
            self.final_advised = True
            self.round_no += 1
            return "advise", self.round_no
        if self.finals_left:
            self.finals_left -= 1
            self.attempts += 1
            return "attempt", self.final
        return "end", ""

    def _advised_pending(self):
        """True right after 'advise' was returned and before the attempts that follow it have started (no second advice in a row)."""
        return self._fresh and bool(self.todo)
