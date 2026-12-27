import threading
import time

from pullmedia.downloader import RateLimited
from pullmedia.pace import FULL_SPEED_LOOKUPS, SECONDS_PER_LOOKUP, Pacer


def seconds_for(pacer, turns):
    start = time.monotonic()
    for _ in range(turns):
        pacer.wait()
    return time.monotonic() - start


def test_first_lookups_are_instant_and_the_rest_are_spaced():
    pacer = Pacer(full_speed=5, seconds=0.1)
    assert seconds_for(pacer, 5) < 0.05
    assert 0.25 < seconds_for(pacer, 3) < 0.5


def test_allowance_grows_back():
    pacer = Pacer(full_speed=2, seconds=0.1)
    seconds_for(pacer, 2)
    time.sleep(0.25)
    assert seconds_for(pacer, 2) < 0.05


def test_block_sends_waiting_lookups_away_and_restarts_slowly():
    pacer = Pacer(full_speed=1, seconds=5)
    pacer.wait()
    results = []

    def wait():
        try:
            pacer.wait()
        except RateLimited:
            results.append("sent away")

    threads = [threading.Thread(target=wait) for _ in range(2)]
    for thread in threads:
        thread.start()
    time.sleep(0.05)
    pacer.block()
    for thread in threads:
        thread.join(1)
    assert results == ["sent away"] * 2

    pacer = Pacer(full_speed=10, seconds=0.1)
    pacer.block()
    assert seconds_for(pacer, 1) < 0.05
    assert seconds_for(pacer, 1) > 0.08


def test_default_pace_stays_below_the_known_limit():
    assert FULL_SPEED_LOOKUPS + 3600 / SECONDS_PER_LOOKUP <= 300
