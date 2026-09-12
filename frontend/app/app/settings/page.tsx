"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ArrowRight, Building2, LogOut, Mail, Plug, User } from "lucide-react";
import { PageHeader } from "@/components/app/app-shell";
import { useAuth } from "@/components/providers/auth-provider";
import { Button } from "@/components/ui/button";
import { Container } from "@/components/ui/container";
import {
  addTeamMember,
  changePassword,
  formatApiError,
  getMyTeam,
  removeMember,
  updateMemberRole,
  type Team,
  type TeamRole,
} from "@/lib/api";
import { getStoredSession } from "@/lib/auth-storage";
import { cn } from "@/lib/utils";

type SettingsTab = "profile" | "password" | "team";

function InfoRow({
  icon: Icon,
  label,
  value,
}: {
  icon: React.ElementType;
  label: string;
  value?: string | null;
}) {
  if (!value) return null;
  return (
    <div className="flex items-start gap-4 border-b border-line py-4 last:border-0">
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-elevated">
        <Icon className="h-3.5 w-3.5 text-ink-muted" />
      </div>
      <div>
        <p className="text-[12px] font-medium text-ink-muted">{label}</p>
        <p className="mt-1 text-sm text-ink">{value}</p>
      </div>
    </div>
  );
}

function roleBadge(role: string) {
  return (
    <span className="badge-muted capitalize">{role}</span>
  );
}

export default function SettingsPage() {
  const router = useRouter();
  const { user, logout, applySession } = useAuth();
  const [tab, setTab] = useState<SettingsTab>("profile");
  const isTeamAdmin = user?.team?.role === "owner" || user?.team?.role === "admin";

  const initials = user?.full_name
    ? user.full_name
        .split(" ")
        .map((n) => n[0])
        .slice(0, 2)
        .join("")
        .toUpperCase()
    : user?.email?.[0]?.toUpperCase() ?? "?";

  const handleSignOut = () => {
    void logout().finally(() => router.push("/"));
  };

  const tabs: { id: SettingsTab; label: string; hidden?: boolean }[] = [
    { id: "profile", label: "Profile" },
    { id: "password", label: "Password" },
    { id: "team", label: "Team", hidden: !isTeamAdmin },
  ];

  return (
    <Container className="py-8 sm:py-10">
      <PageHeader
        eyebrow="Settings"
        title="Account"
        description="Manage your profile, password, and team."
      />

      <div className="mt-6 flex gap-2 border-b border-line">
        {tabs
          .filter((t) => !t.hidden)
          .map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={cn(
                "border-b-2 px-3 py-2 text-[13px] font-medium transition",
                tab === t.id
                  ? "border-brand text-ink"
                  : "border-transparent text-ink-muted hover:text-ink",
              )}
            >
              {t.label}
            </button>
          ))}
      </div>

      {tab === "profile" && (
        <div className="mt-8 grid gap-5 lg:grid-cols-[1fr_1.5fr]">
          <div className="card-elevated flex flex-col items-center gap-4 p-6 text-center light-edge">
            <div className="flex h-20 w-20 items-center justify-center rounded-full bg-grad-brand text-[22px] font-semibold text-white shadow-btn ring-4 ring-surface">
              {initials}
            </div>
            {user?.full_name && (
              <p className="font-display text-lg font-semibold text-ink">{user.full_name}</p>
            )}
            <p className="text-[13px] text-ink-soft">{user?.email}</p>
            {user?.team && (
              <p className="text-[12px] text-ink-muted">
                {user.team.name} · {user.team.role}
              </p>
            )}
            {user?.is_active && <span className="badge-emerald">Active account</span>}
            <div className="mt-2 w-full border-t border-line pt-4">
              <Button variant="danger" size="sm" onClick={handleSignOut} className="w-full">
                <LogOut className="h-3.5 w-3.5" />
                Sign out
              </Button>
            </div>
          </div>

          <div className="space-y-5">
            <div className="card-elevated px-5 py-2">
              <InfoRow icon={User} label="Full name" value={user?.full_name} />
              <InfoRow icon={Mail} label="Email address" value={user?.email} />
              <InfoRow icon={Building2} label="Company" value={user?.company} />
              {user?.job_title && <InfoRow icon={User} label="Job title" value={user.job_title} />}
            </div>

            <Link
              href="/app/connections"
              className="card-elevated group flex items-center justify-between gap-4 p-5 transition hover:-translate-y-0.5 hover:shadow-card-hover"
            >
              <div className="flex items-center gap-3">
                <div className="flex h-11 w-11 items-center justify-center rounded-[10px] bg-grad-sky text-brand">
                  <Plug className="h-5 w-5" strokeWidth={1.75} />
                </div>
                <div>
                  <h2 className="font-display text-[15px] font-semibold text-ink">Connections</h2>
                  <p className="mt-0.5 text-[13px] text-ink-muted">
                    Desktop Agent, GitHub, Jira, and extensions
                  </p>
                </div>
              </div>
              <ArrowRight className="h-4 w-4 text-ink-faint transition group-hover:translate-x-0.5 group-hover:text-brand" />
            </Link>
          </div>
        </div>
      )}

      {tab === "password" && <PasswordTab applySession={applySession} />}
      {tab === "team" && isTeamAdmin && user?.team && <TeamTab teamId={user.team.id} />}
    </Container>
  );
}

