import asyncio
import sys
from uuid import UUID
from app.db.session import async_session_factory, init_db
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.work.adapters.jira.service import JiraService

async def main():
    await init_db()
    user_id = UUID("07e5d745-e44e-4324-9d39-d130553e600c")
    async with async_session_factory() as session:
        repo = OAuthConnectionRepository(session)
        service = JiraService(repo)
        conn = await service.get_connection(user_id)
        print(f"Connection for user {user_id}: {conn}")
        if conn:
            print(f"ID: {conn.id}")
            print(f"Provider: {conn.provider}")
            print(f"Is Active: {conn.is_active}")

if __name__ == "__main__":
    asyncio.run(main())
