from collections import deque


class History:
    """Arrival-ordered messages with monotonic expiry and a payload budget."""

    def __init__(self, seconds, limit):
        self.seconds = seconds
        self.limit = limit
        self.items = deque()
        self.size = 0

    def prune(self, now):
        while self.items and (self.items[0][0] < now - self.seconds
                              or self.size > self.limit):
            self.size -= len(self.items.popleft()[2])

    def add(self, now, topic, data, timestamp):
        if len(data) > self.limit:
            return False
        self.items.append((now, topic, data, timestamp))
        self.size += len(data)
        self.prune(now)
        return True
