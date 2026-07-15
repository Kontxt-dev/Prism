from __future__ import annotations



from app.db.models.work_entity import WorkEntity





class PermissionFilter:

    """Filters work entities based on ingested permission snapshots."""



    def can_view(self, entity: WorkEntity, *, user_id: str) -> bool:

        snapshot = entity.permission_snapshot_json or {}

        metadata = entity.metadata_json or {}

        visibility = snapshot.get("visibility", "project")

        if visibility == "project":

            return True



        allowed_users: list[str] = snapshot.get("allowed_users") or []

        allowed_groups: list[str] = snapshot.get("allowed_groups") or []



        assignee_id = (

            snapshot.get("assignee_account_id")

            or metadata.get("assignee_account_id")

        )

        reporter_id = (

            snapshot.get("reporter_account_id")

            or metadata.get("reporter_account_id")

        )



        if allowed_users:

            return user_id in allowed_users



        if allowed_groups:

            user_groups = snapshot.get("user_groups") or []

            return bool(set(allowed_groups) & set(user_groups))



        if visibility in {"private", "restricted", "assignee_only"}:

            return user_id in {assignee_id, reporter_id}



        return False



    def filter_entities(self, entities: list[WorkEntity], *, user_id: str) -> list[WorkEntity]:

        return [entity for entity in entities if self.can_view(entity, user_id=user_id)]



    def assert_can_view(self, entity: WorkEntity, *, user_id: str) -> None:

        from app.core.exceptions import ForbiddenError



        if not self.can_view(entity, user_id=user_id):

            issue_key = (entity.metadata_json or {}).get("issue_key") or entity.external_id

            raise ForbiddenError(f"You do not have permission to view work item {issue_key}")

