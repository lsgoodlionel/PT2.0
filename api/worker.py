"""Worker process placeholder; BE will attach durable jobs and outbox."""

import signal
import time

running = True


def stop(_signum, _frame):
    global running
    running = False


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
print("worker shell started", flush=True)
while running:
    time.sleep(1)
