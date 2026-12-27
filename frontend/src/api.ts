// Thin client for the Twiggy REST API and the Genie event stream. The token stays in sessionStorage for this tab.

export type VegType = "veg" | "egg" | "nonveg";

export interface Line {
  dish_id: string;
  name: string;
  unit_price_inr: number;
  quantity: number;
  line_total_inr: number;
  veg_type?: VegType;
  jain_friendly?: boolean;
  allergens?: string[];
}

export interface Cart {
  restaurant: { restaurant_id: string; name: string } | null;
  lines: Line[];
  total_inr: number;
  eta_minutes: number | null;
}

export interface Preview {
  restaurant: { restaurant_id: string; name: string };
  lines: Line[];
  total_inr: number;
  eta_minutes: number | null;
  delivery: { address_line: string; approximate: boolean };
  requires_reconfirmation: boolean;
  warnings: string[];
  expires_at: string;
}

export interface PlacedOrder {
  order_id: string;
  total_inr: number;
  eta_minutes: number;
}

export interface Trace {
  tool: string;
  ok: boolean;
  error_code: string | null;
  latency_ms: number;
}

export interface Profile {
  city: string;
  diet: string;
  allergens: string[];
  untracked_allergens: string[];
  budget_inr: number | null;
  address_line: string;
  delivery_point_source: "city_centroid" | "user_supplied";
}

export interface ProfileFields {
  diet: string;
  allergens: string[];
  city: string;
  budget?: number;
}

export interface SignupFields extends ProfileFields {
  email: string;
  password: string;
  address_line?: string;
  delivery_lat?: number;
  delivery_lng?: number;
}

export interface TrackInfo {
  order_id: string;
  status: string;
  expected_delivery_at: string;
  cancellable: boolean;
}

export interface Usual {
  restaurant_name: string;
  times_ordered: number;
  items: { name: string; quantity: number }[];
  last_total_inr: number;
}

export type StatusEvent =
  | { type: "status"; order_id: string; status: string; at: string }
  | { type: "ping" }
  | { type: "end"; status: string };

export type GenieEvent =
  | { type: "message_delta"; text: string }
  | { type: "message"; text: string; kind: "text" | "preview" | "placed" }
  | ({ type: "trace" } & Trace & { arguments: Record<string, unknown> })
  | { type: "cart"; cart: Cart | null }
  | { type: "preview"; preview: Preview }
  | { type: "order"; order: PlacedOrder }
  | { type: "approval"; verdict: string }
  | { type: "usage"; provider: string; model: string; latency_ms: number; input_tokens: number;
      output_tokens: number; fallback_reason: string | null; fallback_from: string | null }
  | { type: "done"; session_version: number; state: string }
  | { type: "error"; code: string; message: string };

const TOKEN_KEY = "twiggy.token";

export const tokenStore = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (t: string) => sessionStorage.setItem(TOKEN_KEY, t),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
};

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = tokenStore.get();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body) headers.set("Content-Type", "application/json");
  const res = await fetch(path, { ...init, headers });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = body?.error ?? {};
    const detail = Array.isArray(body?.detail) ? "Check the highlighted fields." : body?.detail;
    throw new ApiError(res.status, err.code ?? "HTTP_" + res.status, err.message ?? detail ?? "The request failed.");
  }
  return body as T;
}

export const api = {
  evalToken: (body: ProfileFields) =>
    request<{ token: string }>("/api/eval/token", { method: "POST", body: JSON.stringify(body) }),
  signup: (body: SignupFields) =>
    request<{ token: string }>("/api/auth/signup", { method: "POST", body: JSON.stringify(body) }),
  login: (email: string, password: string) =>
    request<{ token: string }>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  profile: () => request<Profile>("/api/me/profile"),
  updateAddress: (address_line: string, lat?: number, lng?: number) =>
    request<Profile>("/api/me/profile", {
      method: "PATCH",
      body: JSON.stringify({ address_line, ...(lat != null && lng != null ? { delivery_lat: lat, delivery_lng: lng } : {}), confirm: true }),
    }),
  cart: () => request<Cart>("/api/cart"),
  newSession: () => request<{ session_id: string; version: number }>("/api/genie/sessions", { method: "POST" }),
  track: (id: string) => request<TrackInfo>(`/api/orders/${id}`),
  usual: () => request<{ usual: Usual | null }>("/api/genie/usual"),
  cancel: (id: string) => request<TrackInfo>(`/api/orders/${id}/cancel`, { method: "POST", body: "{}" }),
};

/** Sends one chat turn and yields Genie's server-sent events as they arrive. */
export async function* sendMessage(sessionId: string, text: string, version: number): AsyncGenerator<GenieEvent> {
  const res = await fetch(`/api/genie/sessions/${sessionId}/messages`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${tokenStore.get() ?? ""}` },
    body: JSON.stringify({ text, session_version: version }),
  });
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, body?.error?.code ?? "HTTP_" + res.status, body?.error?.message ?? "Genie is unavailable.");
  }
  yield* readEvents<GenieEvent>(res);
}


/** Reads a Server-Sent Events body and yields each event's JSON payload. */
async function* readEvents<T>(res: Response): AsyncGenerator<T> {
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let cut: number;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const data = block.split("\n").find((l) => l.startsWith("data: "));
      if (data) yield JSON.parse(data.slice(6)) as T;
    }
  }
}

/** Live order tracking (G3): the server pushes one event per status change until the order is delivered or cancelled. */
export async function* liveStatus(orderId: string, signal: AbortSignal): AsyncGenerator<StatusEvent> {
  const res = await fetch(`/api/orders/${orderId}/events`, {
    headers: { Authorization: `Bearer ${tokenStore.get() ?? ""}` }, signal,
  });
  if (!res.ok || !res.body) throw new ApiError(res.status, "HTTP_" + res.status, "Live tracking is unavailable.");
  yield* readEvents<StatusEvent>(res);
}
