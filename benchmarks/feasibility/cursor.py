"""Small in-memory failover simulation for already segmented ASR jobs."""
from collections import deque


class AudioCursor:
    def __init__(self, retained_jobs=3):
        self.window = deque(maxlen=retained_jobs)
        self.committed_end = 0
        self.epoch = 1

    def append(self, start, end, samples):
        expected = self.window[-1][1] if self.window else self.committed_end
        if start != expected or end <= start:
            raise ValueError("Noncontiguous audio")
        self.window.append((start, end, samples))

    def promote(self):
        self.epoch += 1
        pending = [job for job in self.window if job[1] > self.committed_end]
        if pending and pending[0][0] != self.committed_end:
            raise RuntimeError("Replay window cannot recover committed cursor")
        return self.epoch, pending

    def commit(self, epoch, start, end):
        if epoch != self.epoch or start != self.committed_end:
            return False
        if not any((start, end) == job[:2] for job in self.window):
            return False
        self.committed_end = end
        return True
