export type Category =
  | "Hero"
  | "Fruit"
  | "Colour"
  | "Animal"
  | "Food"
  | "Sports"
  | "Custom";

export type Card = { id: string; category: Category; value: string; emoji: string };
export type Player = {
  id: string;
  name: string;
  avatar: string;
  ready: boolean;
  has_favorites: boolean;
  category?: Category | null;
  favorite?: string | null;
  active: boolean;
  hand_count: number;
};
export type Ranking = { player_id: string; name: string; position: number };
export type RoomState = {
  code: string;
  mode: "multiplayer" | "local";
  status: "lobby" | "game" | "finished";
  category: Category;
  host_id: string;
  direction: "clockwise" | "anticlockwise";
  players: Player[];
  current_turn: string | null;
  round: number;
  rankings: Ranking[];
  last_event: { type: string; message: string } | null;
  hand: Card[];
};
export type Credential = { player_id: string; token: string };

type RoomResponse = { room: RoomState };
type JoinResponse = RoomResponse & Credential;

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");

function apiUrl(path: string): string {
  return `${API_BASE_URL}${path}`;
}

async function request<T>(path: string, token?: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(apiUrl(path), { ...init, headers });
  const body = (await response.json().catch(() => ({}))) as {
    detail?: string | { msg?: string }[];
  };
  if (!response.ok) {
    const detail = Array.isArray(body.detail)
      ? body.detail.map((issue) => issue.msg ?? "Invalid input").join(", ")
      : body.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return body as T;
}

function post<T>(path: string, token: string | undefined, body?: unknown) {
  return request<T>(path, token, {
    method: "POST",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

export const api = {
  create: (name: string, mode: "multiplayer" | "local", avatar: string) =>
    post<JoinResponse>("/api/rooms", undefined, { name, mode, avatar }),
  join: (code: string, name: string, avatar: string) =>
    post<JoinResponse>(`/api/rooms/${encodeURIComponent(code)}/join`, undefined, { name, avatar }),
  state: (code: string, token: string) =>
    request<{ player_id: string; room: RoomState }>(
      `/api/rooms/${encodeURIComponent(code)}`,
      token,
    ),
  favorite: (code: string, token: string, category: Category, favorite: string) =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/favorites`, token, { category, favorite }),
  category: (code: string, token: string, category: Category) =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/category`, token, { category }),
  ready: (code: string, token: string, ready: boolean) =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/ready`, token, { ready }),
  direction: (code: string, token: string, direction: "clockwise" | "anticlockwise") =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/direction`, token, { direction }),
  start: (code: string, token: string) =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/start`, token),
  pass: (code: string, token: string, cardId: string) =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/pass`, token, {
      card_id: cardId,
    }),
  sed: (code: string, token: string) =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/sed`, token),
  reset: (code: string, token: string) =>
    post<RoomResponse>(`/api/rooms/${encodeURIComponent(code)}/reset`, token),
  removePlayer: (code: string, token: string, playerId: string) =>
    post<RoomResponse>(
      `/api/rooms/${encodeURIComponent(code)}/players/${encodeURIComponent(playerId)}/remove`,
      token,
    ),
  leave: (code: string, token: string) =>
    post<{ left: boolean; host_id: string | null }>(
      `/api/rooms/${encodeURIComponent(code)}/leave`,
      token,
    ),
};

export function socketUrl(code: string, token: string): string {
  const backend = new URL(API_BASE_URL || window.location.origin);
  const scheme = backend.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${backend.host}/api/rooms/${encodeURIComponent(code)}/ws?token=${encodeURIComponent(token)}`;
}