function PasswordTab({ applySession }: { applySession: (response: import("@/lib/api").AuthResponse) => void }) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);
    if (newPassword.length < 8) {
      setError("New password must be at least 8 characters");
      return;
    }
    if (newPassword !== confirm) {
      setError("Passwords do not match");
      return;
    }
    const token = getStoredSession()?.accessToken;
    if (!token) {
      setError("Sign in again to change your password");
      return;
    }
    setSubmitting(true);
    try {
      const response = await changePassword(token, currentPassword, newPassword);
      applySession(response);
      setCurrentPassword("");
      setNewPassword("");
      setConfirm("");
      setSuccess("Password updated.");
    } catch (err) {
      setError(formatApiError(err, "Could not update password"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form onSubmit={(e) => void onSubmit(e)} className="card-elevated mt-8 max-w-lg space-y-4 p-6">
      <div>
        <label htmlFor="current-password" className="mb-2 block text-[13px] font-medium text-ink-soft">
          Current password
        </label>
        <input
          id="current-password"
          type="password"
          autoComplete="current-password"
          value={currentPassword}
          onChange={(e) => setCurrentPassword(e.target.value)}
          className="premium-input h-11 w-full"
        />
      </div>
      <div>
        <label htmlFor="new-password" className="mb-2 block text-[13px] font-medium text-ink-soft">
          New password
        </label>
        <input
          id="new-password"
          type="password"
          autoComplete="new-password"
          minLength={8}
          required
          value={newPassword}
          onChange={(e) => setNewPassword(e.target.value)}
          className="premium-input h-11 w-full"
        />
      </div>
      <div>
        <label htmlFor="confirm-password" className="mb-2 block text-[13px] font-medium text-ink-soft">
          Confirm password
        </label>
        <input
          id="confirm-password"
          type="password"
          autoComplete="new-password"
          minLength={8}
          required
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
          className="premium-input h-11 w-full"
        />
      </div>
      {error && <p className="text-sm text-red-600 dark:text-red-300">{error}</p>}
      {success && <p className="text-sm text-emerald-700 dark:text-emerald-300">{success}</p>}
      <Button type="submit" variant="primary" disabled={submitting}>
        {submitting ? "Saving…" : "Update password"}
      </Button>
    </form>
  );
}

function TeamTab({ teamId }: { teamId: string }) {
  const [team, setTeam] = useState<Team | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Exclude<TeamRole, "owner">>("member");

  const load = useCallback(async () => {
    const token = getStoredSession()?.accessToken;
    if (!token) return;
    try {
      setTeam(await getMyTeam(token));
    } catch (err) {
      setError(formatApiError(err, "Could not load team"));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const onAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    const token = getStoredSession()?.accessToken;
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await addTeamMember(token, teamId, {
        first_name: firstName.trim(),
        last_name: lastName.trim(),
        email: email.trim(),
        password,
        role,
      });
      setFirstName("");
      setLastName("");
      setEmail("");
      setPassword("");
      setRole("member");
      await load();
    } catch (err) {
      setError(formatApiError(err, "Could not add member"));
    } finally {
      setBusy(false);
    }
  };

  const onRoleChange = async (userId: string, nextRole: TeamRole) => {
    const token = getStoredSession()?.accessToken;
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await updateMemberRole(token, teamId, userId, nextRole);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Could not update role"));
    } finally {
      setBusy(false);
    }
  };

  const onRemove = async (userId: string) => {
    const token = getStoredSession()?.accessToken;
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      await removeMember(token, teamId, userId);
      await load();
    } catch (err) {
      setError(formatApiError(err, "Could not deactivate member"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-8 space-y-6">
      {error && <p className="text-sm text-red-600 dark:text-red-300">{error}</p>}

      <div className="card-elevated overflow-hidden">
        <div className="border-b border-line px-5 py-3">
          <h2 className="font-display text-[15px] font-semibold text-ink">Members</h2>
          <p className="mt-0.5 text-[13px] text-ink-muted">{team?.name}</p>
        </div>
        <div className="divide-y divide-line">
          {(team?.members ?? []).map((member) => {
            const name = [member.first_name, member.last_name].filter(Boolean).join(" ") || member.full_name || member.email;
            return (
              <div key={member.id} className="flex flex-wrap items-center gap-3 px-5 py-3">
                <div className="flex h-8 w-8 items-center justify-center rounded-full bg-brand text-[11px] font-semibold text-white">
                  {name.slice(0, 2).toUpperCase()}
                </div>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-ink">{name}</p>
                  <p className="truncate text-[12px] text-ink-muted">{member.email}</p>
                </div>
                {roleBadge(member.role)}
                <select
                  className="premium-input h-8 w-[110px] text-[12px]"
                  value={member.role}
                  disabled={busy}
                  onChange={(e) => void onRoleChange(member.id, e.target.value as TeamRole)}
                >
                  <option value="owner">owner</option>
                  <option value="admin">admin</option>
                  <option value="member">member</option>
                  <option value="viewer">viewer</option>
                </select>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  onClick={() => void onRemove(member.id)}
                >
                  Deactivate
                </Button>
              </div>
            );
          })}
        </div>
      </div>

      <form onSubmit={(e) => void onAdd(e)} className="card-elevated max-w-lg space-y-4 p-6">
        <h2 className="font-display text-[15px] font-semibold text-ink">Add member</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-ink-soft">First name</label>
            <input
              required
              value={firstName}
              onChange={(e) => setFirstName(e.target.value)}
              className="premium-input h-10 w-full"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-ink-soft">Last name</label>
            <input
              required
              value={lastName}
              onChange={(e) => setLastName(e.target.value)}
              className="premium-input h-10 w-full"
            />
          </div>
        </div>
        <div>
          <label className="mb-1.5 block text-[12px] font-medium text-ink-soft">Email</label>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="premium-input h-10 w-full"
          />
        </div>
        <div>
          <label className="mb-1.5 block text-[12px] font-medium text-ink-soft">Password</label>
          <input
            type="password"
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="premium-input h-10 w-full"
          />
        </div>
        <div>
          <label className="mb-1.5 block text-[12px] font-medium text-ink-soft">Role</label>
          <select
            className="premium-input h-10 w-full"
            value={role}
            onChange={(e) => setRole(e.target.value as Exclude<TeamRole, "owner">)}
          >
            <option value="admin">admin</option>
            <option value="member">member</option>
            <option value="viewer">viewer</option>
          </select>
        </div>
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "Adding…" : "Add member"}
        </Button>
      </form>
    </div>
  );
}
