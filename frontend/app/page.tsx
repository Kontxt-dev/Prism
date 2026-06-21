"use client";

import { useEffect, useState } from "react";
import { checkHealth } from "@/lib/api";

export default function Home() {
  const [apiStatus, setApiStatus] = useState<string>("checking…");

  useEffect(() => {
    checkHealth()
      .then((data) => setApiStatus(`${data.service} v${data.version} — ${data.status}`))
      .catch(() => setApiStatus("backend unreachable"));
  }, []);

  return (
    <main style={{ padding: "2rem", fontFamily: "system-ui, sans-serif", maxWidth: 640 }}>
      <h1 style={{ fontSize: "1.5rem", marginBottom: "0.5rem" }}>Prism</h1>
      <p style={{ color: "#666", marginBottom: "1.5rem" }}>
        Prompt orchestration — plan, scope, and optimize before you paste into Cursor.
      </p>
      <p style={{ fontSize: "0.875rem" }}>
        API: <code>{apiStatus}</code>
      </p>
    </main>
  );
}
