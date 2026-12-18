export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface AdminUser {
  id: number;
  tenant_id: string;
  email: string;
  role: string;
  totp_enabled?: boolean;
}

export async function adminFetch<T>(
  path: string,
  token: string | null,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  const res = await fetch(`${API_URL}${path}`, { ...options, headers, credentials: "include" });
  if (!res.ok) {
    if (token && res.status === 401) window.location.reload();
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(Array.isArray(err.detail) ? err.detail.map((x:any)=>x.msg).join(' ') : err.detail || `HTTP ${res.status}`);
  }
  return res.json();
}
