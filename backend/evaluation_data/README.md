# Evaluation Data

This directory contains evaluation queries and baseline results for measuring Prism's retrieval quality.

## kontxt_eval_queries.jsonl

50 hand-crafted evaluation queries:
- 15 explicit Jira keys (e.g., "implement KAN-115")
- 15 semantic ticket searches (e.g., "what's the auth migration bug")
- 10 Notion page searches (e.g., "Auth architecture doc")
- 10 fuzzy searches (e.g., "login issue")

Each query includes:
- `id`: unique identifier
- `query`: natural language query
- `gold_work_key`: expected work item key (Jira or notion:id)
- `gold_files`: list of expected file paths
- `gold_symbols`: optional list of expected symbols
- `project_id`: project UUID

## baseline_results.json

Baseline evaluation results before implementing improvements. Run:

```bash
cd backend
python scripts/run_eval.py --queries evaluation_data/kontxt_eval_queries.jsonl --output evaluation_data/baseline_results.json
```

## Usage

Run evaluation:
```bash
python backend/scripts/run_eval.py --queries backend/evaluation_data/kontxt_eval_queries.jsonl
```

Compare against baseline:
```bash
python backend/scripts/compare_eval.py --baseline backend/evaluation_data/baseline_results.json --current eval_results.json
```
