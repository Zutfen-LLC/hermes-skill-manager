"""Inside the sandbox: loopback TCP -> the broker's Unix socket. Holds no secrets."""
import asyncio


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except ConnectionError:
        pass
    finally:
        w.close()


async def handle(cr, cw):
    br, bw = await asyncio.open_unix_connection("/run/broker/broker.sock")
    await asyncio.gather(pipe(cr, bw), pipe(br, cw))


async def main():
    async with await asyncio.start_server(handle, "127.0.0.1", 8811) as s:
        await s.serve_forever()


asyncio.run(main())
