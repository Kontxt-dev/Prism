from uuid import UUID

from app.core.enums import ApprovalMode
from app.core.exceptions import NotFoundError
from app.core.logging import bind_context, get_logger
from app.repositories.prompt_node_repository import PromptNodeRepository
from app.repositories.prompt_run_repository import PromptRunRepository
from app.repositories.task_repository import TaskRepository
from app.schemas.prompt_run import (
    PromptNodeResponse,
    PromptRunCreateRequest,
    PromptRunResponse,
    build_prompt_node_response,
    build_prompt_run_response,
)
from app.services.context_assembler import ContextAssembler
from app.services.user_preference_service import UserPreferenceService

logger = get_logger(__name__)


class PromptRunService:
    def __init__(
        self,
        task_repository: TaskRepository,
        prompt_run_repository: PromptRunRepository,
        prompt_node_repository: PromptNodeRepository,
        context_assembler: ContextAssembler,
        preference_service: UserPreferenceService,
    ) -> None:
        self._tasks = task_repository
        self._runs = prompt_run_repository
        self._nodes = prompt_node_repository
        self._context = context_assembler
        self._preferences = preference_service

    async def create_run(
        self,
        user_id: UUID,
        task_id: UUID,
        body: PromptRunCreateRequest,
    ) -> PromptRunResponse:
        task = await self._tasks.get_by_id_for_user(task_id, user_id)
        if task is None:
            raise NotFoundError("Task", str(task_id))

        preferences = await self._preferences.get_or_create(user_id)
        approval_mode = body.approval_mode or ApprovalMode(preferences.default_approval_mode)

        run = await self._runs.create(
            user_id=user_id,
            task_id=task_id,
            approval_mode=approval_mode,
        )

        if body.graph_json is not None:
            run.graph_json = body.graph_json
            await self._runs.session.flush()

        await self._context.bootstrap_run_context(
            user_id=user_id,
            run_id=run.id,
            session_id=body.session_id,
            project_id=task.project_id,
            original_input=task.raw_input,
            persist_snapshot=True,
        )

        await self._runs.session.refresh(run)

        bind_context(user_id=str(user_id), task_id=str(task_id), run_id=str(run.id))
        logger.info(
            "prompt_run.created",
            user_id=str(user_id),
            task_id=str(task_id),
            run_id=str(run.id),
            approval_mode=approval_mode.value,
            has_graph=run.graph_json is not None,
            has_scope_policy=run.scope_policy_json is not None,
        )

        return build_prompt_run_response(run)

    async def list_runs_for_task(self, user_id: UUID, task_id: UUID) -> list[PromptRunResponse]:
        task = await self._tasks.get_by_id_for_user(task_id, user_id)
        if task is None:
            raise NotFoundError("Task", str(task_id))

        runs = await self._runs.list_for_task(task_id, user_id)

        bind_context(user_id=str(user_id), task_id=str(task_id))
        logger.info(
            "prompt_run.listed_for_task",
            user_id=str(user_id),
            task_id=str(task_id),
            run_count=len(runs),
        )

        return [build_prompt_run_response(run) for run in runs]

    async def get_run(self, user_id: UUID, run_id: UUID) -> PromptRunResponse:
        run = await self._runs.get_by_id_for_user(run_id, user_id)
        if run is None:
            raise NotFoundError("PromptRun", str(run_id))

        bind_context(user_id=str(user_id), run_id=str(run.id))
        logger.info(
            "prompt_run.retrieved",
            user_id=str(user_id),
            run_id=str(run.id),
            status=run.status,
            has_graph=run.graph_json is not None,
        )

        return build_prompt_run_response(run)

    async def list_run_nodes(self, user_id: UUID, run_id: UUID) -> list[PromptNodeResponse]:
        run = await self._runs.get_by_id_for_user(run_id, user_id)
        if run is None:
            raise NotFoundError("PromptRun", str(run_id))

        nodes = await self._nodes.list_for_run(run_id)

        bind_context(user_id=str(user_id), run_id=str(run.id))
        logger.info(
            "prompt_run.nodes_listed",
            user_id=str(user_id),
            run_id=str(run.id),
            node_count=len(nodes),
        )

        return [build_prompt_node_response(node) for node in nodes]
