"""Run this ONCE on your own phone/PC to get USER_SESSION. Never share the output."""
import asyncio

from pyrogram import Client


async def main():
    api_id = int(input("API ID: ").strip())
    api_hash = input("API HASH: ").strip()
    async with Client("gen", api_id=api_id, api_hash=api_hash, in_memory=True) as app:
        print("\nYour USER_SESSION (keep it secret):\n")
        print(await app.export_session_string())


asyncio.run(main())
