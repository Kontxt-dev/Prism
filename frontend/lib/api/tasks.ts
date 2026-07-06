import { authJson } from "@/lib/api-client";
import type { PromptNode, PromptRun, Task, TaskDetail } from "@/lib/types/backend";

export async function listTasks(limit = 10): Promise<Task[]> {
  return authJson<Task[]>(`/api/v1/tasks?limit=${limit}`);
}

export async function createTask(rawInput: string, projectId?: string): Promise<Task> {
  return authJson<Task>("/api/v1/tasks", {
    method: "POST",
    body: JSON.stringify({
      raw_input: rawInput,
      project_id: projectId ?? null,
    }),
  });
}

export async function getTask(taskId: string): Promise<TaskDetail> {
  return authJson<TaskDetail>(`/api/v1/tasks/${taskId}`);
}

export async function clarifyTask(
  taskId: string,
  answers: Record<string, string>,
): Promise<Task> {
  return authJson<Task>(`/api/v1/tasks/${taskId}/clarify`, {
    method: "POST",
    body: JSON.stringify({ answers }),
  });
}

export async function createRun(
  taskId: string,
  options?: { approval_mode?: string; session_id?: string },
): Promise<PromptRun> {
  return authJson<PromptRun>(`/api/v1/tasks/${taskId}/runs`, {
    method: "POST",
    body: JSON.stringify(options ?? {}),
  });
}

export async function listTaskRuns(taskId: string): Promise<PromptRun[]> {
  return authJson<PromptRun[]>(`/api/v1/tasks/${taskId}/runs`);
}

export async function getRun(runId: string): Promise<PromptRun> {
  return authJson<PromptRun>(`/api/v1/runs/${runId}`);
}

export async function listRunNodes(runId: string): Promise<PromptNode[]> {
  return authJson<PromptNode[]>(`/api/v1/runs/${runId}/nodes`);
}
