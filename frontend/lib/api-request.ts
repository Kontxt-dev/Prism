const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export function getApiBaseUrl(): string {
  return API_URL;
}

/** Headers for all browser → API requests (incl. ngrok free-tier bypass). */
export function withApiHeaders(headers?: HeadersInit): Headers {
  const merged = new Headers(headers);
  if (API_URL.includes("ngrok")) {
    merged.set("ngrok-skip-browser-warning", "true");
  }
  return merged;
}

export function apiUrl(path: string): string {
  return `${API_URL}${path}`;
}
