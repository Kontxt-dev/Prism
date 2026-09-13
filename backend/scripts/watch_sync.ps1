# Watch a Jira/Notion/Linear sync job's live progress and flag real hangs.
#
# Usage: .\watch_sync.ps1 notion
#        .\watch_sync.ps1 jira
#
# Polls project_bindings + the latest sync_job every 5s. Prints a line only
# when progress changes or something needs attention. Flags a STALL only
# when progress is frozen for ~60s AND a DB connection has sat idle-in-
# transaction that long AND there's been zero Voyage/Qdrant/Jira/Notion API
# activity in that window - a single slow item can freeze the counter for a
# bit without being a real hang, so all three conditions must hold.

param(
    [Parameter(Mandatory = $true)]
    [string]$Provider
)

$PollIntervalSec = 5
$StallThresholdPolls = 12   # ~60s of frozen progress before checking for a real hang
$IdleTxSeconds = 55

$lastCompleted = "__init__"
$stallPolls = 0

Write-Host "Watching '$Provider' sync (Ctrl+C to stop)..."

while ($true) {
    $query = @"
SELECT sj.status, pb.sync_stage, pb.sync_progress_completed, pb.sync_progress_total, sj.error
FROM project_bindings pb
LEFT JOIN sync_jobs sj ON sj.binding_id = pb.id
WHERE pb.provider = '$Provider'
ORDER BY sj.created_at DESC
LIMIT 1;
"@
    $row = docker exec prism-postgres-1 psql -U prism -d prism -t -A -F '|' -c $query
    $fields = $row -split '\|'
    $status = $fields[0]
    $stage = $fields[1]
    $completed = $fields[2]
    $total = $fields[3]
    $err = $fields[4]
    $ts = Get-Date -Format "HH:mm:ss"

    if ($status -eq "completed") {
        Write-Host "[$ts] DONE - completed. stage=$stage progress=$completed/$total"
        break
    }
    if ($status -eq "failed") {
        Write-Host "[$ts] FAILED - $err"
        break
    }

    if ($completed -eq $lastCompleted) {
        $stallPolls++
    } else {
        $stallPolls = 0
        $lastCompleted = $completed
        Write-Host "[$ts] progress: $completed/$total (stage=$stage, status=$status)"
    }

    if ($stallPolls -ge $StallThresholdPolls) {
        $idleTxQuery = "SELECT count(*) FROM pg_stat_activity WHERE datname='prism' AND state='idle in transaction' AND now()-query_start > interval '$IdleTxSeconds seconds';"
        $idleTx = (docker exec prism-postgres-1 psql -U prism -d prism -t -A -c $idleTxQuery).Trim()
        $recentActivity = (docker logs prism-backend-1 --since "${IdleTxSeconds}s" 2>&1 | Select-String -Pattern "voyageai|qdrant:6333|api.atlassian.com|api.notion.com").Count

        if ([int]$idleTx -gt 0 -and $recentActivity -eq 0) {
            Write-Host "[$ts] STALL DETECTED: no progress for $($stallPolls * $PollIntervalSec)s, $idleTx idle-in-transaction connection(s) >${IdleTxSeconds}s, zero external API activity"
            Write-Host "  known cause: voyageai SDK client has no timeout and can hang indefinitely on a stalled connection."
            Write-Host "  recovery: docker exec prism-backend-1 touch /app/app/main.py  (forces uvicorn's reloader to restart), then reconcile the stuck sync_jobs/project_bindings rows."
            break
        } else {
            Write-Host "[$ts] no progress for $($stallPolls * $PollIntervalSec)s but activity=$recentActivity idle_tx=$idleTx -- likely a slow item, continuing"
            $stallPolls = 0
        }
    }

    Start-Sleep -Seconds $PollIntervalSec
}
