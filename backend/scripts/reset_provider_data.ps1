# Wipes all synced work_entities for one provider on one project, and resets
# the binding so the next sync is treated as a fresh first-time sync (cursor
# cleared, entity_count reset). Cascades to work_relations/context_relations/
# entity_timeline via FK ON DELETE CASCADE - no orphaned rows.
#
# Usage: .\reset_provider_data.ps1 <project_id> <provider>
# Example: .\reset_provider_data.ps1 d0d7af54-8aad-469d-871c-304c4c360562 notion

param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectId,

    [Parameter(Mandatory = $true)]
    [string]$Provider
)

$sql = @"
DELETE FROM work_entities WHERE project_id = '$ProjectId' AND provider = '$Provider';

UPDATE project_bindings
SET sync_cursor = NULL,
    entity_count = 0,
    sync_status = 'pending',
    sync_stage = NULL,
    sync_progress_completed = NULL,
    sync_progress_total = NULL,
    last_synced_at = NULL,
    last_error = NULL
WHERE project_id = '$ProjectId' AND provider = '$Provider'
RETURNING id, provider, sync_status, entity_count;
"@

docker exec prism-postgres-1 psql -U prism -d prism -c $sql
