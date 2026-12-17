export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface UserInfo {
  id: number;
  tenant_id: string;
  email: string;
  role: string;
}

export interface ProductItem {
  id: number;
  sku: string;
  name: string;
  brand: string;
  seller: string;
  category: string;
  colour: string;
  sizes_uk: number[];
  apparel_sizes?: string[];
  web_source?: boolean;
  cached?: boolean;
  variant?: string;
  price_inr: number;
  stock: number | null;
  image_url: string;
  purchase_url: string;
  description: string;
}

export async function apiFetch<T>(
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
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.json();
}
