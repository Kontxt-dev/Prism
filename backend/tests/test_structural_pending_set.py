"""Contract tests for structural queue pending-SET to prevent drift scenarios."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from app.index import structural_queue


@pytest.fixture
def mock_redis():
    """Mock Redis client with SET operations."""
    redis = AsyncMock()
    redis.sadd = AsyncMock(return_value=1)
    redis.srem = AsyncMock(return_value=1)
    redis.scard = AsyncMock(return_value=0)
    redis.sismember = AsyncMock(return_value=True)
    redis.xadd = AsyncMock(return_value="1-0")
    redis.xreadgroup = AsyncMock(return_value=[])
    redis.xack = AsyncMock(return_value=1)
    redis.xautoclaim = AsyncMock(return_value=("index:structural:queue", [], "0-0"))
    redis.xgroup_create = AsyncMock()
    redis.expire = AsyncMock()
    redis.set = AsyncMock()
    redis.get = AsyncMock()
    redis.exists = AsyncMock(return_value=False)
    return redis


@pytest.mark.asyncio
async def test_enqueue_adds_to_pending_set_after_xadd(mock_redis):
    """Test that enqueue adds message_id to pending SET after XADD."""
    project_id = uuid4()
    user_id = uuid4()
    batch = {"index_generation": 1, "batch_seq": 0}
    message_id = "12345-0"
    
    mock_redis.xadd.return_value = message_id
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        await structural_queue.enqueue_structural_batch(
            user_id=user_id,
            project_id=project_id,
            batch=batch,
        )
    
    # Verify XADD was called first
    mock_redis.xadd.assert_called_once()
    
    # Verify SADD was called with the returned message_id
    mock_redis.sadd.assert_called_once()
    args = mock_redis.sadd.call_args[0]
    assert args[0] == f"index:structural:pending_set:{project_id}:1"
    assert args[1] == message_id


@pytest.mark.asyncio
async def test_process_removes_from_pending_set_on_success(mock_redis):
    """Test that processing removes message_id from pending SET on success."""
    project_id = uuid4()
    message_id = "12345-0"
    payload = {
        "user_id": str(uuid4()),
        "project_id": str(project_id),
        "batch": {
            "index_generation": 1,
            "batch_seq": 0,
            "status": "indexing_structural",
        },
        "retry_count": 0,
    }
    
    mock_redis.xreadgroup.return_value = [
        ("index:structural:queue", [(message_id, {"payload": json.dumps(payload)})])
    ]
    
    mock_project = MagicMock()
    mock_project.id = UUID(payload["project_id"])
    mock_project.user_id = UUID(payload["user_id"])
    mock_project.index_status = "indexing_structural"
    
    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    mock_session.commit = AsyncMock()
    
    mock_repo = AsyncMock()
    mock_repo.get_by_id = AsyncMock(return_value=mock_project)
    
    mock_service = MagicMock()
    mock_service.apply_agent_batch_internal = AsyncMock(return_value=(mock_project, 10, 50))
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        with patch("app.index.structural_queue.async_session_factory", return_value=mock_session):
            with patch("app.index.structural_queue.ProjectRepository", return_value=mock_repo):
                with patch("app.index.structural_queue.ProjectService", return_value=mock_service):
                    with patch("app.index.structural_queue.get_intelligence_repository"):
                        with patch("app.index.structural_queue.maybe_schedule_enrichment_after_structural"):
                            await structural_queue.process_structural_queue_once()
    
    # Verify SREM was called in the finally block
    mock_redis.srem.assert_called_once()
    args = mock_redis.srem.call_args[0]
    assert args[0] == f"index:structural:pending_set:{project_id}:1"
    assert args[1] == message_id


@pytest.mark.asyncio
async def test_process_removes_from_pending_set_on_failure(mock_redis):
    """Test that processing removes message_id from pending SET even on exception."""
    project_id = uuid4()
    message_id = "12345-0"
    payload = {
        "user_id": str(uuid4()),
        "project_id": str(project_id),
        "batch": {
            "index_generation": 1,
            "batch_seq": 0,
        },
        "retry_count": 0,
    }
    
    mock_redis.xreadgroup.return_value = [
        ("index:structural:queue", [(message_id, {"payload": json.dumps(payload)})])
    ]
    
    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        with patch("app.index.structural_queue.async_session_factory", return_value=mock_session):
            with patch("app.index.structural_queue.ProjectRepository") as MockRepo:
                MockRepo.return_value.get_by_id = AsyncMock(side_effect=RuntimeError("Test error"))
                with patch("app.index.structural_queue.get_intelligence_repository"):
                    await structural_queue.process_structural_queue_once()
    
    # Verify SREM was called in the finally block even though exception occurred
    mock_redis.srem.assert_called_once()
    args = mock_redis.srem.call_args[0]
    assert args[0] == f"index:structural:pending_set:{project_id}:1"
    assert args[1] == message_id


@pytest.mark.asyncio
async def test_retry_adds_new_message_to_pending_set(mock_redis):
    """Test that retry adds the new message_id to pending SET."""
    project_id = uuid4()
    old_message_id = "12345-0"
    new_message_id = "12346-0"
    payload = {
        "user_id": str(uuid4()),
        "project_id": str(project_id),
        "batch": {
            "index_generation": 1,
            "batch_seq": 0,
        },
        "retry_count": 0,
    }
    
    mock_redis.xreadgroup.return_value = [
        ("index:structural:queue", [(old_message_id, {"payload": json.dumps(payload)})])
    ]
    mock_redis.xadd.return_value = new_message_id
    
    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.__aexit__.return_value = None
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        with patch("app.index.structural_queue.async_session_factory", return_value=mock_session):
            with patch("app.index.structural_queue.ProjectRepository") as MockRepo:
                MockRepo.return_value.get_by_id = AsyncMock(side_effect=RuntimeError("Test error"))
                with patch("app.index.structural_queue.get_intelligence_repository"):
                    await structural_queue.process_structural_queue_once()
    
    # Verify old message was removed
    assert any(
        args[0] == f"index:structural:pending_set:{project_id}:1" and args[1] == old_message_id
        for args, _ in mock_redis.srem.call_args_list
    )
    
    # Verify new message was added to pending SET
    assert any(
        args[0] == f"index:structural:pending_set:{project_id}:1" and args[1] == new_message_id
        for args, _ in mock_redis.sadd.call_args_list
    )


@pytest.mark.asyncio
async def test_pending_count_uses_scard(mock_redis):
    """Test that pending count uses SCARD on the SET."""
    project_id = uuid4()
    index_generation = 1
    mock_redis.scard.return_value = 5
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        count = await structural_queue.structural_pending_count(project_id, index_generation)
    
    assert count == 5
    mock_redis.scard.assert_called_once()
    args = mock_redis.scard.call_args[0]
    assert args[0] == f"index:structural:pending_set:{project_id}:{index_generation}"


@pytest.mark.asyncio
async def test_recovery_checks_pending_set_membership(mock_redis):
    """Test that recovery checks if message is in pending SET before recovering."""
    project_id = uuid4()
    message_id = "12345-0"
    payload = {
        "user_id": str(uuid4()),
        "project_id": str(project_id),
        "batch": {
            "index_generation": 1,
            "batch_seq": 0,
        },
        "retry_count": 0,
    }
    
    # Message is NOT in pending SET
    mock_redis.sismember.return_value = False
    mock_redis.xautoclaim.return_value = (
        "index:structural:queue",
        [(message_id, {"payload": json.dumps(payload)})],
        "0-0",
    )
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        with patch("app.index.structural_queue.get_intelligence_repository"):
            recovered = await structural_queue._recover_stuck_messages()
    
    # Should not recover the message since it's not in pending SET
    assert recovered == 0
    mock_redis.sismember.assert_called_once()
    # Should not add a new message since it's not pending
    assert mock_redis.xadd.call_count == 0


@pytest.mark.asyncio
async def test_recovery_checks_batch_ledger_before_reapply(mock_redis):
    """Test that recovery checks sync_batch_ledger before re-applying."""
    project_id = uuid4()
    message_id = "12345-0"
    payload = {
        "user_id": str(uuid4()),
        "project_id": str(project_id),
        "batch": {
            "index_generation": 1,
            "batch_seq": 5,
        },
        "retry_count": 0,
    }
    
    # Message IS in pending SET
    mock_redis.sismember.return_value = True
    mock_redis.xautoclaim.return_value = (
        "index:structural:queue",
        [(message_id, {"payload": json.dumps(payload)})],
        "0-0",
    )
    
    mock_intel_repo = MagicMock()
    # Batch is already applied
    mock_intel_repo.is_batch_applied.return_value = True
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        with patch("app.index.structural_queue.get_intelligence_repository", return_value=mock_intel_repo):
            recovered = await structural_queue._recover_stuck_messages()
    
    # Should not recover since batch is already applied
    assert recovered == 0
    mock_intel_repo.is_batch_applied.assert_called_once_with(
        str(project_id), 5, source_stream="agent"
    )
    # Should remove from pending SET
    mock_redis.srem.assert_called_once()
    args = mock_redis.srem.call_args[0]
    assert args[0] == f"index:structural:pending_set:{project_id}:1"
    assert args[1] == message_id


@pytest.mark.asyncio
async def test_no_drift_on_worker_crash(mock_redis):
    """Test that worker crash doesn't cause pending count drift."""
    project_id = uuid4()
    message_id = "12345-0"
    
    # Simulate worker crash: message added to pending SET but not removed
    mock_redis.sismember.return_value = True
    
    # Check initial count
    mock_redis.scard.return_value = 1
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        count_before = await structural_queue.structural_pending_count(project_id, 1)
    assert count_before == 1
    
    # Simulate recovery removing the stuck message
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        await structural_queue._remove_pending(project_id, 1, message_id)
    
    # Verify count is accurate (SREM was called)
    mock_redis.srem.assert_called_once()
    args = mock_redis.srem.call_args[0]
    assert args[0] == f"index:structural:pending_set:{project_id}:1"
    assert args[1] == message_id


@pytest.mark.asyncio
async def test_concurrent_workers_no_drift(mock_redis):
    """Test that concurrent workers don't cause drift with SET operations."""
    project_id = uuid4()
    message_id_1 = "12345-0"
    message_id_2 = "12346-0"
    
    # Simulate two workers adding messages concurrently
    tasks = [
        structural_queue._add_pending(project_id, 1, message_id_1),
        structural_queue._add_pending(project_id, 1, message_id_2),
    ]
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        await asyncio.gather(*tasks)
    
    # Both SADD calls should succeed (SET is atomic)
    assert mock_redis.sadd.call_count == 2
    
    # Simulate both workers removing their messages
    mock_redis.scard.return_value = 0
    tasks = [
        structural_queue._remove_pending(project_id, 1, message_id_1),
        structural_queue._remove_pending(project_id, 1, message_id_2),
    ]
    
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        await asyncio.gather(*tasks)
    
    # Both SREM calls should succeed
    assert mock_redis.srem.call_count == 2
    
    # Final count should be 0 (no drift)
    with patch("app.index.structural_queue.get_redis", return_value=mock_redis):
        final_count = await structural_queue.structural_pending_count(project_id, 1)
    assert final_count == 0
