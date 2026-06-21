from uuid import UUID

from app.core.enums import TaskStatus
from app.core.exceptions import NotFoundError
from app.core.logging import bind_context, get_logger
from app.repositories.project_repository import ProjectRepository
from app.repositories.task_repository import TaskRepository
from app.schemas.task import TaskCreateRequest, TaskResponse

logger = get_logger(__name__)


class TaskService:
    def __init__(
        self,
        task_repository: TaskRepository,
        project_repository: ProjectRepository,
    ) -> None:
        self._tasks = task_repository
        self._projects = project_repository

    async def create_task(self, user_id: UUID, body: TaskCreateRequest) -> TaskResponse:
        if body.project_id is not None:
            project = await self._projects.get_by_id_for_user(body.project_id, user_id)
            if project is None:
                raise NotFoundError("Project", str(body.project_id))

        task = await self._tasks.create(
            user_id=user_id,
            raw_input=body.raw_input.strip(),
            project_id=body.project_id,
        )

        bind_context(user_id=str(user_id), task_id=str(task.id))
        logger.info(
            "task.created",
            user_id=str(user_id),
            task_id=str(task.id),
            project_id=str(body.project_id) if body.project_id else None,
            status=TaskStatus.CREATED.value,
        )

        await self._tasks.session.refresh(task)
        return TaskResponse.model_validate(task)
