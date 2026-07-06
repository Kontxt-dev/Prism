import { authJson } from "@/lib/api-client";
import type {
  Project,
  ProjectConnectRequest,
  ProjectFile,
  ProjectList,
  ReindexResponse,
  RelevantFilesRequest,
  ScoredFile,
} from "@/lib/types/backend";

export async function listProjects(): Promise<ProjectList> {
  return authJson<ProjectList>("/api/v1/registry/projects");
}

export async function getProject(projectId: string): Promise<Project> {
  return authJson<Project>(`/api/v1/registry/projects/${projectId}`);
}

export async function connectProject(body: ProjectConnectRequest): Promise<Project> {
  return authJson<Project>("/api/v1/registry/projects", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function removeProject(projectId: string): Promise<void> {
  await authJson<void>(`/api/v1/registry/projects/${projectId}`, {
    method: "DELETE",
  });
}

export async function reindexProject(projectId: string, deep = false): Promise<ReindexResponse> {
  return authJson<ReindexResponse>(
    `/api/v1/registry/projects/${projectId}/reindex?deep=${deep}`,
    { method: "POST" },
  );
}

export async function listProjectFiles(projectId: string, limit = 100): Promise<ProjectFile[]> {
  return authJson<ProjectFile[]>(`/api/v1/registry/projects/${projectId}/files?limit=${limit}`);
}

export async function findRelevantFiles(projectId: string, body: RelevantFilesRequest): Promise<ScoredFile[]> {
  return authJson<ScoredFile[]>(`/api/v1/registry/projects/${projectId}/relevant-files`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}
