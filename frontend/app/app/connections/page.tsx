"use client";

import { useCallback, useMemo, useState } from "react";
import { LoadingState, PageHeader } from "@/components/app/app-shell";
import { ConnectCursorModal } from "@/components/app/connect-cursor-modal";
import { ConnectionCard } from "@/components/app/connection-card";
import { useAsyncData } from "@/lib/hooks/use-async-data";
import { Container } from "@/components/ui/container";
import { CONNECTOR_ACCENT, CONNECTOR_CATEGORY_LABELS } from "@/config/connectors";
import {
  disconnectConnection,
  listConnections,
  startPairing,
} from "@/lib/api/connections";
import { bridgeManageBatUrl } from "@/lib/bridge-client";
import type { ConnectorCategory, ConnectorWithState, PairStartResponse } from "@/lib/types/backend";

export default function ConnectionsPage() {
  const { data, loading, error, reload } = useAsyncData(() => listConnections());
  const [busySlug, setBusySlug] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [pairing, setPairing] = useState<PairStartResponse | null>(null);

  const grouped = useMemo(() => {
    if (!data) return new Map<ConnectorCategory, ConnectorWithState[]>();
    const map = new Map<ConnectorCategory, ConnectorWithState[]>();
    for (const item of data.connectors) {
      const category = item.connector.category;
      const list = map.get(category) ?? [];
      list.push(item);
      map.set(category, list);
    }
    return map;
  }, [data]);

  const handleConnect = async (slug: string) => {
    setBusySlug(slug);
    setMessage(null);
    try {
      const started = await startPairing(slug);
      setPairing(started);
      setModalOpen(true);
    } catch (err) {
      setMessage(formatApiError(err, "Could not start pairing"));
    } finally {
      setBusySlug(null);
    }
  };

  const handleConnected = useCallback(() => {
    setModalOpen(false);
    setPairing(null);
    reload();
  }, [reload]);

  const handleRetryConnect = async () => {
    setBusySlug("cursor");
    setMessage(null);
    try {
      const started = await startPairing("cursor");
      setPairing(started);
    } catch (err) {
      setMessage(formatApiError(err, "Could not start pairing"));
    } finally {
      setBusySlug(null);
    }
  };

  const handleManageBridge = (slug: string) => {
    if (slug !== "cursor") return;
    const url = bridgeManageBatUrl();
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "Manage-Prism-Bridge.bat";
    anchor.click();
  };

  const handleDisconnect = async (slug: string) => {
    setBusySlug(slug);
    setMessage(null);
    try {
      await disconnectConnection(slug);
      reload();
      setMessage("Disconnected");
    } catch (err) {
      setMessage(formatApiError(err, "Could not disconnect"));
    } finally {
      setBusySlug(null);
    }
  };

  if (loading && !data) return <LoadingState message="Loading connections…" />;
  if ((error && !data) || !data) {
    return (
      <Container className="py-12">
        <p className="text-red-200/90">{error ?? "Could not load connections"}</p>
        {error?.toLowerCase().includes("rate limit") && (
          <button
            type="button"
            onClick={() => reload()}
            className="mt-4 text-sm text-prism-cyan/80 hover:text-prism-cyan"
          >
            Wait a minute, then retry
          </button>
        )}
      </Container>
    );
  }

  return (
    <>
      <Container className="py-10 sm:py-12">
        <PageHeader
          eyebrow="Connections"
          title="Connect your stack"
          description="Wire Prism to the tools you already use. Context flows in via MCP and OAuth — no copy-pasting fat context bundles."
        />

        {message && (
          <p className="mt-6 rounded-xl border border-white/[0.08] bg-white/[0.03] px-4 py-3 text-sm text-white/55">
            {message}
          </p>
        )}

        <div className="mt-10 space-y-12">
          {Array.from(grouped.entries()).map(([category, items]) => (
            <section key={category}>
              <p className="font-mono text-[10px] uppercase tracking-wider text-white/35">
                {CONNECTOR_CATEGORY_LABELS[category]}
              </p>
              <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
                {items?.map((item) => (
                  <ConnectionCard
                    key={item.connector.slug}
                    item={item}
                    accent={CONNECTOR_ACCENT[item.connector.slug] ?? "cyan"}
                    busy={busySlug === item.connector.slug}
                    onConnect={() => void handleConnect(item.connector.slug)}
                    onManage={() => handleManageBridge(item.connector.slug)}
                    onDisconnect={() => void handleDisconnect(item.connector.slug)}
                  />
                ))}
              </div>
            </section>
          ))}
        </div>
      </Container>

      <ConnectCursorModal
        open={modalOpen}
        pairing={pairing}
        onClose={() => {
          setModalOpen(false);
          setPairing(null);
        }}
        onConnected={handleConnected}
        onRetryConnect={handleRetryConnect}
      />
    </>
  );
}
