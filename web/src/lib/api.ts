export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");
function headers(json: boolean): HeadersInit {
  return json ? { "content-type": "application/json" } : {};
}

export async function api<T = any>(path: string, body?: unknown, method?: string): Promise<T> {
  const form = body instanceof FormData;
  const response = await fetch(`${API_URL}${path}`, {
    method: method ?? (body === undefined ? "GET" : "POST"),
    headers: headers(body !== undefined && !form),
    body: form ? body : body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(typeof detail.detail === "string" ? detail.detail : `Request failed (${response.status})`);
  }
  return response.json();
}

export const assetUrl = (path: string) => `${API_URL}${path}`;
export const feedUrl = (id: string, file: string) => `${API_URL}/api/feeds/${id}/${file}`;
export const wsUrl = (path: string) => `${API_URL.replace(/^http/, "ws")}${path}`;
