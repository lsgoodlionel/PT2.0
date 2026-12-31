import asyncio
import os
import uvicorn

async def main():
    servers = [uvicorn.Server(uvicorn.Config("trial:app", host="127.0.0.1", port=int(os.environ[name]), access_log=False))
               for name in ("TRIAL_READER_PORT", "TRIAL_ADMIN_PORT")]
    await asyncio.gather(*(server.serve() for server in servers))

if __name__ == "__main__":
    asyncio.run(main())
