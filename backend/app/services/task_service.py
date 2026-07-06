from uuid import UUID

from app.core.enums import TaskStatus
from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import bind_context, get_logger
from app.engines.clarification_merger import merge_clarification_answers
from app.repositories.project_repository import ProjectRepository
from app.repositories.task_repository import TaskRepository
from app.schemas.intent import ParsedIntent
from app.schemas.task import TaskClarifyRequest, TaskCreateRequest, TaskDetailResponse, TaskResponse, build_task_detail_response

logger = get_logger(__name__)


class TaskService:
    def __init__(
        self,
        task_repository: TaskRepository,
        project_repository: ProjectRepository,
    ) -> None:
        self._tasks = task_repository
        self._projects = project_repository

    async def list_tasks(self, user_id: UUID, *, limit: int = 20) -> list[TaskResponse]:
        tasks = await self._tasks.list_recent_for_user(user_id, limit=limit)
        return [TaskResponse.model_validate(task) for task in tasks]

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

    async def get_task(self, user_id: UUID, task_id: UUID) -> TaskDetailResponse:
        task = await self._tasks.get_by_id_for_user(task_id, user_id)
        if task is None:
            raise NotFoundError("Task", str(task_id))

        bind_context(user_id=str(user_id), task_id=str(task.id))
        logger.info(
            "task.retrieved",
            user_id=str(user_id),
            task_id=str(task.id),
            status=task.status,
            has_parsed_intent=task.intent_json is not None,
        )

        return build_task_detail_response(task)

    async def clarify_task(
        self,
        user_id: UUID,
        task_id: UUID,
        body: TaskClarifyRequest,
    ) -> TaskResponse:
        task = await self._tasks.get_by_id_for_user(task_id, user_id)
        if task is None:
            raise NotFoundError("Task", str(task_id))

        if TaskStatus(task.status) != TaskStatus.CLARIFYING:
            raise ValidationError("Task is not awaiting clarification")

        if task.intent_json is None:
            raise ValidationError("Task has no parsed intent to clarify")

        intent = ParsedIntent.model_validate(task.intent_json)
        if not intent.missing_info:
            raise ValidationError("Task has no pending clarification questions")

        updated_intent = merge_clarification_answers(intent, body.answers)
        task.intent_json = updated_intent.model_dump(mode="json")

        if updated_intent.missing_info:
            task.status = TaskStatus.CLARIFYING
            resume_pipeline = False
        else:
            task.status = TaskStatus.PARSING
            resume_pipeline = True

        bind_context(user_id=str(user_id), task_id=str(task.id))
        logger.info(
            "task.clarified",
            user_id=str(user_id),
            task_id=str(task.id),
            answers_provided=len(body.answers),
            remaining_questions=len(updated_intent.missing_info),
            resume_pipeline=resume_pipeline,
        )

        if resume_pipeline:
            logger.info(
                "pipeline.resume_requested",
                user_id=str(user_id),
                task_id=str(task.id),
            )

        await self._tasks.session.flush()
        await self._tasks.session.refresh(task)
        return TaskResponse.model_validate(task)
