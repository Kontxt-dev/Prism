import pytest

from app.project_eval.live import force_loopback, is_loopback_url
from app.project_eval.rpc_bridge import reply_ttl_sec, resolve_rpc_timeout, worker_call
from uuid import uuid4


def test_loopback_allow_public_deny_ipaddress():
    assert is_loopback_url("http://127.0.0.1:9/")
    assert is_loopback_url("http://[::1]/")
    assert not is_loopback_url("http://8.8.8.8/")
    assert not is_loopback_url("http://1.1.1.1/")


def test_force_loopback_rewrites_host():
    out = force_loopback("http://example.com:8080/health")
    assert out is not None
    assert "127.0.0.1" in out
    assert is_loopback_url(out)


def test_join_loopback_url_path_only_needs_listen_base():
    from app.project_eval.live import join_loopback_url

    assert join_loopback_url("/users") is None
    joined = join_loopback_url("/users", ["http://127.0.0.1:8000"])
    assert joined == "http://127.0.0.1:8000/users"
    assert is_loopback_url(joined)


def test_cli_argv_splits_script_string():
    from app.project_eval.live import cli_argv_from_script

    assert cli_argv_from_script("node server.js") == ["node", "server.js"]
    assert cli_argv_from_script("") is None


def test_resolve_rpc_timeout_prefers_payload_then_params_plus_slack():
    assert resolve_rpc_timeout({"timeout_sec": 210}, 180) == 210.0
    assert resolve_rpc_timeout({"params": {"timeout_sec": 180}}, 180) == 210.0
    assert resolve_rpc_timeout({}, 180) == 180.0
    assert reply_ttl_sec(210) >= 240
    assert reply_ttl_sec(1) == 120


@pytest.mark.asyncio
async def test_worker_times_out_without_subscriber(client):
    with pytest.raises(TimeoutError):
        await worker_call(
            device_id=uuid4(),
            rpc_type="http_probe",
            params={"url": "http://127.0.0.1/"},
            timeout=1,
        )
