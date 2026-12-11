"""Track explicit policy transitions. Natural-language descriptions do not authorize calls."""
class SessionState:
    def __init__(self, transitions):
        self.transitions = transitions
        self.current = "START"
        self.completed_count = 0

    def allows(self, target):
        return not self.transitions or target in self.transitions.get(self.current, ())

    def commit(self, target):
        self.current = target
        self.completed_count += 1
