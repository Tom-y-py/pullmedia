import threading
import time

from pullmedia.downloader import RateLimited

# Without an account, YouTube allows roughly 300 videos an hour, and a block
# can last an hour. These values stay below that.
FULL_SPEED_LOOKUPS = 30
SECONDS_PER_LOOKUP = 15


class Pacer:
    """Lets a first group of lookups through at once, then spaces them out.

    The full-speed allowance slowly grows back while nothing is looked up.
    """

    def __init__(self, full_speed=FULL_SPEED_LOOKUPS, seconds=SECONDS_PER_LOOKUP):
        self._seconds = seconds
        self._allowance = (full_speed - 1) * seconds
        self._used_until = 0.0
        self._blocks = 0
        self._changed = threading.Condition()

    def wait(self):
        """Wait for a turn. Raises RateLimited if a block happens meanwhile."""
        with self._changed:
            now = time.monotonic()
            self._used_until = max(self._used_until, now)
            delay = self._used_until - self._allowance - now
            self._used_until += self._seconds
            blocks = self._blocks
            if delay > 0 and self._changed.wait_for(lambda: self._blocks != blocks, delay):
                raise RateLimited

    def block(self):
        """YouTube refused: send everyone waiting away and restart slowly."""
        with self._changed:
            self._blocks += 1
            self._used_until = time.monotonic() + self._allowance
            self._changed.notify_all()
