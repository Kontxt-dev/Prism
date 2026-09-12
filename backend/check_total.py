import asyncio
from uuid import UUID
from app.db.session import async_session_factory, init_db
from app.repositories.work_repository import ProjectBindingRepository
from app.repositories.oauth_connection_repository import OAuthConnectionRepository
from app.work.adapters.jira.service import JiraService
import httpx
import json

async def main():
    await init_db()
    binding_id = UUID("e7234bd3-cf4d-44f3-866f-3908d2bdf6bb")
    async with async_session_factory() as session:
        binding = await ProjectBindingRepository(session).get_by_id(binding_id)
        repo = OAuthConnectionRepository(session)
        service = JiraService(repo)
        
        token = await service._ensure_token(binding.user_id)
        api_url = f"https://api.atlassian.com/ex/jira/{binding.external_workspace_id}/rest/api/3/search/jql"
        jql = f'project = "{binding.external_resource_id}"'
        
        total_count = 0
        next_page = None
        
        print("Starting count...")
        async with httpx.AsyncClient() as client:
            while True:
                payload = {"jql": jql, "maxResults": 100, "fields": ["id"]}
                if next_page:
                    payload["nextPageToken"] = next_page
                
                resp = await client.post(
                    api_url,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                    json=payload
                )
                data = resp.json()
                issues = data.get("issues", [])
                total_count += len(issues)
                
                print(f"Counted {total_count} issues so far...")
                
                if data.get("isLast") or not data.get("nextPageToken"):
                    break
                next_page = data["nextPageToken"]
                
        print(f"Final Total Issues: {total_count}")

if __name__ == "__main__":
    asyncio.run(main())
