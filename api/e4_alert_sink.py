"""Isolated SMTP receiver for synthetic E4 acceptance tests only."""
import asyncio
import json
import os
from pathlib import Path


async def receive(reader, writer, receipts):
    async def reply(line):
        writer.write((line + "\r\n").encode())
        await writer.drain()

    try:
        await reply("220 synthetic-alert-sink")
        data_mode = False
        lines = []
        while raw := await reader.readline():
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            upper = line.upper()
            if data_mode:
                if line == ".":
                    payload = "\n".join(lines)
                    event = next((value.split(":", 1)[1].strip() for value in lines
                                  if value.lower().startswith("x-event-id:")), "")
                    phase = next((value.split(":", 1)[1].strip() for value in lines
                                  if value.lower().startswith("x-alert-phase:")), "")
                    if not event:
                        await reply("550 missing event id")
                    else:
                        fd = os.open(receipts, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
                        try:
                            os.write(fd, (json.dumps({"event_id": event, "phase": phase,
                                                     "bytes": len(payload.encode())}) + "\n").encode())
                            os.fsync(fd)
                        finally:
                            os.close(fd)
                        await reply("250 received")
                    data_mode, lines = False, []
                else:
                    lines.append(line[1:] if line.startswith("..") else line)
            elif upper.startswith(("EHLO", "HELO")):
                await reply("250 synthetic-alert-sink")
            elif upper.startswith(("MAIL FROM:", "RCPT TO:")):
                await reply("250 ok")
            elif upper == "DATA":
                data_mode, lines = True, []
                await reply("354 send data")
            elif upper == "QUIT":
                await reply("221 bye")
                break
            else:
                await reply("502 unsupported")
    finally:
        writer.close()
        await writer.wait_closed()


async def main():
    if os.environ.get("APP_ENV") != "test" or os.environ.get("PTBE_E4_SINK_HOST") != "sink":
        raise SystemExit("isolated sink only")
    receipts = Path(os.environ["PTBE_E4_SINK_RECEIPTS"])
    server = await asyncio.start_server(lambda r, w: receive(r, w, receipts), "0.0.0.0", 2525)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
