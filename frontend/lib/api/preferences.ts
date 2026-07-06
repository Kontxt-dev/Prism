import { authJson } from "@/lib/api-client";
import type {
  OnboardingPayload,
  OnboardingResult,
  PolicyPreview,
  PreferenceAuditEntry,
  PreferencePreset,
  UserPreferences,
} from "@/lib/types/backend";

export async function getPreferences(): Promise<UserPreferences> {
  return authJson<UserPreferences>("/api/v1/users/me/preferences");
}

export async function updatePreferences(
  body: Partial<{
    output_style: string;
    expertise_level: string;
    preferred_model: string | null;
    domain_tags: string[];
    constraints: string | null;
    default_mode: string;
    default_approval_mode: string;
    change_budget: UserPreferences["change_budget"];
    auto_learn_preferences: boolean;
  }>,
): Promise<UserPreferences> {
  return authJson<UserPreferences>("/api/v1/users/me/preferences", {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function getPolicyPreview(projectId?: string): Promise<PolicyPreview> {
  const query = projectId ? `?project_id=${projectId}` : "";
  return authJson<PolicyPreview>(`/api/v1/users/me/policy-preview${query}`);
}

export async function applyOnboarding(body: OnboardingPayload): Promise<OnboardingResult> {
  return authJson<OnboardingResult>("/api/v1/users/me/onboarding", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function skipOnboarding(): Promise<void> {
  await authJson<void>("/api/v1/users/me/onboarding/skip", { method: "POST" });
}

export async function listPresets(): Promise<PreferencePreset[]> {
  return authJson<PreferencePreset[]>("/api/v1/users/me/preferences/presets");
}

export async function applyPreset(presetId: string): Promise<UserPreferences> {
  return authJson<UserPreferences>(`/api/v1/users/me/preferences/presets/${presetId}`, {
    method: "POST",
  });
}

export async function updateLearningSettings(autoLearn: boolean): Promise<UserPreferences> {
  return authJson<UserPreferences>("/api/v1/users/me/preferences/learning-settings", {
    method: "PATCH",
    body: JSON.stringify({ auto_learn_preferences: autoLearn }),
  });
}

export async function resetLearnedPreferences(): Promise<UserPreferences> {
  return authJson<UserPreferences>("/api/v1/users/me/preferences/reset-learned", {
    method: "POST",
  });
}

export async function resetPreferencesToDefaults(): Promise<UserPreferences> {
  return authJson<UserPreferences>("/api/v1/users/me/preferences/reset-defaults", {
    method: "POST",
  });
}

export async function listPreferenceAudit(limit = 20): Promise<PreferenceAuditEntry[]> {
  return authJson<PreferenceAuditEntry[]>(
    `/api/v1/users/me/preferences/audit?limit=${limit}`,
  );
}

export function needsOnboarding(prefs: UserPreferences): boolean {
  return !prefs.onboarding_completed_at && !prefs.onboarding_skipped;
}
