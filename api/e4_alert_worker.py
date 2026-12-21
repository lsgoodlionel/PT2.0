"""Out-of-process probe; test transport captures simulated mail without network send."""
import argparse
import json
import os
import time
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlsplit

from ptbe.e4_admin_alert import AlertService


class CaptureTransport:
    def __init__(self,path): self.path=Path(path)
    def send_alert(self,sender,recipient,phase,service,event_id):
        payload=json.dumps({'sender':sender,'recipient':recipient,'phase':phase,
                            'service':service,'event_id':event_id},ensure_ascii=False)+'\n'
        fd=os.open(self.path,os.O_CREAT|os.O_APPEND|os.O_WRONLY,0o600)
        try:
            os.write(fd,payload.encode())
            os.fsync(fd)
        finally: os.close(fd)


def probe_once(alerts,url,service):
    try:
        with urlopen(url,timeout=2) as response:
            healthy=response.status==200
    except Exception:
        healthy=False
    alerts.observe(service,healthy)
    return alerts.dispatch()


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--store',required=True)
    p.add_argument('--url',required=True)
    p.add_argument('--service',required=True)
    p.add_argument('--capture',required=True)
    p.add_argument('--once',action='store_true')
    args=p.parse_args()
    if os.environ.get('APP_ENV') not in ('test','development'):
        raise SystemExit('test-only capture worker')
    parsed=urlsplit(args.url)
    allowed=os.environ.get('PTBE_E4_PROBE_HOST','127.0.0.1')
    if parsed.scheme!='http' or parsed.hostname!=allowed or not parsed.port or parsed.username or parsed.password:
        raise SystemExit('probe URL must match isolated configured host')
    alerts=AlertService(args.store,authority=lambda actor:False,
                        transport=CaptureTransport(args.capture),
                        smtp_snapshot=lambda:'synthetic-sender@example.invalid')
    alerts.reconcile_inflight()
    while True:
        probe_once(alerts,args.url,args.service)
        if args.once: return
        time.sleep(5)


if __name__=='__main__': main()
