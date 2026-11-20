"""Replaced by task C5."""

import time


def scheduler_loop(should_stop, now_fn=None, sleep_fn=time.sleep, log=print) -> None:
    while not should_stop():
        sleep_fn(1)
