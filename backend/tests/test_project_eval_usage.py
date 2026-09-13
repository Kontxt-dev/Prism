from app.observability.usage_context import (
    OP_EVAL_ARCHITECTURE,
    OP_EVAL_CONTRACT,
    OP_EVAL_HONESTY,
    OP_EVAL_MAP,
    OP_EVAL_MUTANT,
    OP_EVAL_SECURITY,
    OP_EVAL_TESTS,
    OP_EVAL_VALIDATE,
    OP_EVAL_WRITER,
    KNOWN_OPERATIONS,
    current_usage_context,
    usage_scope,
)


def test_eval_ops_are_known():
    for op in (
        OP_EVAL_MAP,
        OP_EVAL_HONESTY,
        OP_EVAL_CONTRACT,
        OP_EVAL_TESTS,
        OP_EVAL_ARCHITECTURE,
        OP_EVAL_SECURITY,
        OP_EVAL_VALIDATE,
        OP_EVAL_WRITER,
        OP_EVAL_MUTANT,
    ):
        assert op in KNOWN_OPERATIONS
        assert op.startswith("eval.")


def test_usage_scope_records_operation():
    with usage_scope(operation=OP_EVAL_MAP, user_id="u", project_id="p", correlation_id="r"):
        ctx = current_usage_context()
        assert ctx is not None
        assert ctx.operation == OP_EVAL_MAP
        assert ctx.user_id == "u"
        assert ctx.project_id == "p"
        assert ctx.correlation_id == "r"
